"""Transactional SQLite authority for immutable process versions and assets.

No model or conversion imports. Reads use mode=ro and never create/migrate data.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.schemas import ProcessModelUploadRequest, ProcessModelUploadResponse
from app.services.auth_context import library_id as request_library
from app.services.auth_schema import AUTH_COLUMNS
from app.services.auth_schema import upgrade as upgrade_auth
from app.services.import_schema import IMPORT_COLUMNS, IMPORT_DDL
from app.services.library_pipeline_schema import PIPELINE_COLUMNS, PIPELINE_DDL

SCHEMA_VERSION = 4
LEGACY_COLUMNS = (
    "process_id", "format", "content", "title", "description", "source_process_id",
    "edit_summary", "notation", "normalized_graph", "source_version_id",
    "create_new_version", "created_at",
)


class ProcessLibraryError(RuntimeError):
    """Unavailable, corrupt or unmigrated storage; safe to expose as service error."""


class LibraryConflictError(ProcessLibraryError):
    """Stale update or incompatible use of an idempotency key."""


class LibraryNotFoundError(ProcessLibraryError):
    """Requested process, library or version does not exist."""


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


@contextmanager
def _connect(database_path: str, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    path = Path(database_path).resolve()
    connection = None
    try:
        if write:
            path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(path, timeout=5, isolation_level=None)
        else:
            if not path.is_file():
                raise LibraryNotFoundError("Process database does not exist")
            connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                                         timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield connection
        connection.commit()
    except (OSError, sqlite3.Error, UnicodeError) as exc:
        raise ProcessLibraryError("Process library is unavailable or corrupt") from exc
    finally:
        if connection is not None:
            if connection.in_transaction:
                connection.rollback()
            connection.close()


_DDL = (
    """CREATE TABLE libraries (
        library_id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE processes (
        process_id TEXT PRIMARY KEY, library_id TEXT NOT NULL REFERENCES libraries(library_id),
        current_version_id TEXT, created_at TEXT NOT NULL,
        FOREIGN KEY (current_version_id, process_id)
          REFERENCES process_versions(version_id, process_id) DEFERRABLE INITIALLY DEFERRED)""",
    """CREATE TABLE process_versions (
        version_id TEXT PRIMARY KEY, process_id TEXT NOT NULL REFERENCES processes(process_id),
        parent_version_id TEXT, title TEXT NOT NULL, source_process_id TEXT,
        source_version_id TEXT, edit_summary TEXT, normalized_graph TEXT,
        created_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status='published'),
        UNIQUE(version_id, process_id),
        FOREIGN KEY(parent_version_id, process_id)
          REFERENCES process_versions(version_id, process_id))""",
    """CREATE TABLE artifacts (
        artifact_id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES process_versions(version_id),
        role TEXT NOT NULL CHECK(role IN ('source','derived')), format TEXT NOT NULL,
        notation TEXT NOT NULL, content TEXT NOT NULL, checksum_sha256 TEXT NOT NULL,
        byte_size INTEGER NOT NULL, parent_artifact_id TEXT REFERENCES artifacts(artifact_id),
        processing_fingerprint TEXT, created_at TEXT NOT NULL)""",
    "CREATE UNIQUE INDEX one_source_per_version ON artifacts(version_id) WHERE role='source'",
    """CREATE TABLE descriptions (
        description_id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES process_versions(version_id),
        content TEXT NOT NULL, checksum_sha256 TEXT NOT NULL,
        source_type TEXT NOT NULL CHECK(source_type IN ('manual','model','import_metadata')),
        input_sha256 TEXT NOT NULL, processing_config TEXT NOT NULL,
        created_at TEXT NOT NULL)""",
    "CREATE UNIQUE INDEX one_manual_description ON descriptions(version_id) WHERE source_type IN ('manual','import_metadata')",
    """CREATE TABLE publication_requests (
        idempotency_key TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL,
        response_json TEXT NOT NULL, version_id TEXT NOT NULL REFERENCES process_versions(version_id))""",
)

_TABLE_COLUMNS = {
    "libraries": {"library_id", "title", "created_at"},
    "processes": {"process_id", "library_id", "current_version_id", "created_at"},
    "process_versions": {"version_id", "process_id", "parent_version_id", "title",
                         "source_process_id", "source_version_id", "edit_summary",
                         "normalized_graph", "created_at", "status"},
    "artifacts": {"artifact_id", "version_id", "role", "format", "notation", "content",
                  "checksum_sha256", "byte_size", "parent_artifact_id",
                  "processing_fingerprint", "created_at"},
    "descriptions": {"description_id", "version_id", "content", "checksum_sha256",
                     "source_type", "input_sha256", "processing_config", "created_at"},
    "publication_requests": {"idempotency_key", "request_sha256", "response_json", "version_id"},
}


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )}


def _schema_kind(connection: sqlite3.Connection) -> str:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    tables = _tables(connection)
    if version == 0 and not tables:
        return "empty"
    if version == 0 and tables == {"process_models"}:
        columns = connection.execute("PRAGMA table_info(process_models)").fetchall()
        if tuple(row[1] for row in columns) == LEGACY_COLUMNS:
            required = {"format", "content", "title", "description", "notation",
                        "create_new_version", "created_at"}
            if all(row[2].upper() == ("INTEGER" if row[1] == "create_new_version" else "TEXT")
                   and bool(row[3]) == (row[1] in required)
                   and row[5] == int(row[1] == "process_id") for row in columns):
                return "legacy"
    expected_tables = dict(_TABLE_COLUMNS)
    if version >= 2:
        expected_tables.update(IMPORT_COLUMNS)
    if version >= 3:
        expected_tables.update(PIPELINE_COLUMNS)
    if version >= 4:
        expected_tables.update(AUTH_COLUMNS)
    if version in {1, 2, 3, SCHEMA_VERSION} and tables == set(expected_tables):
        for table, expected in expected_tables.items():
            if {row[1] for row in connection.execute(f"PRAGMA table_info({table})")} != expected:
                break
        else:
            return "current"
    raise ProcessLibraryError("Unrecognized process library schema; refusing to modify it")


def _initialize(connection: sqlite3.Connection) -> None:
    for statement in _DDL:
        connection.execute(statement)
    for statement in IMPORT_DDL:
        connection.execute(statement)
    for statement in PIPELINE_DDL:
        connection.execute(statement)
    connection.execute("INSERT INTO libraries VALUES (?, ?, ?)", ("default", "Default", _now()))
    upgrade_auth(connection)


def _require_current(connection: sqlite3.Connection) -> None:
    if _schema_kind(connection) != "current":
        raise ProcessLibraryError("Process library requires explicit migration: python -m scripts.migrate_process_library")


def _insert_version(connection: sqlite3.Connection, request: ProcessModelUploadRequest,
                    process_id: str, version_id: str, created_at: str,
                    parent: str | None, *, normalized_json: str | None = None,
                    description_source: str = "manual") -> None:
    if normalized_json is None and request.normalized_graph is not None:
        normalized_json = request.normalized_graph.model_dump_json()
    connection.execute(
        "INSERT INTO process_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'published')",
        (version_id, process_id, parent, request.title, request.source_process_id,
         request.source_version_id, request.edit_summary, normalized_json, created_at),
    )
    checksum = content_hash(request.content)
    connection.execute("INSERT INTO artifacts VALUES (?, ?, 'source', ?, ?, ?, ?, ?, NULL, NULL, ?)",
                       (_id("artifact"), version_id, request.format, request.notation,
                        request.content, checksum, len(request.content.encode("utf-8")), created_at))
    connection.execute("INSERT INTO descriptions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (_id("description"), version_id, request.description,
                        content_hash(request.description), description_source, checksum,
                        json.dumps({"source": description_source, "model": "not_applicable"}), created_at))
    connection.execute("UPDATE processes SET current_version_id=? WHERE process_id=?",
                       (version_id, process_id))


def publish_version(request: ProcessModelUploadRequest, database_path: str,
                    idempotency_key: str | None = None) -> ProcessModelUploadResponse:
    """Publish prevalidated content atomically; caller owns notation validation."""
    scoped = request_library()
    if scoped:
        if request.library_id not in {"default", scoped}:
            raise LibraryNotFoundError("Process library not found")
        request = request.model_copy(update={"library_id": scoped})
        if idempotency_key:
            idempotency_key = scoped + ":" + idempotency_key
    fingerprint = content_hash(json.dumps(request.model_dump(mode="json"),
                                         ensure_ascii=False, sort_keys=True))
    with _connect(database_path, write=True) as connection:
        if _schema_kind(connection) == "empty":
            _initialize(connection)
        _require_current(connection)
        if scoped and request.process_id and not connection.execute(
            "SELECT 1 FROM processes WHERE process_id=? AND library_id=?", (request.process_id, scoped)
        ).fetchone():
            raise LibraryNotFoundError("Process not found")
        if idempotency_key:
            previous = connection.execute("SELECT * FROM publication_requests WHERE idempotency_key=?",
                                          (idempotency_key,)).fetchone()
            if previous:
                if previous["request_sha256"] != fingerprint:
                    raise LibraryConflictError("Idempotency-Key was used for a different request")
                try:
                    response = ProcessModelUploadResponse.model_validate_json(previous["response_json"])
                except ValueError as exc:
                    raise ProcessLibraryError("Stored idempotency response is corrupt") from exc
                saved = connection.execute(
                    _VERSION_QUERY + " WHERE v.version_id=?", (previous["version_id"],)
                ).fetchone()
                if saved is None:
                    raise ProcessLibraryError("Stored idempotency version is missing")
                stored = _verified(saved)
                if any(getattr(response, field) != stored[field] for field in (
                    "process_id", "library_id", "version_id", "checksum_sha256", "created_at"
                )):
                    raise ProcessLibraryError("Stored idempotency response failed integrity verification")
                return response
        if not connection.execute("SELECT 1 FROM libraries WHERE library_id=?",
                                  (request.library_id,)).fetchone():
            raise LibraryNotFoundError("Process library not found")
        process_id = request.process_id or _id("process")
        parent = None
        created_at, version_id = _now(), _id("version")
        if request.process_id:
            process = connection.execute("SELECT * FROM processes WHERE process_id=? AND library_id=?",
                                         (process_id, request.library_id)).fetchone()
            if process is None:
                raise LibraryNotFoundError("Process not found in this library")
            if not request.expected_version_id or request.expected_version_id != process["current_version_id"]:
                raise LibraryConflictError("expected_version_id must match the current version")
            parent = process["current_version_id"]
        else:
            if request.expected_version_id is not None:
                raise LibraryConflictError("expected_version_id requires process_id")
            connection.execute("INSERT INTO processes VALUES (?, ?, NULL, ?)",
                               (process_id, request.library_id, created_at))
        _insert_version(connection, request, process_id, version_id, created_at, parent)
        response = ProcessModelUploadResponse(
            process_id=process_id, status="published", created_at=created_at,
            library_id=request.library_id, version_id=version_id,
            checksum_sha256=content_hash(request.content),
        )
        if idempotency_key:
            connection.execute("INSERT INTO publication_requests VALUES (?, ?, ?, ?)",
                               (idempotency_key, fingerprint, response.model_dump_json(), version_id))
        return response


_VERSION_QUERY = """
 SELECT p.library_id, p.current_version_id, v.*, a.format, a.notation, a.content,
        a.checksum_sha256, a.byte_size, d.content AS description,
        d.checksum_sha256 AS description_sha256, d.source_type AS description_source,
        d.input_sha256 AS description_input_sha256
 FROM processes p JOIN process_versions v ON p.process_id=v.process_id
 JOIN artifacts a ON a.version_id=v.version_id AND a.role='source'
 JOIN descriptions d ON d.version_id=v.version_id AND d.source_type IN ('manual','import_metadata')
