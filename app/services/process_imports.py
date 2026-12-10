"""Bounded ZIP receipt and durable P2 task operations; no model/index calls."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import stat
import struct
import time
import unicodedata
import zipfile
from pathlib import PurePosixPath
from typing import BinaryIO

from app.core.config import Settings
from app.services.auth_context import library_id as scoped_library
from app.services.auth_context import principal
from app.services.library_store import (
    LibraryNotFoundError,
    ProcessLibraryError,
    _connect,
    _id,
    _initialize,
    _require_current,
    _schema_kind,
)

ACTIVE = {"received", "processing", "retry_pending"}
TERMINAL_ITEMS = {"awaiting_description", "unsupported", "failed", "skipped", "deleted"}


class ImportRequestError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code, self.status_code = code, status_code


def require_import_schema(connection: sqlite3.Connection, *, create: bool = False) -> None:
    if create and _schema_kind(connection) == "empty":
        _initialize(connection)
    _require_current(connection)
    if connection.execute("PRAGMA user_version").fetchone()[0] < 2:
        raise ProcessLibraryError("P2 requires explicit migration: python -m scripts.migrate_process_library")


def reserve_upload(settings: Settings, library_id: str, source_namespace: str, archive_name: str) -> str:
    """Reserve bounded capacity before reading a potentially large request body."""
    if library_id != "default":
        raise LibraryNotFoundError("Only the controlled default library is supported")
    library_id = scoped_library() or library_id
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", source_namespace):
        raise ImportRequestError("invalid_source", "Use a source group of 1–80 letters, numbers, dots, dashes or underscores")
    if not archive_name.lower().endswith(".zip") or len(archive_name) > 200 or any(
        c in archive_name for c in "/\\\x00\r\n"
    ):
        raise ImportRequestError("invalid_archive_name", "Choose a ZIP archive with a plain filename")
    now = time.time()
    with _connect(settings.process_library_db_path, write=True) as connection:
        require_import_schema(connection, create=True)
        connection.execute(
            "UPDATE import_jobs SET status='rejected', error_code='upload_interrupted', "
            "error_message='Upload was interrupted; submit the archive again.', updated_at=? "
            "WHERE status='receiving' AND receive_deadline<?", (now, now),
        )
        recent = connection.execute("SELECT COUNT(*) FROM import_jobs WHERE created_at>? AND library_id=?", (now - 60, library_id)).fetchone()[0]
        active = connection.execute(
            "SELECT COUNT(*) FROM import_jobs WHERE status IN ('receiving','received','processing','retry_pending') AND library_id=?", (library_id,)
        ).fetchone()[0]
        if recent >= settings.process_library_import_uploads_per_minute or active >= settings.process_library_import_max_active_jobs:
            raise ImportRequestError("import_rate_limit", "Import capacity is busy; wait before uploading again", 429)
        stored = connection.execute("SELECT (SELECT COALESCE(SUM(byte_size),0) FROM import_payloads) + (SELECT COALESCE(SUM(byte_size),0) FROM artifacts)").fetchone()[0]
        receiving = connection.execute("SELECT COUNT(*) FROM import_jobs WHERE status='receiving'").fetchone()[0]
        reserved = (receiving + 1) * (
            3 * settings.process_library_import_max_total_bytes + settings.process_library_import_max_zip_bytes
        )
        if stored + reserved > settings.process_library_import_storage_bytes:
            raise ImportRequestError("import_storage_limit", "Import storage capacity is exhausted", 429)
        job_id = _id("job")
        connection.execute(
            """INSERT INTO import_jobs
            (job_id,library_id,source_namespace,archive_name,status,actor,created_at,updated_at,receive_deadline)
            VALUES (?,?,?,?,'receiving',?,?,?,?)""",
            (job_id, library_id, source_namespace.lower(), archive_name, principal.get().user_id if principal.get() else 'controlled_shared_token', now, now,
             now + settings.process_library_import_receive_seconds),
        )
        return job_id


def reject_upload(settings: Settings, job_id: str, code: str, message: str) -> None:
    with _connect(settings.process_library_db_path, write=True) as connection:
        require_import_schema(connection)
        connection.execute(
            "UPDATE import_jobs SET status='rejected',error_code=?,error_message=?,updated_at=? "
            "WHERE job_id=? AND status='receiving'", (code, message, time.time(), job_id),
        )


def _check_directory_bound(stream: BinaryIO, settings: Settings) -> None:
    """Bound the ZIP central directory before ZipFile materializes entry objects."""
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(max(0, size - 65557))
    tail = stream.read(65557)
    position = tail.rfind(b"PK\x05\x06")
    try:
        record = struct.unpack_from("<4s4H2LH", tail, position)
        if position < 0 or position + 22 + record[7] != len(tail):
            raise ValueError
    except (struct.error, ValueError) as exc:
        raise ImportRequestError("invalid_zip", "The ZIP archive is damaged or incomplete") from exc
    max_entries = settings.process_library_import_max_files * 3 + 100
    if record[1] or record[2] or record[3] != record[4] or record[4] == 65535:
        raise ImportRequestError("zip_layout_unsupported", "Multipart and ZIP64 archives are not supported")
    if record[4] > max_entries or record[5] > max_entries * 1024:
        raise ImportRequestError("zip_file_limit", "The archive contains too many entries", 413)
    stream.seek(0)


def _safe_path(info: zipfile.ZipInfo) -> str:
    raw = info.orig_filename
    name = unicodedata.normalize("NFC", raw)
    parts = name.rstrip("/").split("/")
    mode = stat.S_IFMT(info.external_attr >> 16)
    if (not name or len(name) > 512 or name.startswith("/") or "\\" in name or ":" in name
            or any(ord(c) < 32 for c in name) or any(p in {"", ".", ".."} for p in parts)
            or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
            or (mode == stat.S_IFDIR and not info.is_dir()) or info.external_attr & 0x400):
        raise ImportRequestError("unsafe_zip_entry", "The ZIP contains an unsafe path or special file")
    if info.flag_bits & 1 or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
        raise ImportRequestError("zip_compression_unsupported", "Encrypted or unsupported compressed ZIP entries are not accepted")
    return name.rstrip("/")


def accept_archive(settings: Settings, job_id: str, stream: BinaryIO,
                   archive_sha256: str, upload_bytes: int) -> dict:
    """Persist originals one entry at a time; no extraction paths or model work."""
    _check_directory_bound(stream, settings)
    try:
        archive = zipfile.ZipFile(stream)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ImportRequestError("invalid_zip", "The ZIP archive cannot be read") from exc
    with archive:
        entries: list[tuple[zipfile.ZipInfo, str]] = []
        seen: set[str] = set()
        total = 0
        for info in archive.infolist():
            path = _safe_path(info)
            if info.is_dir():
                continue
            if path.casefold() in seen:
                raise ImportRequestError("duplicate_zip_path", "The ZIP contains ambiguous duplicate paths")
            seen.add(path.casefold())
            total += info.file_size
            if info.file_size / max(1, info.compress_size) > settings.process_library_import_max_ratio:
                raise ImportRequestError("zip_ratio_limit", "A ZIP entry exceeds the compression ratio limit", 413)
            entries.append((info, path))
        if not entries:
            raise ImportRequestError("empty_zip", "The ZIP archive contains no files")
        if len(entries) > settings.process_library_import_max_files or total > settings.process_library_import_max_total_bytes:
            raise ImportRequestError("zip_size_limit", "The ZIP exceeds file count or expanded size limits", 413)
        now = time.time()
        with _connect(settings.process_library_db_path, write=True) as connection:
            require_import_schema(connection)
            job = connection.execute("SELECT * FROM import_jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None or job["status"] != "receiving" or job["receive_deadline"] < now:
                raise ImportRequestError("upload_expired", "The upload reservation expired; submit the archive again", 409)
            expanded = 0
            for ordinal, (info, path) in enumerate(entries):
                status, code, message, checksum = "received", None, None, None
                file_format = PurePosixPath(path).suffix.lower().removeprefix(".")
                size = info.file_size
                if size > settings.process_library_import_max_file_bytes:
                    status, code, message = "failed", "file_too_large", "The file exceeds the per-file size limit."
                else:
                    try:
                        with archive.open(info) as source:
                            raw = source.read(settings.process_library_import_max_file_bytes + 1)
                        if len(raw) > settings.process_library_import_max_file_bytes or len(raw) != size:
                            raise ValueError
                        expanded += len(raw)
                        if expanded > settings.process_library_import_max_total_bytes:
                            raise ImportRequestError("zip_size_limit", "Expanded content exceeds the limit", 413)
                        checksum = hashlib.sha256(raw).hexdigest()
                        connection.execute("INSERT OR IGNORE INTO import_payloads VALUES (?,?,?)",
                                           (checksum, len(raw), raw))
                        if file_format not in {"bpmn", "dot", "gv"}:
                            status, code, message = "unsupported", "file_type_unsupported", "Only BPMN, DOT and GV files are supported; nested archives are not processed."
                    except ImportRequestError:
                        raise
                    except (zipfile.BadZipFile, RuntimeError, OSError, ValueError):
                        status, code, message = "failed", "zip_entry_damaged", "This ZIP entry is damaged or cannot be read."
                connection.execute(
                    """INSERT INTO import_items
                    (item_id,job_id,ordinal,relative_path,file_format,checksum,byte_size,status,
                     error_code,error_message,max_attempts,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (_id("item"), job_id, ordinal, path, file_format, checksum, size, status,
                     code, message, settings.process_library_import_max_attempts, now, now),
                )
            stored = connection.execute("SELECT (SELECT COALESCE(SUM(byte_size),0) FROM import_payloads) + (SELECT COALESCE(SUM(byte_size),0) FROM artifacts)").fetchone()[0]
            if stored > settings.process_library_import_storage_bytes:
                raise ImportRequestError("import_storage_limit", "Import storage capacity is exhausted", 429)
            connection.execute(
                "UPDATE import_jobs SET status='received',archive_sha256=?,upload_bytes=?,total_files=?,updated_at=? WHERE job_id=?",
                (archive_sha256, upload_bytes, len(entries), now, job_id),
            )
            connection.execute("UPDATE import_jobs SET status='settled' WHERE job_id=? AND NOT EXISTS "
                               "(SELECT 1 FROM import_items WHERE job_id=? AND status='received')", (job_id, job_id))
    return {"import_job_id": job_id, "status": "received", "total_files": len(entries)}


