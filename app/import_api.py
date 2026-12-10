"""Protected P2 management routes. ZIP body is streamed, never multipart-buffered."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import tempfile
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.core.config import Settings, get_settings
from app.services.auth_context import library_id as scoped_library
from app.services.auth_context import principal
from app.services.library_store import LibraryConflictError, LibraryNotFoundError, ProcessLibraryError
from app.services.process_imports import (
    ImportRequestError,
    accept_archive,
    query_items,
    query_jobs,
    reject_upload,
    reserve_upload,
    retry_item,
)

router = APIRouter(prefix="/v1/process-libraries", tags=["process-library-imports"])


def authorized_settings(upload_token: str | None = Header(default=None, alias="X-Upload-Token")) -> Settings:
    settings = get_settings()
    if not settings.process_library_import_enabled or not settings.process_library_upload_enabled:
        raise HTTPException(503, detail="ZIP imports are not enabled in this controlled environment")
    if principal.get() is not None:
        return settings
    if not settings.process_library_upload_token:
        raise HTTPException(503, detail="The backend upload token is not configured")
    if not upload_token or not secrets.compare_digest(upload_token.encode("utf-8"), settings.process_library_upload_token.encode("utf-8")):
        raise HTTPException(401, detail="The upload token is invalid")
    return settings


def personal_settings(upload_token: str | None = Header(default=None, alias="X-Upload-Token")) -> Settings:
    settings = get_settings()
    if principal.get() is not None and settings.process_library_upload_enabled:
        return settings
    return authorized_settings(upload_token)


PersonalSettings = Annotated[Settings, Depends(personal_settings)]
AuthorizedSettings = Annotated[Settings, Depends(authorized_settings)]


@router.get("/default/processes")
def list_processes(settings: PersonalSettings, q: str = Query(default="", max_length=200),
                   status: str = Query(default="", pattern="^(|ready|pending|issues|not_queued)$"),
                   page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)):
    from app.services.library_catalog import query_processes
    return _run(query_processes, settings, q, status, page, page_size)


@router.get("/default/processes/{process_id}/versions/{version_id}")
def process_detail(process_id: str, version_id: str, settings: PersonalSettings):
    from app.services.library_store import read_version
    from app.services.process_models import ProcessModelDetailService
    row = _run(read_version, settings.process_library_db_path, process_id, version_id)
    if row["library_id"] != (scoped_library() or "default"):
        raise HTTPException(404, detail="Process version not found")
    return _run(ProcessModelDetailService(settings.flowseek_dataset_dir,
        settings.flowseek_model_detail_max_bytes, settings.process_library_db_path).get, process_id, version_id)


@router.post("/default/processes/{process_id}/versions/{version_id}/retry")
def retry_process(process_id: str, version_id: str, settings: AuthorizedSettings):
    from app.services.library_catalog import retry_version
    return _run(retry_version, settings, process_id, version_id)


@router.delete('/default/processes/{process_id}/versions/{version_id}')
def remove_process(process_id: str, version_id: str, settings: PersonalSettings):
    if principal.get() is None:
        raise HTTPException(401, detail='Sign in to delete your own processes')
    from app.services.library_deletion import delete_process
    return _run(delete_process, settings, process_id, version_id)


def _run(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except ImportRequestError as exc:
        raise HTTPException(exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except LibraryNotFoundError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except LibraryConflictError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ProcessLibraryError as exc:
        raise HTTPException(503, detail="Import storage is unavailable or requires explicit schema migration") from exc


@router.get("/default/import-capabilities")
def import_capabilities(settings: AuthorizedSettings):
    return {"library_id": "default", "library_title": "我的流程" if principal.get() else "Default library", "mode": "session" if principal.get() else "controlled_shared_token",
            "max_zip_bytes": settings.process_library_import_max_zip_bytes,
            "max_files": settings.process_library_import_max_files,
            "max_file_bytes": settings.process_library_import_max_file_bytes,
            "terminal_stage": "ready" if settings.process_library_index_enabled else "awaiting_description",
            "indexing_enabled": settings.process_library_index_enabled}


@router.post("/{library_id}/imports", status_code=202)
async def upload_archive(
    library_id: str, request: Request, settings: AuthorizedSettings,
    source_namespace: str = Header(alias="X-Import-Source", min_length=1, max_length=80),
    archive_name: str = Header(alias="X-Archive-Name", min_length=1, max_length=600),
):
    if request.headers.get("content-type", "").split(";", 1)[0].lower() not in {"application/zip", "application/x-zip-compressed"}:
        raise HTTPException(415, detail="Send the ZIP file as an application/zip request body")
    length = request.headers.get("content-length")
    if length and (not length.isdigit() or int(length) > settings.process_library_import_max_zip_bytes):
        raise HTTPException(413, detail="ZIP upload exceeds the configured size limit")
    job_id = await run_in_threadpool(_run, reserve_upload, settings, library_id, source_namespace, unquote(archive_name))
    try:
        # All received originals are committed as SQLite BLOBs before returning 202.
        # Temporary ZIP storage is deleted automatically; user entry paths are never extracted.
        directory = Path(settings.process_library_db_path).resolve().parent
        with tempfile.TemporaryFile(dir=directory, suffix=".zip") as stream:
            async def receive():
                size, digest = 0, hashlib.sha256()
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > settings.process_library_import_max_zip_bytes:
                        raise ImportRequestError("zip_upload_limit", "ZIP upload exceeds the size limit", 413)
                    digest.update(chunk)
                    await run_in_threadpool(stream.write, chunk)
                return size, digest.hexdigest()
            size, digest = await asyncio.wait_for(receive(), timeout=settings.process_library_import_receive_seconds)
            return await run_in_threadpool(accept_archive, settings, job_id, stream, digest, size)
    except asyncio.TimeoutError as exc:
        await run_in_threadpool(reject_upload, settings, job_id, "upload_timeout", "Upload timed out; submit the archive again.")
        raise HTTPException(408, detail="Upload timed out") from exc
    except ClientDisconnect as exc:
        await run_in_threadpool(reject_upload, settings, job_id, "upload_interrupted", "Upload was interrupted; submit the archive again.")
        raise HTTPException(400, detail="Upload was interrupted") from exc
    except ImportRequestError as exc:
        await run_in_threadpool(reject_upload, settings, job_id, exc.code, str(exc))
        raise HTTPException(exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except (OSError, ProcessLibraryError) as exc:
        try:
            await run_in_threadpool(reject_upload, settings, job_id, "receipt_failed", "The archive could not be saved; submit it again.")
        except ProcessLibraryError:
            pass  # Reservation expiry is recoverable without exposing content or credentials.
        raise HTTPException(503, detail="The archive could not be saved") from exc


@router.get("/imports")
def list_imports(settings: AuthorizedSettings, page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)):
    return _run(query_jobs, settings, page=page, page_size=page_size)


@router.get("/imports/{job_id}")
def get_import(job_id: str, settings: AuthorizedSettings):
    return _run(query_jobs, settings, job_id)


@router.get("/imports/{job_id}/items")
def get_import_items(job_id: str, settings: AuthorizedSettings, page: int = Query(default=1, ge=1),
                     page_size: int = Query(default=50, ge=1, le=100)):
    return _run(query_items, settings, job_id, page=page, page_size=page_size)


@router.post("/imports/{job_id}/items/{item_id}/retry")
def retry_import_item(job_id: str, item_id: str, settings: AuthorizedSettings):
    return _run(retry_item, settings, job_id, item_id)
