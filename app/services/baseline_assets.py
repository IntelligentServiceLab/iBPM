"""Offline validation of existing directory caches; never constructs providers."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import torch

CONFIG = {"version": "main_hybrid_retrieval_v1", "model_name": "text-embedding-3-large", "dense_weight": 0.8}


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def load_vectors(value: bytes) -> dict[str, Any]:
    """Restrict legacy NumPy pickle loading to array construction primitives."""
    core = np._core if hasattr(np, "_core") else np.core
    allowed = [(core.multiarray._reconstruct, "numpy.core.multiarray._reconstruct"),
               (core.multiarray._reconstruct, "numpy._core.multiarray._reconstruct"),
               np.ndarray, np.dtype, type(np.dtype("float32"))]
    with torch.serialization.safe_globals(allowed):
        return torch.load(io.BytesIO(value), map_location="cpu", weights_only=True)


def validate_index(sources: dict[str, bytes], descriptions: dict, index: dict) -> None:
    """Reject mismatched sources, text, settings and unusable vector rows."""
    ids, texts = index["ids"], index["texts"]
    if not ids or len(set(ids)) != len(ids) or set(ids) != set(sources) or set(ids) != set(descriptions):
        raise ValueError("Source/description/index IDs differ or contain duplicates")
    if any(Path(k).name != k or "/" in k or "\\" in k or not k.endswith(".gv") for k in ids):
        raise ValueError("Only basename .gv identities are supported")
    if any(index.get(k) != v for k, v in CONFIG.items()):
        raise ValueError("Incompatible embedding model, cache version or fusion weight")
    if len(texts) != len(ids) or any(not isinstance(t, str) or not t.strip() or descriptions[k] != t
                                   for k, t in zip(ids, texts)):
        raise ValueError("Description/index text mismatch or empty text")
    vectors = index["dense_embeddings"]
    if not isinstance(vectors, np.ndarray) or vectors.dtype != np.float32 or vectors.shape != (len(ids), 3072):
        raise ValueError("Invalid vector shape or dtype")
    if not np.isfinite(vectors).all() or np.any(np.linalg.norm(vectors, axis=1) == 0):
        raise ValueError("Nonfinite or zero vectors")
    if len({sha256(v) for v in sources.values()}) != len(ids):
        raise ValueError("Duplicate source content")


def verify_bundle(root: Path, count: int) -> dict:
    """Verify all published bytes and row mappings before a service may start."""
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest["count"] != count or len(manifest["items"]) != count:
        raise ValueError("Unexpected bundle count")
    cache = root / "cache" / "dataset"
    for name, expected in manifest["cache_sha256"].items():
        if name not in {"descriptions.json", "embeddings.pt"} or sha256((cache / name).read_bytes()) != expected:
            raise ValueError("Cache checksum mismatch")
    if set(manifest["cache_sha256"]) != {"descriptions.json", "embeddings.pt"}:
        raise ValueError("Missing cache checksum")
    sources = {p.name: p.read_bytes() for p in (root / "dataset").iterdir() if p.is_file()}
    descriptions = json.loads((cache / "descriptions.json").read_text(encoding="utf-8"))
    index = load_vectors((cache / "embeddings.pt").read_bytes())
    validate_index(sources, descriptions, index)
    if len(sources) != count or len({i["process_id"] for i in manifest["items"]}) != count:
        raise ValueError("Unexpected manifest identities")
    for row, item in enumerate(manifest["items"]):
        key = index["ids"][row]
        if (item["process_id"] != key or item["vector_row"] != row
                or item["source_sha256"] != sha256(sources[key])
                or item["source_bytes"] != len(sources[key])
                or item["description_sha256"] != sha256(descriptions[key].encode("utf-8"))
                or item["vector_sha256"] != sha256(index["dense_embeddings"][row].tobytes())):
            raise ValueError("Manifest row checksum/mapping mismatch")
    return {"status": "passed", "count": count, "shape": [count, 3072], "config": CONFIG,
            "network_calls": 0, "model_loads": 0}