def _job_summary(connection: sqlite3.Connection, job: sqlite3.Row, index_enabled: bool = False) -> dict:
    ready_versions, stages = set(), {}
    if connection.execute("PRAGMA user_version").fetchone()[0] >= 3:
        for snapshot in connection.execute("SELECT s.payload FROM library_active a JOIN library_snapshots s ON s.snapshot_id=a.snapshot_id"):
            ready_versions.update(r["version_id"] for r in json.loads(snapshot[0])["rows"])
        stages = {r["version_id"]: r["status"] for r in connection.execute("SELECT t.* FROM library_tasks t "
            "WHERE EXISTS (SELECT 1 FROM import_items i WHERE i.job_id=? AND i.version_id=t.version_id)", (job["job_id"],))}
    versions = [r[0] for r in connection.execute("SELECT version_id FROM import_items WHERE job_id=?", (job["job_id"],))]
    awaiting = sum(r[0] not in stages or stages[r[0]] in {"pending_description", "describing"} for r in connection.execute(
        "SELECT version_id FROM import_items WHERE job_id=? AND status='awaiting_description'", (job["job_id"],)))
    indexed = sum(v in ready_versions for v in versions)
    pipeline_pending = sum(s in {"pending_description", "describing", "pending_index", "indexing"} for s in stages.values())
    if index_enabled:
        pipeline_pending += sum(r[0] not in stages for r in connection.execute(
            "SELECT DISTINCT i.version_id FROM import_items i JOIN artifacts a ON a.version_id=i.version_id "
            "WHERE i.job_id=? AND a.role='derived' AND a.format='dot'", (job["job_id"],)))
    pipeline_failed = sum(s == "failed" for s in stages.values())
    counts = {row[0]: row[1] for row in connection.execute(
        "SELECT status,COUNT(*) FROM import_items WHERE job_id=? GROUP BY status", (job["job_id"],)
    )}
    pending = sum(counts.get(s, 0) for s in ("received", "processing", "retry_pending"))
    completed = sum(counts.get(s, 0) for s in TERMINAL_ITEMS)
    expired = job["status"] == "receiving" and job["receive_deadline"] < time.time()
    if expired:
        status = "rejected"
    elif job["status"] in {"receiving", "rejected"}:
        status = job["status"]
    elif pending:
        status = "processing" if counts.get("processing") else "retry_pending" if counts.get("retry_pending") else "received"
    elif counts.get("failed") or counts.get("unsupported"):
        status = "completed_with_issues"
    else:
        status = "awaiting_description"
    if not pending and pipeline_pending:
        status = "processing"
    elif not pending and pipeline_failed:
        status = "completed_with_issues"
    elif not pending and indexed and indexed == len([v for v in versions if v]):
        status = "ready" if not counts.get("failed") and not counts.get("unsupported") else "completed_with_issues"
    if (not pending and not pipeline_pending and not pipeline_failed and counts.get('deleted')
            and indexed + counts['deleted'] == job['total_files']):
        status = 'completed'
    converted = connection.execute(
        "SELECT COUNT(*) FROM import_items i WHERE i.job_id=? AND EXISTS "
        "(SELECT 1 FROM artifacts a WHERE a.version_id=i.version_id AND a.role='derived' AND a.format='dot')",
        (job["job_id"],),
    ).fetchone()[0]
    return {"import_job_id": job["job_id"], "library_id": job["library_id"],
            "source_namespace": job["source_namespace"], "archive_name": job["archive_name"],
            "created_at": job["created_at"], "updated_at": job["updated_at"], "status": status,
            "total_files": job["total_files"], "completed": completed, "pending": pending,
            "saved": connection.execute("SELECT COUNT(*) FROM import_items WHERE job_id=? AND checksum IS NOT NULL", (job["job_id"],)).fetchone()[0],
            "converted": converted, "awaiting_description": awaiting,
            "unsupported": counts.get("unsupported", 0), "failed": counts.get("failed", 0),
            "skipped": counts.get("skipped", 0), "indexed": indexed, "pipeline_pending": pipeline_pending,
            "pipeline_failed": pipeline_failed, "polling_required": bool(pending or pipeline_pending) or status == "receiving",
            "error_code": "upload_interrupted" if expired else job["error_code"],
            "error_message": "Upload was interrupted; submit the archive again." if expired else job["error_message"]}


