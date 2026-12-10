"""Serial leased P2 worker. Processing stops before real description generation."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from app.core.config import Settings
from app.schemas import ProcessModelUploadRequest
from app.services.bpmn_to_dot import BPMN, convert_bpmn_to_dot
from app.services.library_store import (
    ProcessLibraryError,
    _connect,
    _id,
    _insert_version,
    _now,
    content_hash,
)
from app.services.process_imports import require_import_schema
from model2text.dot_utils import prepare_dot_preview

WORKER_METRICS = {"isolated_conversions": 0, "cache_reuses": 0, "conversion_peak_working_set_bytes": 0}


def processing_fingerprint() -> str:
    return hashlib.sha256(
        Path(__file__).with_name("bpmn_to_dot.py").read_bytes()
        + Path(__file__).parents[2].joinpath("model2text/dot_utils.py").read_bytes()
    ).hexdigest()


def prepare_source(raw: bytes, file_format: str) -> dict:
    """Pure bounded conversion entry point, run in a disposable child process by CLI."""
    try:
        content = raw.decode("utf-8")
    except UnicodeError:
        return {"status": "failed", "code": "invalid_encoding", "message": "The source must be UTF-8 text.", "source_valid": False}
    if file_format == "bpmn":
        if "<!DOCTYPE" in content.upper() or "<!ENTITY" in content.upper():
            return {"status": "failed", "code": "unsafe_xml", "message": "XML DTD and entity declarations are not accepted.", "source_valid": False}
        try:
            root = ElementTree.fromstring(content)
            if root.tag not in {f"{{{BPMN}}}definitions", f"{{{BPMN}}}process"}:
                raise ValueError
        except (ElementTree.ParseError, ValueError):
            return {"status": "failed", "code": "invalid_bpmn", "message": "The file is not valid BPMN XML.", "source_valid": False}
        result = convert_bpmn_to_dot(content)
        if result.status != "success":
            return {"status": "unsupported" if result.status == "unsupported" else "failed",
                    "code": "bpmn_unsupported" if result.status == "unsupported" else "invalid_bpmn",
                    "message": "BPMN contains structures outside the supported adapter range." if result.status == "unsupported" else "The BPMN control-flow structure is invalid.",
                    "source_valid": True, "warnings": [f"Adapter projection warnings: {len(result.warnings)}"] if result.warnings else []}
        dot = result.dot
        warnings = [f"Adapter projection warnings: {len(result.warnings)}"] if result.warnings else []
    else:
        try:
            import pydot

            dot = prepare_dot_preview(content)
            # pydot can print source excerpts on parser failure; never send those to logs.
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                graphs = pydot.graph_from_dot_data(dot)
            if not graphs or len(graphs) != 1:
                raise ValueError
            if graphs[0].get_type() != "digraph":
                return {"status": "unsupported", "code": "dot_not_directed", "message": "A directed workflow graph is required.", "source_valid": True}
        except (ValueError, TypeError, RuntimeError, IndexError):
            return {"status": "failed", "code": "invalid_dot", "message": "The DOT/GV file could not be parsed safely.", "source_valid": False}
        warnings = []
    return {"status": "awaiting_description", "dot": dot, "warnings": warnings, "source_valid": True}


def _settle_job(connection, job_id: str) -> None:
    pending = connection.execute("SELECT COUNT(*) FROM import_items WHERE job_id=? AND status IN ('received','processing','retry_pending')", (job_id,)).fetchone()[0]
    connection.execute("UPDATE import_jobs SET status=?,updated_at=? WHERE job_id=?",
                       ("processing" if pending else "settled", time.time(), job_id))


def claim_item(settings: Settings) -> dict | None:
    """One global live item lease keeps first-version processing serial and ordered."""
    with _connect(settings.process_library_db_path, write=True) as connection:
        require_import_schema(connection)
        now = time.time()
        connection.execute("UPDATE import_jobs SET status='rejected',error_code='upload_interrupted',"
                           "error_message='Upload was interrupted; submit the archive again.',updated_at=? "
                           "WHERE status='receiving' AND receive_deadline<?", (now, now))
        if connection.execute("SELECT 1 FROM import_items WHERE status='processing' AND lease_until>?", (now,)).fetchone():
            return None
        while True:
            row = connection.execute(
                "SELECT i.*,j.library_id,j.source_namespace FROM import_items i JOIN import_jobs j ON j.job_id=i.job_id "
                "WHERE i.status IN ('received','retry_pending','processing') "
                + ("AND EXISTS (SELECT 1 FROM library_owners o WHERE o.library_id=j.library_id) " if settings.auth_mode == 'session' else "")
                + "ORDER BY j.created_at,i.ordinal LIMIT 1"
            ).fetchone()
            if row is None or row["available_at"] > now:
                return None
            if row["attempts"] >= row["max_attempts"]:
                connection.execute("UPDATE import_items SET status='failed',error_code='lease_exhausted',"
                                   "error_message='Processing was interrupted too many times.',retryable=0,lease_token=NULL,lease_until=NULL,updated_at=? WHERE item_id=?", (now, row["item_id"]))
                _settle_job(connection, row["job_id"])
                continue
            token = _id("lease")
            connection.execute("UPDATE import_items SET status='processing',attempts=attempts+1,lease_token=?,lease_until=?,updated_at=? WHERE item_id=?",
                               (token, now + settings.process_library_import_lease_seconds, now, row["item_id"]))
            connection.execute("UPDATE import_jobs SET status='processing',updated_at=? WHERE job_id=?", (now, row["job_id"]))
            item = dict(row)
            item.update(lease_token=token, attempts=row["attempts"] + 1)
            return item


def renew_lease(settings: Settings, item: dict) -> bool:
    with _connect(settings.process_library_db_path, write=True) as connection:
        now = time.time()
        return connection.execute(
            "UPDATE import_items SET lease_until=? WHERE item_id=? AND lease_token=? AND status='processing' AND lease_until>?",
            (now + settings.process_library_import_lease_seconds, item["item_id"], item["lease_token"], now),
        ).rowcount == 1


def finish_item(settings: Settings, item: dict, result: dict) -> None:
    """Fence stale owners and commit versions, derived DOT, mappings and stage together."""
    with _connect(settings.process_library_db_path, write=True) as connection:
        require_import_schema(connection)
        owned = connection.execute("SELECT * FROM import_items WHERE item_id=? AND lease_token=? AND status='processing' AND lease_until>?",
                                   (item["item_id"], item["lease_token"], time.time())).fetchone()
        if owned is None:
            return  # Expired owners must never publish or overwrite a newer attempt.
        payload = connection.execute("SELECT content FROM import_payloads WHERE checksum=?", (owned["checksum"],)).fetchone()
        if payload is None or hashlib.sha256(payload[0]).hexdigest() != owned["checksum"]:
            result = {"status": "failed", "code": "payload_integrity", "message": "The saved source failed its integrity check.", "source_valid": False}
        status = result["status"]
        process_id = version_id = None
        if result.get("source_valid"):
            stored = connection.execute("SELECT (SELECT COALESCE(SUM(byte_size),0) FROM import_payloads) + (SELECT COALESCE(SUM(byte_size),0) FROM artifacts)").fetchone()[0]
            needed = len(payload[0]) + len(result.get("dot", "").encode("utf-8"))
            if stored + needed > settings.process_library_import_storage_bytes:
                result = {"status": "failed", "code": "import_storage_limit", "message": "Stored content quota is exhausted; contact the operator.", "source_valid": False, "retryable": True}
                status = "failed"
        if result.get("source_valid"):
            raw = payload[0]
            content = raw.decode("utf-8")
            key = (item["library_id"], item["source_namespace"], item["relative_path"].casefold())
            mapping = connection.execute("SELECT * FROM import_sources WHERE library_id=? AND source_namespace=? AND relative_path=?", key).fetchone()
            reuse = False
            if mapping:
                source = connection.execute("SELECT checksum_sha256 FROM artifacts WHERE version_id=? AND role='source'", (mapping["version_id"],)).fetchone()
                if source is None:
                    raise ProcessLibraryError("Import source mapping is corrupt")
                process_id, version_id = mapping["process_id"], mapping["version_id"]
                if source[0] == owned["checksum"]:
                    reuse = True
                    if status == "awaiting_description":
                        status = "skipped"
            if not reuse:
                process_id = process_id or _id("process")
                parent = None
                if mapping:
                    parent = connection.execute("SELECT current_version_id FROM processes WHERE process_id=?", (process_id,)).fetchone()[0]
                else:
                    connection.execute("INSERT INTO processes VALUES (?,?,NULL,?)", (process_id, item["library_id"], _now()))
                version_id = _id("version")
                request = ProcessModelUploadRequest(
                    format="bpmn_xml" if item["file_format"] == "bpmn" else "dot",
                    content=content, notation="bpmn" if item["file_format"] == "bpmn" else "workflow_graph",
                    title=PurePosixPath(item["relative_path"]).stem[:200] or "Imported process",
                    description="Imported source file; no model description generated.",
                    source_process_id=item["relative_path"][:200],
                )
                _insert_version(connection, request, process_id, version_id, _now(), parent,
                                description_source="import_metadata")
                connection.execute("INSERT INTO import_sources VALUES (?,?,?,?,?) ON CONFLICT(library_id,source_namespace,relative_path) DO UPDATE SET version_id=excluded.version_id", (*key, process_id, version_id))
                if result.get("dot") is not None:
                    dot = result["dot"]
                    if len(dot.encode("utf-8")) > 2_000_000:
                        raise ProcessLibraryError("Derived DOT exceeds asset size limit")
                    source_id = connection.execute("SELECT artifact_id FROM artifacts WHERE version_id=? AND role='source'", (version_id,)).fetchone()[0]
                    fingerprint = processing_fingerprint()
                    connection.execute("INSERT INTO artifacts VALUES (?,?,'derived','dot','workflow_graph',?,?,?,?,?,?)",
                                       (_id("artifact"), version_id, dot, content_hash(dot), len(dot.encode("utf-8")), source_id, fingerprint, _now()))
        retryable = bool(result.get("retryable")) and owned["attempts"] < owned["max_attempts"]
        connection.execute(
            "UPDATE import_items SET status=?,process_id=?,version_id=?,error_code=?,error_message=?,warnings_json=?,"
            "retryable=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE item_id=?",
            (status, process_id, version_id, result.get("code"), result.get("message"),
             json.dumps(result.get("warnings", [])), int(retryable), time.time(), item["item_id"]),
        )
        _settle_job(connection, item["job_id"])


def process_once(settings: Settings, *, isolate: bool = True, converter=None) -> bool:
    item = claim_item(settings)
    if item is None:
        return False
    stop = threading.Event()
    def heartbeat():
        while not stop.wait(max(1, settings.process_library_import_lease_seconds / 3)):
            try:
                if not renew_lease(settings, item):
                    return
            except ProcessLibraryError:
                return
    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        with _connect(settings.process_library_db_path) as connection:
            row = connection.execute("SELECT content FROM import_payloads WHERE checksum=?", (item["checksum"],)).fetchone()
            if row is None:
                raise ValueError
            raw = row[0]
            cached = connection.execute(
                "SELECT a.content,a.checksum_sha256 FROM import_sources s JOIN artifacts original "
                "ON original.version_id=s.version_id AND original.role='source' JOIN artifacts a "
                "ON a.version_id=s.version_id AND a.role='derived' AND a.format='dot' "
                "WHERE s.library_id=? AND s.source_namespace=? AND s.relative_path=? "
                "AND original.checksum_sha256=? AND a.processing_fingerprint=?",
                (item["library_id"], item["source_namespace"], item["relative_path"].casefold(), item["checksum"], processing_fingerprint()),
            ).fetchone()
        if cached is not None and content_hash(cached["content"]) == cached["checksum_sha256"]:
            WORKER_METRICS["cache_reuses"] += 1
            result = {"status": "awaiting_description", "source_valid": True, "warnings": []}
        elif converter is not None:
            result = converter(raw, item["file_format"])
        elif isolate:
            completed = subprocess.run(
                [sys.executable, "-m", "scripts.prepare_import_item", item["file_format"]], input=raw,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=settings.process_library_import_conversion_seconds, check=True,
                cwd=Path(__file__).resolve().parents[2],
            )
            if len(completed.stdout) > 4_000_000:
                raise ValueError
            result = json.loads(completed.stdout)
            WORKER_METRICS["isolated_conversions"] += 1
            WORKER_METRICS["conversion_peak_working_set_bytes"] = max(
                WORKER_METRICS["conversion_peak_working_set_bytes"], result.get("conversion_peak_working_set_bytes") or 0,
            )
        else:
            result = prepare_source(raw, item["file_format"])
        finish_item(settings, item, result)
    except subprocess.TimeoutExpired:
        finish_item(settings, item, {"status": "failed", "code": "processing_timeout",
                                    "message": "The conversion exceeded its time limit.", "source_valid": False})
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        finish_item(settings, item, {"status": "failed", "code": "processing_error", "retryable": True,
                                    "message": "Processing failed. A limited retry is available.", "source_valid": False})
    finally:
        stop.set()
        thread.join(timeout=6)
    return True
