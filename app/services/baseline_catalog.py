"""Read-only catalogue of a verified directory bundle, with no database writes."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=4)
def _catalog(root: str, fingerprint: tuple) -> tuple[dict, str]:
    from app.services.baseline_assets import verify_bundle

    path = Path(root)
    raw = (path / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    verify_bundle(path, manifest["count"])
    return manifest, hashlib.sha256(raw).hexdigest()


def catalog(settings) -> tuple[dict, str]:
    root = Path(settings.flowseek_dataset_dir).resolve().parent
    if (root / "dataset").resolve() != Path(settings.flowseek_dataset_dir).resolve():
        raise ValueError("Baseline dataset layout differs from its manifest")
    if (root / "cache").resolve() != Path(settings.flowseek_cache_dir).resolve():
        raise ValueError("Baseline cache layout differs from its manifest")
    files = [root / "manifest.json", root / "cache/dataset/descriptions.json", root / "cache/dataset/embeddings.pt"]
    fingerprint = tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    manifest, identity = _catalog(str(root), fingerprint)
    # Admission is request/config scoped even if the validation cache was populated in legacy mode.
    from app.services.auth_context import principal
    if principal.get() is not None and identity != settings.public_baseline_manifest_sha256:
        raise ValueError("Public baseline is not explicitly admitted")
    return manifest, identity


def capabilities(settings):
    if not settings.process_library_baseline_browse_enabled:
        return {"library_id": "baseline", "enabled": False}
    manifest, asset_id = catalog(settings)
    return {"library_id": "baseline", "enabled": True, "read_only": True, "asset_id": asset_id,
            "counts": {"total": manifest["count"], "ready": manifest["count"], "pending": 0}}


def query(settings, text="", status="", page=1, page_size=20):
    manifest, asset_id = catalog(settings)
    selected = [i for i in manifest["items"] if text.casefold() in i["process_id"].replace("_", " ").casefold()
                or text.casefold() in i["process_id"].casefold()]
    if status in {"pending", "issues", "not_queued"}:
        selected = []
    items = [{"process_id": i["process_id"], "version_id": None, "asset_id": asset_id,
              "source_kind": "baseline", "title": Path(i["process_id"]).stem.replace("_", " "),
              "format": "dot", "created_at": None, "processing_status": "cached",
              "index_status": "ready", "indexed": True, "can_retry": False, "error_code": None}
             for i in selected[(page-1)*page_size:page*page_size]]
    return {"items": items, "total": len(selected), "counts": capabilities(settings)["counts"],
            "page": page, "page_size": page_size, "asset_id": asset_id}
