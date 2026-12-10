"""Isolated P3 integration: fixed Model2Text output and mock remote embeddings only."""
import json
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from app.services import library_pipeline as pipeline
from app.services.library_catalog import query_processes
from app.services.library_store import ProcessLibraryError, migrate_library, read_version
from app.services.process_models import ProcessModelDetailService
from app.services.recommender import RecommendationService
from app.schemas import ProcessAssistantRequest
from app.services.assistant import ProcessAssistantService
from app.services.generation import GenerationRouter
from tests.test_process_imports import settings as settings, http as http, receive, drain
from tests.test_process_library import BPMN, DOT


class FixedGenerator:
    identity = {"provider": "test_mock", "model": "fixed-description", "lora": "test-only"}

    def generate_narrative(self, dot):
        assert "->" in dot
        return ("Approve" if 'Approve' in dot else "Review") + " request then archive the approval."


def factory(calls, *, fail=False, dimensions=pipeline.DIMENSIONS):
    from model2text.retriever import SemanticRetriever
    def create(**kwargs):
        calls.append(kwargs)
        if fail:
            raise TimeoutError("Do not disclose upstream details")
        vectors = []
        for index, text in enumerate(kwargs["input"]):
            vector = [0.0] * dimensions
            vector[0 if "Approve" in text else 1] = 1.0
            vectors.append(SimpleNamespace(embedding=vector, index=index))
        return SimpleNamespace(data=vectors)
    return lambda: SemanticRetriever(client=SimpleNamespace(embeddings=SimpleNamespace(create=create)))


def run_pipeline(settings, generator=None, retriever_factory=None):
    generator = generator or FixedGenerator()
    retriever_factory = retriever_factory or factory([])
    count = 0
    while pipeline.process_stage_once(settings, generator, retriever_factory):
        count += 1
        assert count < 30
    return count


def prepare(settings, files=None):
    settings.process_library_index_enabled = True
    job = receive(settings, files or {"a.bpmn": BPMN, "b.gv": DOT})
    drain(settings)
    return job


def test_mixed_sources_description_vectors_recommendation_and_restart(settings, monkeypatch):
    from app.services.process_imports import query_jobs, query_items
    job = prepare(settings)
    assert query_jobs(settings, job)["polling_required"]
    calls = []
    assert run_pipeline(settings, retriever_factory=factory(calls)) == 4
    assert len(calls) == 1  # Equal text in the same embedding space reuses its vector.
    assert all(c["model"] == "text-embedding-3-large" for c in calls)
    page = query_processes(settings)
    assert page["counts"] == {"total": 2, "ready": 2, "pending": 0}
    assert len(query_processes(settings, status="ready")["items"]) == 2
    assert query_processes(settings, query="missing")["total"] == 0
    assert query_jobs(settings, job)["indexed"] == 2
    assert query_jobs(settings, job)["awaiting_description"] == 0
    assert all(i["indexed"] for i in query_items(settings, job)["items"])
    details = ProcessModelDetailService(".", database_path=settings.process_library_db_path)
    for item in page["items"]:
        stored = read_version(settings.process_library_db_path, item["process_id"], item["version_id"])
        assert stored["content"] == (BPMN if stored["format"] == "bpmn_xml" else DOT)
        detail = details.get(item["process_id"], item["version_id"])
        assert detail.editor_representation.format == "bpmn_xml"
        assert detail.indexed
    with sqlite3.connect(settings.process_library_db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM descriptions WHERE source_type='model'").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM library_vectors").fetchone()[0] == 2
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        config = json.loads(connection.execute("SELECT processing_config FROM descriptions WHERE source_type='model' LIMIT 1").fetchone()[0])
        assert config["provider"] == "test_mock"
        assert connection.execute("SELECT COUNT(*) FROM artifacts WHERE role='derived' AND parent_artifact_id IS NOT NULL").fetchone()[0] == 2
    retriever = factory([])()
    retriever.index_documents([{"id": "legacy.gv", "text": "Legacy unrelated process"}])
    original = retriever.corpus_dense_embeddings.copy()
    service = RecommendationService(settings)
    monkeypatch.setattr(service, "_initialize", lambda: None)
    service._retriever = retriever
    service._rewriter = SimpleNamespace(rewrite=lambda q: q)
    settings.flowseek_rerank_enabled = False
    response = ProcessAssistantService(service, GenerationRouter()).assist(ProcessAssistantRequest(query="Approve request"))
    assert response.status == "recommended"
    candidate = response.candidates[0]
    assert candidate.version_id and candidate.snapshot_id
    assert details.get(candidate.process_id, candidate.version_id).editor_representation.format == "bpmn_xml"
    np.testing.assert_array_equal(retriever.corpus_dense_embeddings, original)
    assert retriever.corpus_ids == ["legacy.gv"]
    restarted = settings.model_copy()
    assert run_pipeline(restarted) == 0
    assert pipeline.active_snapshot(restarted.process_library_db_path)["snapshot_id"] == candidate.snapshot_id