def query_jobs(settings: Settings, job_id: str | None = None, *, page: int = 1, page_size: int = 20) -> dict:
    try:
        with _connect(settings.process_library_db_path) as connection:
            require_import_schema(connection)
            if job_id:
                row = connection.execute("SELECT * FROM import_jobs WHERE job_id=? AND (? IS NULL OR library_id=?)", (job_id, scoped_library(), scoped_library())).fetchone()
                if row is None:
                    raise LibraryNotFoundError("Import job not found")
                return _job_summary(connection, row, settings.process_library_index_enabled)
            total = connection.execute("SELECT COUNT(*) FROM import_jobs WHERE (? IS NULL OR library_id=?)", (scoped_library(), scoped_library())).fetchone()[0]
            rows = connection.execute("SELECT * FROM import_jobs WHERE (? IS NULL OR library_id=?) ORDER BY created_at DESC,job_id DESC LIMIT ? OFFSET ?",
                                      (scoped_library(), scoped_library(), page_size, (page - 1) * page_size))
            return {"jobs": [_job_summary(connection, row, settings.process_library_index_enabled) for row in rows], "total": total,
                    "page": page, "page_size": page_size}
    except LibraryNotFoundError:
        if not job_id:
            return {"jobs": [], "total": 0, "page": page, "page_size": page_size}
        raise


