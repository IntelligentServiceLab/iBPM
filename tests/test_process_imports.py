"""P2 receipts, security limits, provenance, migration and lease recovery."""

import asyncio
import hashlib
import io
import sqlite3
import stat
import subprocess
import sys
import zipfile

import httpx
import pytest

from app.core.config import Settings
from app.services import library_store
from app.services.import_worker import claim_item, finish_item, prepare_source, process_once
from app.services.library_store import content_hash, list_versions, migrate_library, read_version
from app.services.process_imports import (
    ImportRequestError,
    accept_archive,
    query_items,
    query_jobs,
    reject_upload,
    reserve_upload,
    retry_item,
)
from tests.test_process_library import BPMN, DOT, request


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, process_library_db_path=str(tmp_path / "library.sqlite3"),
                    process_library_upload_enabled=True, process_library_import_enabled=True,
                    process_library_upload_token="test-token", openai_api_key=None, deepseek_api_key=None,
                    generation_api_key=None, llama_plan_api_key=None)


def zip_bytes(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return stream.getvalue()


def receive(settings, files, namespace="fixture"):
    raw = zip_bytes(files)
    job = reserve_upload(settings, "default", namespace, "fixture.zip")
    accept_archive(settings, job, io.BytesIO(raw), hashlib.sha256(raw).hexdigest(), len(raw))
    return job


def drain(settings):
    count = 0
    while process_once(settings, isolate=False):
        count += 1
        assert count < 100
    return count


def test_receipt_is_durable_and_worker_stops_before_models(settings):
    job = receive(settings, {"first/a.bpmn": BPMN, "second/a.gv": DOT})
    assert query_jobs(settings, job)["pending"] == 2
    with sqlite3.connect(settings.process_library_db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM processes").fetchone()[0] == 0
    assert drain(settings) == 2
    summary = query_jobs(settings, job)
    assert summary["awaiting_description"] == summary["converted"] == summary["saved"] == 2
    assert summary["indexed"] == 0
    assert summary["polling_required"] is False
    for item in query_items(settings, job)["items"]:
        stored = read_version(settings.process_library_db_path, item["process_id"], item["version_id"])
        assert stored["description_source"] == "import_metadata"
        assert stored["checksum_sha256"] == item["checksum"]
    with sqlite3.connect(settings.process_library_db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM artifacts WHERE role='derived'").fetchone()[0] == 2
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    # New settings object/connection sees the same durable job without in-memory state.
    reopened = Settings(_env_file=None, process_library_db_path=settings.process_library_db_path)
    assert query_jobs(reopened, job)["status"] == "awaiting_description"


def test_source_identity_duplicates_and_new_versions(settings):
    first_job = receive(settings, {"same/name.gv": DOT})
    drain(settings)
    first = query_items(settings, first_job)["items"][0]
    repeat = receive(settings, {"same/name.gv": DOT})
    drain(settings)
    duplicate = query_items(settings, repeat)["items"][0]
    assert duplicate["status"] == "skipped"
    assert duplicate["version_id"] == first["version_id"]
    updated_dot = DOT.replace("Approve", "Review")
    update = receive(settings, {"same/name.gv": updated_dot})
    drain(settings)
    second = query_items(settings, update)["items"][0]
    assert second["process_id"] == first["process_id"]
    assert second["version_id"] != first["version_id"]
    assert len(list_versions(settings.process_library_db_path, first["process_id"])) == 2
    assert read_version(settings.process_library_db_path, first["process_id"], first["version_id"])["content"] == DOT
    other = receive(settings, {"same/name.gv": DOT}, namespace="another-source")
    drain(settings)
    assert query_items(settings, other)["items"][0]["process_id"] != first["process_id"]
    # Equal content at different source paths remains independent business identity.
    other_path = receive(settings, {"different/name.gv": DOT})
    drain(settings)
    assert query_items(settings, other_path)["items"][0]["process_id"] != first["process_id"]


def test_unsupported_and_failed_files_are_isolated(settings):
    unsupported = BPMN.replace('<task id="a" name="Approve"/>', '<scriptTask id="a"><script>noop</script></scriptTask>')
    job = receive(settings, {"good.bpmn": BPMN, "bad.bpmn": "<broken", "complex.bpmn": unsupported,
                             "nested.zip": b"not unpacked", "not-utf8.gv": b"\xff\xfe"})
    assert drain(settings) == 4
    summary = query_jobs(settings, job)
    assert (summary["awaiting_description"], summary["unsupported"], summary["failed"]) == (1, 2, 2)
    assert summary["status"] == "completed_with_issues"
    items = {item["relative_path"]: item for item in query_items(settings, job)["items"]}
    assert items["complex.bpmn"]["process_id"]
    assert read_version(settings.process_library_db_path, items["complex.bpmn"]["process_id"])["content"] == unsupported
    assert items["bad.bpmn"]["process_id"] is None
    assert all(not item["can_retry"] for item in items.values())
    repeated = receive(settings, {"complex.bpmn": unsupported})
    drain(settings)
    repeated_item = query_items(settings, repeated)["items"][0]
    assert repeated_item["status"] == "unsupported"
    assert repeated_item["version_id"] == items["complex.bpmn"]["version_id"]


@pytest.mark.parametrize("unsafe", ["../escape.gv", "/absolute.gv", "C:/escape.gv", "folder\\escape.gv", "a/../b.gv"])
def test_unsafe_paths_reject_archive_without_partial_items(settings, unsafe):
    raw = zip_bytes({"good.gv": DOT, unsafe: DOT})
    if "\\" in unsafe:
        raw = raw.replace(unsafe.replace("\\", "/").encode(), unsafe.encode())
    job = reserve_upload(settings, "default", "safe", "unsafe.zip")
    with pytest.raises(ImportRequestError, match="unsafe"):
        accept_archive(settings, job, io.BytesIO(raw), "hash", len(raw))
    assert query_items(settings, job)["total"] == 0


def test_symlink_duplicate_and_damaged_archives(settings):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        link = zipfile.ZipInfo("link.gv")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, "target")
    job = reserve_upload(settings, "default", "safe", "unsafe.zip")
    with pytest.raises(ImportRequestError):
        accept_archive(settings, job, stream, "hash", len(stream.getvalue()))
    duplicate = zip_bytes({"Name.gv": DOT, "name.gv": DOT})
    with pytest.raises(ImportRequestError, match="duplicate"):
        accept_archive(settings, job, io.BytesIO(duplicate), "hash", len(duplicate))
    with pytest.raises(ImportRequestError, match="damaged"):
        accept_archive(settings, job, io.BytesIO(b"broken"), "hash", 6)


def test_limits_and_pagination(settings):
    limited = settings.model_copy(update={"process_library_import_max_files": 1})
    raw = zip_bytes({"a.gv": DOT, "b.gv": DOT})
    job = reserve_upload(limited, "default", "safe", "limits.zip")
    with pytest.raises(ImportRequestError):
        accept_archive(limited, job, io.BytesIO(raw), "hash", len(raw))
    reject_upload(settings, job, "test_rejected", "Rejected during test.")
    limited = settings.model_copy(update={"process_library_import_max_ratio": 1})
    raw = zip_bytes({"bomb.gv": "x" * 10000})
    job = reserve_upload(limited, "default", "safe", "ratio.zip")
    with pytest.raises(ImportRequestError, match="ratio"):
        accept_archive(limited, job, io.BytesIO(raw), "hash", len(raw))
    reject_upload(settings, job, "test_rejected", "Rejected during test.")
    limited = settings.model_copy(update={"process_library_import_max_file_bytes": 100})
    job = receive(limited, {"big.gv": DOT, "small.gv": "digraph { a -> b }"})
    drain(limited)
    assert query_jobs(limited, job)["failed"] == 1
    assert query_items(limited, job, page=1, page_size=1)["total"] == 2
    assert len(query_items(limited, job, page=2, page_size=1)["items"]) == 1


def test_leases_fence_stale_owner_and_recover_after_restart(settings):
    job = receive(settings, {"a.gv": DOT})
    first = claim_item(settings)
    assert claim_item(settings) is None
    with sqlite3.connect(settings.process_library_db_path) as connection:
        connection.execute("UPDATE import_items SET lease_until=0")
    recovered = claim_item(settings)
    assert recovered["attempts"] == 2
    result = prepare_source(DOT.encode(), "gv")
    finish_item(settings, first, result)
    assert query_jobs(settings, job)["pending"] == 1
    finish_item(settings, recovered, result)
    assert query_jobs(settings, job)["awaiting_description"] == 1
    finish_item(settings, recovered, result)
    with sqlite3.connect(settings.process_library_db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM process_versions").fetchone()[0] == 1


def test_retry_is_bounded_and_nonretryable_errors_are_rejected(settings):
    job = receive(settings, {"a.gv": DOT})
    def transient(*_):
        raise RuntimeError("sensitive error detail must never be stored")
    assert process_once(settings, converter=transient)
    item = query_items(settings, job)["items"][0]
    assert item["can_retry"] and "sensitive" not in item["error_message"]
    retry_item(settings, job, item["item_id"])
    assert process_once(settings, converter=transient)
    retry_item(settings, job, item["item_id"])
    assert process_once(settings, converter=transient)
    assert not query_items(settings, job)["items"][0]["can_retry"]
    with pytest.raises(ImportRequestError):
        retry_item(settings, job, item["item_id"])


def test_rate_limits_and_upload_expiry(settings):
    limited = settings.model_copy(update={"process_library_import_max_active_jobs": 1})
    job = reserve_upload(limited, "default", "safe", "one.zip")
    with pytest.raises(ImportRequestError) as caught:
        reserve_upload(limited, "default", "safe", "two.zip")
    assert caught.value.status_code == 429
    with sqlite3.connect(settings.process_library_db_path) as connection:
        connection.execute("UPDATE import_jobs SET receive_deadline=0")
    reserve_upload(limited, "default", "safe", "three.zip")
    assert query_jobs(limited, job)["status"] == "rejected"


def test_explicit_p1_upgrade_retains_versions_and_creates_backup(settings, tmp_path):
    original = library_store.publish_version(request(), settings.process_library_db_path)
    # Recreate the recognized P1 shape, including its old description CHECK.
    with sqlite3.connect(settings.process_library_db_path) as connection:
        for table in ("auth_attempts", "auth_sessions", "library_owners", "users", "library_active", "library_snapshots", "library_vectors", "library_tasks", "import_sources", "import_items", "import_payloads", "import_jobs"):
            connection.execute(f"DROP TABLE {table}")
        connection.execute("PRAGMA user_version=1")
    with pytest.raises(library_store.ProcessLibraryError, match="explicit migration"):
        reserve_upload(settings, "default", "safe", "one.zip")
    backup = tmp_path / "p1-backup.sqlite3"
    assert migrate_library(settings.process_library_db_path, str(backup))["status"] == "upgraded"
    assert read_version(settings.process_library_db_path, original.process_id)["checksum_sha256"] == content_hash(BPMN)
    assert backup.exists()
    assert receive(settings, {"a.gv": DOT})


def test_real_isolated_worker_cli(settings):
    job = receive(settings, {"a.gv": DOT})
    result = subprocess.run([sys.executable, "-m", "scripts.run_import_worker", "--database",
                             settings.process_library_db_path, "--drain"],
                            capture_output=True, text=True, timeout=45, check=False)
    assert result.returncode == 0, result.stdout
    assert query_jobs(settings, job)["awaiting_description"] == 1


@pytest.fixture
def http(settings, monkeypatch):
    from app import auth_api, import_api, main
    monkeypatch.setattr(import_api, "get_settings", lambda: settings)
    # Middleware must use this isolated database too, never the developer .env.
    monkeypatch.setattr(auth_api, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "settings", settings)
    def denied(*_, **__):
        raise AssertionError("P2 must not call model or recommendation providers")
    monkeypatch.setattr(main.recommendation_service, "recommend", denied)
    monkeypatch.setattr(main.generation_router, "route", denied)
    async def send(method, path, **kwargs):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            return await client.request(method, path, **kwargs)
    return lambda method, path, **kwargs: asyncio.run(send(method, path, **kwargs))


def test_http_real_receipt_lists_pages_and_permissions(http, settings):
    headers = {"X-Upload-Token": "test-token", "X-Import-Source": "fixture", "X-Archive-Name": "test.zip", "Content-Type": "application/zip"}
    raw = zip_bytes({"a.gv": DOT, "a.bpmn": BPMN})
    assert http("GET", "/v1/process-libraries/default/import-capabilities").status_code == 401
    assert http("POST", "/v1/process-libraries/default/imports", headers={**headers, "X-Upload-Token": "wrong"}, content=raw).status_code == 401
    result = http("POST", "/v1/process-libraries/default/imports", headers=headers, content=raw)
    assert result.status_code == 202, result.text
    job = result.json()["import_job_id"]
    assert http("GET", "/v1/process-libraries/imports", headers=headers).json()["total"] == 1
    assert http("GET", f"/v1/process-libraries/imports/{job}/items?page_size=1", headers=headers).json()["total"] == 2
    drain(settings)
    assert http("GET", f"/v1/process-libraries/imports/{job}", headers=headers).json()["awaiting_description"] == 2
    assert http("GET", f"/v1/process-libraries/imports/{job}/items?page_size=101", headers=headers).status_code == 422
    assert http("POST", "/v1/process-libraries/imaginary/imports", headers=headers, content=raw).status_code == 404
    settings.process_library_import_enabled = False
    assert http("POST", "/v1/process-libraries/default/imports", headers=headers, content=raw).status_code == 503


def test_http_bad_archive_and_streaming_size_errors(http, settings):
    headers = {"X-Upload-Token": "test-token", "X-Import-Source": "fixture", "X-Archive-Name": "test.zip", "Content-Type": "application/zip"}
    assert http("POST", "/v1/process-libraries/default/imports", headers=headers, content=b"broken").status_code == 400
    assert http("GET", "/v1/process-libraries/imports", headers=headers).json()["jobs"][0]["status"] == "rejected"
    settings.process_library_import_max_zip_bytes = 1024
    assert http("POST", "/v1/process-libraries/default/imports", headers=headers, content=b"x" * 1025).status_code == 413
