"""Explicitly enabled public directory browsing; enterprise routes stay protected."""
from fastapi import APIRouter, HTTPException, Query

from app.core.config import get_settings
from app.services import baseline_catalog
from app.services.process_models import (
    InvalidProcessIdentityError,
    ProcessModelDetailService,
    ProcessModelNotFoundError,
)

router = APIRouter(prefix="/v1/process-libraries/baseline", tags=["baseline-read-only"])


def _run(function, *args):
    try:
        return function(*args)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, detail="The baseline assets are unavailable or failed integrity checks") from exc


def _enabled():
    settings = get_settings()
    if not settings.process_library_baseline_browse_enabled:
        raise HTTPException(404, detail="Baseline browsing is not enabled")
    return settings


@router.get("/capabilities")
def capabilities():
    return _run(baseline_catalog.capabilities, get_settings())


@router.get("/processes")
def processes(q: str = Query(default="", max_length=200),
              status: str = Query(default="", pattern="^(|ready|pending|issues|not_queued)$"),
              page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)):
    return _run(baseline_catalog.query, _enabled(), q, status, page, page_size)


@router.get("/processes/{process_id}")
def detail(process_id: str, asset_id: str = Query(min_length=64, max_length=64)):
    settings = _enabled()

    def read():
        manifest, current = baseline_catalog.catalog(settings)
        if current != asset_id:
            raise HTTPException(409, detail="Baseline changed; refresh the list before opening")
        item = next((i for i in manifest["items"] if i["process_id"] == process_id), None)
        if item is None:
            raise HTTPException(404, detail="Baseline process not found")
        try:
            result = ProcessModelDetailService(settings.flowseek_dataset_dir,
                                               settings.flowseek_model_detail_max_bytes).get(process_id)
        except (InvalidProcessIdentityError, ProcessModelNotFoundError) as exc:
            raise HTTPException(404, detail="Baseline process not found") from exc
        if result.checksum_sha256 != item["source_sha256"]:
            raise ValueError("Baseline source changed")
        return result

    return _run(read)