"""


def _verified(row: sqlite3.Row) -> dict:
    value = dict(row)
    try:
        valid = (
            content_hash(value["content"]) == value["checksum_sha256"]
            and len(value["content"].encode("utf-8")) == value["byte_size"]
            and content_hash(value["description"]) == value["description_sha256"]
            and value["description_input_sha256"] == value["checksum_sha256"]
            and value["format"] in {"bpmn_xml", "dot", "pnml", "process_graph_json"}
            and value["notation"] in {"bpmn", "workflow_graph", "petri_net", "unknown"}
        )
    except (TypeError, AttributeError, UnicodeError):
        valid = False
    if not valid:
        raise ProcessLibraryError("Stored process content failed integrity verification")
    return value


def read_version(database_path: str, process_id: str, version_id: str | None = None) -> dict:
    with _connect(database_path) as connection:
        _require_current(connection)
        process = connection.execute("SELECT current_version_id,library_id FROM processes WHERE process_id=?",
                                     (process_id,)).fetchone()
        if process is None or (request_library() and process["library_id"] != request_library()):
            raise LibraryNotFoundError("Process not found")
        selected_version = version_id or process["current_version_id"]
        if not connection.execute(
            "SELECT 1 FROM process_versions WHERE process_id=? AND version_id=?",
            (process_id, selected_version),
        ).fetchone():
            if version_id is None:
                raise ProcessLibraryError("Stored current version reference is corrupt")
            raise LibraryNotFoundError("Process version not found")
        condition = "v.version_id=?" if version_id else "v.version_id=p.current_version_id"
        args = (process_id, version_id) if version_id else (process_id,)
        row = connection.execute(_VERSION_QUERY + " WHERE p.process_id=? AND " + condition, args).fetchone()
        if row is None:
            raise ProcessLibraryError("Stored version is missing its source or description")
        return _verified(row)


def list_versions(database_path: str, process_id: str) -> list[dict]:
    with _connect(database_path) as connection:
        _require_current(connection)
        if not connection.execute("SELECT 1 FROM processes WHERE process_id=? AND (? IS NULL OR library_id=?)",
                                  (process_id, request_library(), request_library())).fetchone():
            raise LibraryNotFoundError("Process not found")
        rows = [_verified(row) for row in connection.execute(
            _VERSION_QUERY + " WHERE p.process_id=? ORDER BY v.created_at DESC, v.version_id DESC",
            (process_id,),
        )]
        count = connection.execute("SELECT COUNT(*) FROM process_versions WHERE process_id=?",
                                   (process_id,)).fetchone()[0]
        if not rows or len(rows) != count or sum(
            row["version_id"] == row["current_version_id"] for row in rows
        ) != 1:
            raise ProcessLibraryError("Stored version history is incomplete or corrupt")
        return rows


def migrate_library(database_path: str, backup_path: str | None = None) -> dict:
    """Explicit backup and transactional migration; never called by HTTP reads/writes."""
    path = Path(database_path).resolve()
    if not path.is_file():
        raise LibraryNotFoundError("Database does not exist; nothing to migrate")
    with _connect(str(path), write=True) as connection:
        kind = _schema_kind(connection)
        old_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if kind == "current" and old_version == SCHEMA_VERSION:
            return {"status": "already_current", "schema_version": SCHEMA_VERSION}
        if kind not in {"legacy", "current"}:
            raise ProcessLibraryError("Only the recognized legacy publication table can be migrated")
        backup = Path(backup_path).resolve() if backup_path else path.with_name(
            path.name + f".backup-{uuid4().hex}.sqlite3")
        if backup == path:
            raise ProcessLibraryError("Backup must be a separate file")
        backup.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents overwriting existing backups.
        with backup.open("xb"):
            pass
        from contextlib import closing

        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source, closing(
            sqlite3.connect(backup)
        ) as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ProcessLibraryError("Backup integrity check failed")
        if old_version == 3:
            before = {t: connection.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _tables(connection)}
            upgrade_auth(connection)
            if any(connection.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] != n for t, n in before.items()):
                raise ProcessLibraryError("Authentication migration changed historical row counts")
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise ProcessLibraryError("Authentication migration foreign key failure")
            return {"status": "upgraded", "from_version": 3, "schema_version": SCHEMA_VERSION, "backup": str(backup)}
        if old_version == 2:
            for statement in PIPELINE_DDL:
                connection.execute(statement)
            upgrade_auth(connection)
            return {"status": "upgraded", "from_version": 2, "schema_version": SCHEMA_VERSION,
                    "backup": str(backup)}
        if old_version == 1:
            description_count = connection.execute("SELECT COUNT(*) FROM descriptions").fetchone()[0]
            connection.execute("ALTER TABLE descriptions RENAME TO descriptions_v1")
            connection.execute(_DDL[5])
            connection.execute("INSERT INTO descriptions SELECT * FROM descriptions_v1")
            if connection.execute("SELECT COUNT(*) FROM descriptions").fetchone()[0] != description_count:
                raise ProcessLibraryError("Description migration count mismatch")
            connection.execute("DROP TABLE descriptions_v1")
            connection.execute(_DDL[6])
            for statement in IMPORT_DDL:
                connection.execute(statement)
            for statement in PIPELINE_DDL:
                connection.execute(statement)
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise ProcessLibraryError("Migration foreign key verification failed")
            upgrade_auth(connection)
            return {"status": "upgraded", "from_version": 1, "schema_version": SCHEMA_VERSION,
                    "backup": str(backup)}
        rows = connection.execute("SELECT * FROM process_models ORDER BY process_id").fetchall()
        _initialize(connection)
        for row in rows:
            request = ProcessModelUploadRequest(
                format=row["format"], content=row["content"], title=row["title"],
                description=row["description"], notation=row["notation"],
                source_process_id=row["source_process_id"], source_version_id=row["source_version_id"],
                edit_summary=row["edit_summary"],
            )
            if row["create_new_version"] != 1:
                raise ProcessLibraryError("Unsupported legacy create_new_version value")
            process_id = row["process_id"]
            if not isinstance(process_id, str) or not process_id.startswith("process_"):
                raise ProcessLibraryError("Unrecognized legacy process identity")
            if row["normalized_graph"] is not None:
                json.loads(row["normalized_graph"])
            version_id = _id("version")
            connection.execute("INSERT INTO processes VALUES (?, 'default', NULL, ?)",
                               (process_id, row["created_at"]))
            _insert_version(connection, request, process_id, version_id, row["created_at"], None,
                            normalized_json=row["normalized_graph"])
            saved = _verified(connection.execute(
                _VERSION_QUERY + " WHERE v.version_id=?", (version_id,)
            ).fetchone())
            for column in ("process_id", "format", "content", "title", "description", "notation",
                           "source_process_id", "source_version_id", "edit_summary", "normalized_graph", "created_at"):
                if saved[column] != row[column]:
                    raise ProcessLibraryError(f"Migration verification failed: {column}")
        for table in ("processes", "process_versions", "artifacts", "descriptions"):
            if connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] != len(rows):
                raise ProcessLibraryError("Migration count verification failed")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise ProcessLibraryError("Migration foreign key verification failed")
        connection.execute("DROP TABLE process_models")
        return {"status": "migrated", "rows": len(rows), "backup": str(backup),
                "schema_version": SCHEMA_VERSION}