def test_repeat_new_version_incremental_and_snapshot_rollback(settings):
    prepare(settings, {"a.gv": DOT})
    calls = []
    run_pipeline(settings, retriever_factory=factory(calls))
    first = pipeline.active_snapshot(settings.process_library_db_path)
    receive(settings, {"a.gv": DOT}); drain(settings)
    assert run_pipeline(settings, retriever_factory=factory(calls)) == 0
    assert len(calls) == 1
    receive(settings, {"a.gv": DOT.replace("Approve", "Review")}); drain(settings)
    assert pipeline.active_snapshot(settings.process_library_db_path)["snapshot_id"] == first["snapshot_id"]
    run_pipeline(settings, retriever_factory=factory(calls))
    second = pipeline.active_snapshot(settings.process_library_db_path)
    assert len(second["rows"]) == 1
    assert second["rows"][0]["version_id"] != first["rows"][0]["version_id"]
    assert len(calls) == 2
    # A completed recommendation continues to resolve its exact original version.
    assert read_version(settings.process_library_db_path, first["rows"][0]["process_id"], first["rows"][0]["version_id"])["content"] == DOT
    pipeline.activate_snapshot(settings.process_library_db_path, first["snapshot_id"], pipeline.embedding_space(settings))
    assert pipeline.active_snapshot(settings.process_library_db_path)["snapshot_id"] == first["snapshot_id"]


@pytest.mark.parametrize("failure", ["description", "embedding", "dimensions", "publish"])
def test_failures_keep_old_snapshot_and_can_retry(settings, monkeypatch, failure):
    prepare(settings, {"a.gv": DOT}); run_pipeline(settings)
    old = pipeline.active_snapshot(settings.process_library_db_path)
    receive(settings, {"b.gv": DOT.replace("Approve", "Review")}); drain(settings)
    class Broken(FixedGenerator):
        def generate_narrative(self, dot):
            raise RuntimeError("sensitive input")
    if failure == "description":
        run_pipeline(settings, generator=Broken())
    else:
        assert pipeline.process_stage_once(settings, FixedGenerator(), factory([]))
        with monkeypatch.context() as patch:
            if failure == "publish":
                patch.setattr(pipeline, "_publish", lambda *a: (_ for _ in ()).throw(ValueError("bad snapshot")))
            run_pipeline(settings, retriever_factory=factory([], fail=failure == "embedding", dimensions=2 if failure == "dimensions" else pipeline.DIMENSIONS))
    assert pipeline.active_snapshot(settings.process_library_db_path)["snapshot_id"] == old["snapshot_id"]
    issue = query_processes(settings, status="issues")["items"][0]
    assert issue["can_retry"] and not issue["indexed"]
    assert "sensitive" not in issue["error_code"]
    pipeline.retry_stage(settings, issue["version_id"])
    run_pipeline(settings)
    assert query_processes(settings)["counts"]["ready"] == 2


