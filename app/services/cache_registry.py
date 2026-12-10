"""Read-only registration of trusted, pre-existing Model2Text cache assets."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")


def inspect_legacy_cache(dataset_dir: Path, cache_dir: Path) -> dict[str, Any]:
    """Inspect a trusted pickle cache without importing models or calling providers.

    ``cache_dir`` is the dataset-specific directory containing the two artifacts.
    Historical provenance remains unknown even when current checks pass.
    """
    import numpy as np
    import torch

    dataset_dir, cache_dir = dataset_dir.resolve(), cache_dir.resolve()
    errors: list[str] = []
    sources: list[dict[str, Any]] = []
    cache_files: dict[str, Any] = {}
    report: dict[str, Any] = {
        "schema_version": 1,
        "status": "invalid",
        "enterprise_admitted": False,
        "dataset_dir": str(dataset_dir),
        "cache_dir": str(cache_dir),
        "historical_provenance": dict.fromkeys(
            ("description_model", "lora", "prompt", "cleaner", "built_at"), "unknown"
        ),
        "sources": sources,
        "cache_files": cache_files,
        "errors": errors,
    }
    try:
        if not dataset_dir.is_dir():
            raise ValueError("Dataset directory does not exist")
        paths = sorted(
            (p for p in dataset_dir.iterdir() if p.suffix.lower() in {".gv", ".dot"}),
            key=lambda p: p.name,
        )
        if not paths:
            raise ValueError("Dataset has no .gv/.dot sources")
        for path in paths:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Source must be a regular file: {path.name}")
            raw = path.read_bytes()
            sources.append({"process_id": path.name, "relative_path": path.name,
                            "sha256": sha256_bytes(raw), "bytes": len(raw), "format": "dot"})
        raw_cache: dict[str, bytes] = {}
        for name in ("descriptions.json", "embeddings.pt"):
            path = cache_dir / name
            if path.is_symlink():
                raise ValueError(f"Cache must be a regular file: {name}")
            raw_cache[name] = path.read_bytes()
            cache_files[name] = {"path": str(path), "bytes": len(raw_cache[name]),
                                 "sha256": sha256_bytes(raw_cache[name])}
        descriptions = json.loads(raw_cache["descriptions.json"])
        # Read the exact bytes whose checksum was recorded, not a second file handle.
        import io

        index = torch.load(io.BytesIO(raw_cache["embeddings.pt"]),
                           map_location="cpu", weights_only=False)
        if not isinstance(descriptions, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip()
            for k, v in descriptions.items()
        ):
            raise ValueError("Descriptions must map IDs to nonempty text")
        if not isinstance(index, dict):
            raise TypeError("Embedding cache must be an object")
        ids, texts = index.get("ids"), index.get("texts")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ValueError("Embedding IDs must be a list of strings")
        if len(ids) != len(set(ids)):
            errors.append("Duplicate embedding IDs")
        if not isinstance(texts, list) or len(texts) != len(ids):
            raise ValueError("Embedding text/ID count mismatch")
        source_ids = {s["process_id"] for s in sources}
        if set(ids) != source_ids or set(descriptions) != source_ids:
            errors.append("Source/description/embedding ID sets differ")
        if any(descriptions.get(i) != text for i, text in zip(ids, texts)):
            errors.append("Description text differs from embedding text")
        vectors = np.asarray(index.get("dense_embeddings"))
        if vectors.ndim != 2 or vectors.shape[0] != len(ids) or vectors.shape[1] < 1:
            raise ValueError("Invalid dense embedding shape")
        if not np.issubdtype(vectors.dtype, np.floating) or not np.isfinite(vectors).all():
            errors.append("Dense embeddings must contain finite floating point values")
        model = index.get("model_name", "unknown")
        if model == "text-embedding-3-large" and vectors.shape[1] != 3072:
            errors.append("Expected 3072 dimensions for existing text-embedding-3-large caches")
        report["embedding"] = {"model": model, "dimensions": vectors.shape[1],
                               "shape": list(vectors.shape), "dtype": str(vectors.dtype),
                               "cache_version": index.get("version", "unknown"),
                               "dense_weight": index.get("dense_weight", "unknown")}
        report["counts"] = {"sources": len(sources), "descriptions": len(descriptions),
                            "embedding_ids": len(ids)}
        rows = {identifier: row for row, identifier in enumerate(ids)}
        for source in sources:
            identifier = source["process_id"]
            source["description_sha256"] = (
                sha256_bytes(descriptions[identifier].encode("utf-8"))
                if identifier in descriptions else None
            )
            source["vector_row"] = rows.get(identifier)
        # Detect concurrent edits as well as accidental writes during registration.
        for source in sources:
            if sha256_bytes((dataset_dir / source["relative_path"]).read_bytes()) != source["sha256"]:
                errors.append(f"Source changed during registration: {source['relative_path']}")
        for name, metadata in cache_files.items():
            if sha256_bytes((cache_dir / name).read_bytes()) != metadata["sha256"]:
                errors.append(f"Cache changed during registration: {name}")
        current_ids = {p.name for p in dataset_dir.iterdir()
                       if p.suffix.lower() in {".gv", ".dot"}}
        if current_ids != source_ids:
            errors.append("Dataset membership changed during registration")
    except Exception as exc:  # noqa: BLE001 - corrupt trusted pickles must produce a report.
        errors.append(f"{type(exc).__name__}: {exc}")
    if not errors:
        report["status"] = "legacy_registered"
    report["asset_version"] = sha256_bytes(_json_bytes(report))
    return report


def register_legacy_cache(dataset_dir: Path, cache_dir: Path, output_dir: Path) -> Path:
    """Write one immutable report, reusing an identical prior registration."""
    output_dir = output_dir.resolve()
    for source in (dataset_dir.resolve(), cache_dir.resolve()):
        if output_dir == source or source in output_dir.parents:
            raise ValueError("Registration output must be outside source/cache directories")
    report = inspect_legacy_cache(dataset_dir, cache_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{report['asset_version']}.json"
    if path.exists():
        previous = json.loads(path.read_text(encoding="utf-8"))
        previous.pop("observed_at", None)
        if previous != report:
            raise ValueError("Existing report differs; refusing to overwrite")
        return path
    report["observed_at"] = datetime.now(timezone.utc).isoformat()
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    return path