def query_items(settings: Settings, job_id: str, *, page: int = 1, page_size: int = 50) -> dict:
    from app.services.library_pipeline import indexed_versions
    ready = indexed_versions(settings.process_library_db_path)
    with _connect(settings.process_library_db_path) as connection:
        require_import_schema(connection)
        if not connection.execute("SELECT 1 FROM import_jobs WHERE job_id=? AND (? IS NULL OR library_id=?)", (job_id, scoped_library(), scoped_library())).fetchone():
            raise LibraryNotFoundError("Import job not found")
        total = connection.execute("SELECT COUNT(*) FROM import_items WHERE job_id=?", (job_id,)).fetchone()[0]
        rows = connection.execute(
            "SELECT item_id,relative_path,file_format,byte_size,checksum,status,process_id,version_id,"
            "error_code,error_message,warnings_json,attempts,max_attempts,retryable FROM import_items "
            "WHERE job_id=? ORDER BY ordinal LIMIT ? OFFSET ?", (job_id, page_size, (page - 1) * page_size),
        )
        items = []
        for row in rows:
            item = dict(row)
            item["warnings"] = json.loads(item.pop("warnings_json"))
            item["can_retry"] = item.pop("retryable") == 1 and item["status"] == "failed" and item["attempts"] < item["max_attempts"]
            item["indexed"] = item["version_id"] in ready
            if connection.execute("PRAGMA user_version").fetchone()[0] >= 3:
                task = connection.execute("SELECT status FROM library_tasks WHERE version_id=?", (item["version_id"],)).fetchone()
                item["processing_status"] = task[0] if task else None
            items.append(item)
        return {"items": items, "total": total, "page": page, "page_size": page_size}


def retry_item(settings: Settings, job_id: str, item_id: str) -> dict:
    with _connect(settings.process_library_db_path, write=True) as connection:
        require_import_schema(connection)
        if not connection.execute("SELECT 1 FROM import_jobs WHERE job_id=? AND (? IS NULL OR library_id=?)", (job_id, scoped_library(), scoped_library())).fetchone():
            raise LibraryNotFoundError("Import job not found")
        row = connection.execute("SELECT * FROM import_items WHERE job_id=? AND item_id=?", (job_id, item_id)).fetchone()
        if row is None:
            raise LibraryNotFoundError("Import item not found")
        if row["status"] != "failed" or not row["retryable"] or row["attempts"] >= row["max_attempts"]:
            raise ImportRequestError("retry_not_allowed", "This item cannot be retried", 409)
        now = time.time()
        connection.execute("UPDATE import_items SET status='retry_pending',available_at=?,retryable=0,"
                           "error_code=NULL,error_message=NULL,updated_at=? WHERE item_id=?", (now, now, item_id))
        connection.execute("UPDATE import_jobs SET status='received',updated_at=? WHERE job_id=?", (now, job_id))
        return {"item_id": item_id, "status": "retry_pending"}
