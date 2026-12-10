"""Versioned SQLite publication, migration and integrity regression checks."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.schemas import ProcessModelUploadRequest
from app.services import library_store
from app.services.library_store import (
    LibraryConflictError,
    LibraryNotFoundError,
    ProcessLibraryError,
    content_hash,
    list_versions,
    migrate_library,
    read_version,
)
from app.services.process_library import (
    BpmnValidationError,
    ProcessArtifactValidationError,
    publish_process_model,
)
from app.services.process_models import ProcessModelDetailService

BPMN = '''<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL">
 <process id="p"><startEvent id="s"/><task id="a" name="Approve"/><endEvent id="e"/>
 <sequenceFlow id="f1" sourceRef="s" targetRef="a"/>
 <sequenceFlow id="f2" sourceRef="a" targetRef="e"/></process>
</definitions>'''
DOT = '''digraph process {
 START_NODE [shape=circle]; "Approve" [shape=box]; END_NODE [shape=doublecircle];
 START_NODE -> "Approve"; "Approve" -> END_NODE;
}'''


def request(**changes):
    return ProcessModelUploadRequest(**{
        "format": "bpmn_xml", "content": BPMN, "notation": "bpmn",
        "title": "Approval", "description": "Manual explanation", **changes,
    })


def legacy_database(path, *, second_invalid=False):
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE process_models (
            process_id TEXT PRIMARY KEY, format TEXT NOT NULL, content TEXT NOT NULL,
            title TEXT NOT NULL, description TEXT NOT NULL, source_process_id TEXT,
            edit_summary TEXT, notation TEXT NOT NULL, normalized_graph TEXT,
            source_version_id TEXT, create_new_version INTEGER NOT NULL, created_at TEXT NOT NULL
        )""")
        values = ("process_legacy", "bpmn_xml", BPMN, "Old title", "Old manual text",
                  "source.gv", "old edit", "bpmn", None, "old-source", 1, "2026-01-01")
        db.execute("INSERT INTO process_models VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", values)
        if second_invalid:
            db.execute("INSERT INTO process_models VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("process_zbad", *values[1:10], 0, values[11]))


def test_publish_process_model_persists_bpmn_payload(tmp_path):
    path = str(tmp_path / "library.sqlite3")
    result = publish_process_model(request(), path)
    row = read_version(path, result.process_id)
    assert row["content"] == BPMN
    assert row["checksum_sha256"] == content_hash(BPMN)
    assert row["description_source"] == "manual"
    assert result.indexed is False
    assert result.version_id != result.process_id
    assert result.library_id == "default"
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT name FROM sqlite_master WHERE name='process_models'").fetchone() is None
    # New service/connection models a server restart; original XML is not reserialized.
    detail = ProcessModelDetailService(str(tmp_path), database_path=path).get(result.process_id)
    assert detail.source_representation.content == BPMN
    assert detail.editor_representation.content == BPMN
    assert detail.version_id == result.version_id
    assert detail.description_source == "manual"


def test_independent_processes_and_immutable_versions(tmp_path):
    path = str(tmp_path / "library.sqlite3")
    first = publish_process_model(request(), path)
    independent = publish_process_model(request(source_process_id=first.process_id), path)
    assert independent.process_id != first.process_id
    update = request(process_id=first.process_id, expected_version_id=first.version_id,
                     title="Version two", content=BPMN.replace("Approve", "Review"))
    second = publish_process_model(update, path)
    assert second.process_id == first.process_id
    assert second.version_id != first.version_id
    assert read_version(path, first.process_id)["title"] == "Version two"
    assert read_version(path, first.process_id, first.version_id)["content"] == BPMN
    assert read_version(path, first.process_id)["parent_version_id"] == first.version_id
    with pytest.raises(LibraryNotFoundError):
        read_version(path, independent.process_id, second.version_id)
    assert len(list_versions(path, first.process_id)) == 2
    metadata = ProcessModelDetailService(str(tmp_path), database_path=path).versions(first.process_id)
    assert sum(v.is_current for v in metadata.versions) == 1
    assert "content" not in metadata.model_dump_json()


def test_conflict_and_idempotency(tmp_path):
    path = str(tmp_path / "library.sqlite3")
    first = publish_process_model(request(), path, "create-one")
    assert publish_process_model(request(), path, "create-one") == first
    with pytest.raises(LibraryConflictError):
        publish_process_model(request(title="Different"), path, "create-one")
    with pytest.raises(LibraryConflictError):
        publish_process_model(request(process_id=first.process_id), path)
    update = request(process_id=first.process_id, expected_version_id=first.version_id)
    second = publish_process_model(update, path, "update-one")
    assert publish_process_model(update, path, "update-one") == second
    with pytest.raises(LibraryConflictError):
        publish_process_model(update, path)
    assert len(list_versions(path, first.process_id)) == 2


def test_concurrent_updates_have_one_winner(tmp_path):
    path = str(tmp_path / "library.sqlite3")
    first = publish_process_model(request(), path)
    update = request(process_id=first.process_id, expected_version_id=first.version_id)
    def attempt(_):
        try:
            return publish_process_model(update, path).version_id
        except LibraryConflictError:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert results.count("conflict") == 1
    assert len(list_versions(path, first.process_id)) == 2


def test_failed_validation_and_write_leave_current_unchanged(tmp_path, monkeypatch):
    path = str(tmp_path / "library.sqlite3")
    first = publish_process_model(request(), path)
    with pytest.raises(BpmnValidationError):
        publish_process_model(request(process_id=first.process_id, content="<definitions/>"), path)
    insert = library_store._insert_version
    def fail_after_insert(*args, **kwargs):
        insert(*args, **kwargs)
        raise sqlite3.OperationalError("injected disk write error")
    monkeypatch.setattr(library_store, "_insert_version", fail_after_insert)
    with pytest.raises(ProcessLibraryError):
        publish_process_model(request(process_id=first.process_id,
                                      expected_version_id=first.version_id), path)
    assert read_version(path, first.process_id)["version_id"] == first.version_id
    assert len(list_versions(path, first.process_id)) == 1


@pytest.mark.parametrize("content", [BPMN.replace("<definitions", "<!DOCTYPE x><definitions", 1),
                                    "<!ENTITY x 'hi'>" + BPMN,
                                    "x" * 700_000 + "中" * 500_000],
                         ids=["doctype", "entity", "byte-limit"])
def test_publication_boundary_rejects_declarations_and_byte_limit(tmp_path, content):
    with pytest.raises(ProcessArtifactValidationError):
        publish_process_model(request(content=content), str(tmp_path / "library.sqlite3"))
    assert not (tmp_path / "library.sqlite3").exists()


@pytest.mark.parametrize("content,editable", [(DOT, True), ("digraph { a [shape=hexagon]; a -> b; }", False)])
def test_dot_keeps_source_when_conversion_fails(tmp_path, content, editable):
    path = str(tmp_path / "library.sqlite3")
    result = publish_process_model(request(format="dot", notation="workflow_graph", content=content), path)
    detail = ProcessModelDetailService(str(tmp_path), database_path=path).get(result.process_id)
    assert detail.source_representation.content == content
    assert detail.capabilities.edit is editable
    assert (detail.editor_representation is not None) is editable
    before = (tmp_path / "library.sqlite3").read_bytes()
    ProcessModelDetailService(str(tmp_path), database_path=path).get(result.process_id)
    assert (tmp_path / "library.sqlite3").read_bytes() == before


@pytest.mark.parametrize("format,notation,content", [
    ("pnml", "petri_net", "<pnml><net id='n'/></pnml>"),
    ("process_graph_json", "workflow_graph", json.dumps({
        "schema_version": "1.0", "notation": "workflow_graph",
        "nodes": [{"id": "s", "kind": "start_event"}, {"id": "e", "kind": "end_event"}],
        "edges": [{"id": "f", "source": "s", "target": "e"}], "groups": [], "metadata": {},
    })),
])
def test_other_formats_remain_source_only(tmp_path, format, notation, content):
    path = str(tmp_path / "library.sqlite3")
    result = publish_process_model(request(format=format, notation=notation, content=content), path)
    detail = ProcessModelDetailService(str(tmp_path), database_path=path).get(result.process_id)
    assert detail.source_representation.content == content
    assert detail.capabilities.edit is False
    assert detail.editor_representation is None


def test_reads_do_not_create_database_and_legacy_reads_stay_separate(tmp_path):
    path = tmp_path / "absent" / "library.sqlite3"
    service = ProcessModelDetailService(str(tmp_path), database_path=str(path))
    with pytest.raises(LibraryNotFoundError):
        service.get("process_missing")
    assert not path.parent.exists()
    (tmp_path / "one.gv").write_text(DOT)
    assert service.get("one.gv").source_representation.content == DOT


@pytest.mark.parametrize("table,column", [("artifacts", "content"), ("descriptions", "content")])
def test_corrupt_content_does_not_get_returned(tmp_path, table, column):
    path = str(tmp_path / "library.sqlite3")
    result = publish_process_model(request(), path)
    with sqlite3.connect(path) as db:
        db.execute(f"UPDATE {table} SET {column}='tampered'")
    with pytest.raises(ProcessLibraryError, match="integrity"):
        read_version(path, result.process_id)


def test_explicit_backup_migration_preserves_identity_and_is_repeatable(tmp_path):
    path, backup = tmp_path / "legacy.sqlite3", tmp_path / "backup.sqlite3"
    legacy_database(path)
    before = path.read_bytes()
    with pytest.raises(ProcessLibraryError, match="migration"):
        publish_process_model(request(), str(path))
    with pytest.raises(ProcessLibraryError, match="migration"):
        read_version(str(path), "process_legacy")
    assert path.read_bytes() == before
    result = migrate_library(str(path), str(backup))
    assert result["rows"] == 1
    row = read_version(str(path), "process_legacy")
    assert row["content"] == BPMN
    assert row["source_process_id"] == "source.gv"
    assert row["source_version_id"] == "old-source"
    assert row["parent_version_id"] is None
    assert row["created_at"] == "2026-01-01"
    with sqlite3.connect(backup) as db:
        assert db.execute("SELECT content FROM process_models").fetchone()[0] == BPMN
    assert migrate_library(str(path))["status"] == "already_current"


def test_migration_rolls_back_all_rows_on_failure(tmp_path):
    path, backup = tmp_path / "legacy.sqlite3", tmp_path / "backup.sqlite3"
    legacy_database(path, second_invalid=True)
    with pytest.raises(ProcessLibraryError):
        migrate_library(str(path), str(backup))
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM process_models").fetchone()[0] == 2
        assert db.execute("SELECT name FROM sqlite_master WHERE name='processes'").fetchone() is None
    assert backup.exists()


def test_unknown_schema_and_backup_overwrite_refused(tmp_path):
    path = tmp_path / "unknown.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unrelated(id TEXT)")
    before = path.read_bytes()
    with pytest.raises(ProcessLibraryError, match="Unrecognized"):
        migrate_library(str(path))
    assert path.read_bytes() == before
    legacy = tmp_path / "legacy.sqlite3"
    legacy_database(legacy)
    backup = tmp_path / "existing.sqlite3"
    backup.write_bytes(b"do not replace")
    with pytest.raises(ProcessLibraryError):
        migrate_library(str(legacy), str(backup))
    assert backup.read_bytes() == b"do not replace"


def test_missing_source_record_is_corruption_not_not_found(tmp_path):
    path = str(tmp_path / "library.sqlite3")
    result = publish_process_model(request(), path)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM artifacts")
    with pytest.raises(ProcessLibraryError, match="missing"):
        read_version(path, result.process_id)
    with pytest.raises(ProcessLibraryError, match="incomplete"):
        list_versions(path, result.process_id)


def test_same_request_concurrently_is_idempotent(tmp_path):
    path = str(tmp_path / "library.sqlite3")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: publish_process_model(request(), path, "same-key"), range(2)))
    assert results[0] == results[1]
    assert len(list_versions(path, results[0].process_id)) == 1
