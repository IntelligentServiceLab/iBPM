"""Publish an operator-owned public baseline from a trusted Model2Text cache."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import torch

from app.services.baseline_assets import CONFIG, load_vectors, sha256, validate_index, verify_bundle


def combine(parts: list[tuple[dict, dict, dict, dict]]) -> tuple[dict, dict, dict, dict]:
    """Maintain input vector order and fail rather than guess duplicate identities."""
    sources, descriptions, provenance, ids, texts, vectors = {}, {}, {}, [], [], []
    for s, d, x, p in parts:
        validate_index(s, d, x)
        if set(sources) & set(s):
            raise ValueError("ID collision between input caches")
        sources.update(s)
        descriptions.update(d)
        provenance.update(p)
        ids.extend(x["ids"])
        texts.extend(x["texts"])
        vectors.append(x["dense_embeddings"])
    index = {**CONFIG, "ids": ids, "texts": texts, "dense_embeddings": np.concatenate(vectors)}
    validate_index(sources, descriptions, index)
    return sources, descriptions, index, provenance


def write_bundle(root: Path, part: tuple, origin: dict) -> None:
    sources, descriptions, index, provenance = part
    root.mkdir()
    (root / "dataset").mkdir()
    cache = root / "cache" / "dataset"
    cache.mkdir(parents=True)
    for key in index["ids"]:
        (root / "dataset" / key).write_bytes(sources[key])
    (cache / "descriptions.json").write_text(json.dumps(descriptions, ensure_ascii=False, indent=2), encoding="utf-8")
    torch.save(index, cache / "embeddings.pt")
    manifest = {"schema_version": 1, "count": len(sources), "status": "operator_registered",
                "enterprise_admitted": False, "assembled_at": datetime.now(timezone.utc).isoformat(),
                "historical_built_at": "unknown", "description_model": "unknown", "lora": "unknown",
                "prompt": "unknown", "config": CONFIG, "origin": origin,
                "cache_sha256": {n: sha256((cache / n).read_bytes()) for n in ("descriptions.json", "embeddings.pt")},
                "items": [{"process_id": key, "source_sha256": sha256(sources[key]),
                           "source_bytes": len(sources[key]), "description_sha256": sha256(descriptions[key].encode("utf-8")),
                           "vector_row": row, "vector_sha256": sha256(index["dense_embeddings"][row].tobytes()),
                           **provenance[key]} for row, key in enumerate(index["ids"])]}
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    result = verify_bundle(root, len(sources))
    (root / "verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


def zip_bundle(root: Path, target: Path) -> None:
    with ZipFile(target, "x", ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(root).as_posix())
    with ZipFile(target) as z:
        if z.testzip() is not None:
            raise ValueError("Output ZIP CRC failure")
        for p in root.rglob("*"):
            if p.is_file() and sha256(z.read(p.relative_to(root).as_posix())) != sha256(p.read_bytes()):
                raise ValueError("Output ZIP bytes differ")



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path, help="Directory containing descriptions.json and embeddings.pt")
    parser.add_argument("--output", required=True, type=Path, help="New bundle directory")
    args = parser.parse_args()
    sources = {p.name: p.read_bytes() for p in args.dataset.glob("*.gv") if p.is_file()}
    descriptions = json.loads((args.cache / "descriptions.json").read_text(encoding="utf-8"))
    index = load_vectors((args.cache / "embeddings.pt").read_bytes())
    validate_index(sources, descriptions, index)
    provenance = {key: {"input_group": "operator_owned"} for key in sources}
    write_bundle(args.output, (sources, descriptions, index, provenance), {"source": "operator_owned"})
    print("PUBLIC_BASELINE_MANIFEST_SHA256=" + sha256((args.output / "manifest.json").read_bytes()))


if __name__ == "__main__":
    main()