def test_expired_worker_fencing_and_resume(settings):
    prepare(settings, {"a.gv": DOT})
    old = pipeline.claim_stage(settings)
    with sqlite3.connect(settings.process_library_db_path) as connection:
        connection.execute("UPDATE library_tasks SET lease_until=0")
    assert run_pipeline(settings) == 2
    with sqlite3.connect(settings.process_library_db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM descriptions WHERE source_type='model'").fetchone()[0] == 1
        assert connection.execute("SELECT lease_token FROM library_tasks").fetchone()[0] != old["lease_token"]


def test_explicit_v2_migration_and_unknown_space_refusal(settings, tmp_path):
    prepare(settings, {"a.gv": DOT})
    with sqlite3.connect(settings.process_library_db_path) as connection:
        for table in ("auth_attempts", "auth_sessions", "library_owners", "users", "library_active", "library_snapshots", "library_vectors", "library_tasks"):
            connection.execute(f"DROP TABLE {table}")
        connection.execute("PRAGMA user_version=2")
    with pytest.raises(ProcessLibraryError, match="migration"):
        pipeline.claim_stage(settings)
    result = migrate_library(settings.process_library_db_path, str(tmp_path / "v2-backup.sqlite3"))
    assert result["from_version"] == 2
    run_pipeline(settings)
    with pytest.raises(ProcessLibraryError, match="space"):
        pipeline.active_snapshot(settings.process_library_db_path, "different-space")


def test_unsupported_bpmn_retained_previewable_without_partial_dot(settings):
    receive(settings, {"unsupported.bpmn": BPMN.replace('<task id="a" name="Approve"/>', '<subProcess id="a"><task id="nested"/></subProcess>'), "good.gv": DOT})
    drain(settings)
    items = query_processes(settings)["items"]
    bpmn = next(i for i in items if i["format"] == "bpmn_xml")
    detail = ProcessModelDetailService(".", database_path=settings.process_library_db_path).get(bpmn["process_id"])
    assert "subProcess" in detail.editor_representation.content
    assert detail.source_representation == detail.editor_representation
    with sqlite3.connect(settings.process_library_db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM artifacts WHERE role='derived' AND version_id=?", (bpmn["version_id"],)).fetchone()[0] == 0


def test_one_description_failure_does_not_block_peer(settings):
    prepare(settings, {"bad.gv": DOT.replace("Approve", "FAIL"), "good.gv": DOT})
    class Selective(FixedGenerator):
        def generate_narrative(self, dot):
            if "FAIL" in dot:
                raise RuntimeError("fixture failure")
            return super().generate_narrative(dot)
    run_pipeline(settings, generator=Selective())
    assert query_processes(settings, status="ready")["total"] == 1
    assert query_processes(settings, status="issues")["total"] == 1


def test_protected_catalog_routes_return_exact_original(settings, monkeypatch):
    from fastapi import HTTPException
    from app import import_api
    prepare(settings)
    monkeypatch.setattr(import_api, "get_settings", lambda: settings)
    with pytest.raises(HTTPException) as denied:
        import_api.authorized_settings("wrong")
    assert denied.value.status_code == 401
    authorized = import_api.authorized_settings("test-token")
    page = import_api.list_processes(authorized, q="", status="", page=1, page_size=20)
    row = next(i for i in page["items"] if i["format"] == "bpmn_xml")
    detail = import_api.process_detail(row["process_id"], row["version_id"], authorized)
    assert detail.source_representation.content == BPMN
    assert detail.editor_representation.content == BPMN


def test_http_catalog_permissions_filters_and_exact_version(http, settings):
    prepare(settings)
    headers = {"X-Upload-Token": "test-token"}
    assert http("GET", "/v1/process-libraries/default/processes").status_code == 401
    listing = http("GET", "/v1/process-libraries/default/processes?status=pending", headers=headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    from app.schemas import ProcessModelUploadRequest
    from app.services.library_store import publish_version
    published = publish_version(ProcessModelUploadRequest(format="dot", notation="workflow_graph", content=DOT,
        title="Unqueued source", description="Manual source without a processing task."), settings.process_library_db_path)
    not_queued = http("GET", "/v1/process-libraries/default/processes?status=not_queued", headers=headers)
    assert not_queued.status_code == 200
    assert not_queued.json()["total"] == 1
    assert not_queued.json()["items"][0]["process_id"] == published.process_id
    assert all(item["processing_status"] == "not_queued" and not item["indexed"] for item in not_queued.json()["items"])
    row = next(i for i in listing.json()["items"] if i["format"] == "bpmn_xml")
    path = f'/v1/process-libraries/default/processes/{row["process_id"]}/versions/{row["version_id"]}'
    detail = http("GET", path, headers=headers)
    assert detail.status_code == 200
    assert detail.json()["source_representation"]["content"] == BPMN
    assert detail.json()["editor_representation"]["format"] == "bpmn_xml"
    assert http("GET", "/v1/process-libraries/default/processes?status=invalid", headers=headers).status_code == 422

@pytest.mark.parametrize('content,format,notation', [(BPMN, 'bpmn_xml', 'bpmn'), (DOT, 'dot', 'workflow_graph')])
def test_single_publication_automatically_reaches_snapshot(settings, content, format, notation):
    from app.schemas import ProcessModelUploadRequest
    from app.services.process_library import publish_process_model
    settings.process_library_index_enabled = True
    # Initialize the same migrated store as imports, without importing a file.
    prepare(settings, {'seed.gv': DOT})
    run_pipeline(settings)
    saved = publish_process_model(ProcessModelUploadRequest(
        content=content, format=format, notation=notation,
        title='Saved workflow', description='Manual metadata'), settings.process_library_db_path)
    assert run_pipeline(settings) == 2
    snapshot = pipeline.active_snapshot(settings.process_library_db_path)
    assert any(r['version_id'] == saved.version_id for r in snapshot['rows'])
    assert run_pipeline(settings) == 0
    with sqlite3.connect(settings.process_library_db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts WHERE version_id=? AND role='derived'", (saved.version_id,)).fetchone()[0] == 1


def test_worker_automatically_runs_configured_pipeline(settings, monkeypatch):
    import sys
    from scripts import run_import_worker
    settings.process_library_index_enabled = True
    monkeypatch.setattr(run_import_worker, 'Settings', lambda: settings)
    monkeypatch.setattr(run_import_worker, 'process_once', lambda s: False)
    monkeypatch.setattr(pipeline, 'LocalDescriptionGenerator', lambda: object())
    pending = iter([True, False])
    calls = []
    def stage(s, generator, retriever_factory):
        calls.append(s)
        return next(pending)
    monkeypatch.setattr(pipeline, 'process_stage_once', stage)
    monkeypatch.setattr(sys, 'argv', ['run_import_worker', '--drain'])
    assert run_import_worker.main() == 0
    assert len(calls) == 2
