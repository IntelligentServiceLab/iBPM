"""Durable description/embedding stages and atomic, version-pinned library snapshots.

Only the explicit worker invokes models. Readers never initialize schema or build vectors.
Snapshots live in SQLite alongside their active pointer, making publication one transaction.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from pathlib import Path

from app.services.auth_context import library_id as scoped_library
from app.services.library_store import (
    LibraryNotFoundError,
    ProcessLibraryError,
    _connect,
    _id,
    _now,
    _require_current,
    content_hash,
)

DIMENSIONS = 3072


def embedding_space(settings) -> str:
    from model2text.config import EMBEDDING_MODEL_NAME
    return content_hash(json.dumps([EMBEDDING_MODEL_NAME,
        (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/"), DIMENSIONS]))


def require_pipeline(connection):
    _require_current(connection)
    if connection.execute("PRAGMA user_version").fetchone()[0] not in {3, 4}:
        raise ProcessLibraryError("P3 requires explicit backed-up library migration")


def _validate(payload, space):
    if payload.get("space") != space or payload.get("dimensions") != DIMENSIONS:
        raise ProcessLibraryError("Incompatible library embedding space")
    rows = payload.get("rows", [])
    if not rows or len({r["process_id"] for r in rows}) != len(rows):
        raise ProcessLibraryError("Invalid snapshot identities")
    for row in rows:
        vector = row["vector"]
        if (len(vector) != DIMENSIONS or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in vector)
                or not row["text"].strip() or content_hash(row["text"]) != row["description_sha256"]):
            raise ProcessLibraryError("Invalid snapshot vectors or descriptions")
    return payload


def active_snapshot(database, space=None, library_id="default"):
    library_id = scoped_library() or library_id
    try:
        with _connect(database) as connection:
            if connection.execute("PRAGMA user_version").fetchone()[0] < 3:
                return None
            require_pipeline(connection)
            row = connection.execute("SELECT s.* FROM library_active a JOIN library_snapshots s "
                "ON s.snapshot_id=a.snapshot_id WHERE a.library_id=?", (library_id,)).fetchone()
            if row is None:
                return None
            if row['library_id'] != library_id:
                raise ProcessLibraryError('Snapshot pointer ownership failure')
            result = _read_payload(connection, row, space or row["space"])
            result["snapshot_id"] = row["snapshot_id"]
            return result
    except LibraryNotFoundError:
        return None


def _read_payload(connection, snapshot, space):
    if content_hash(snapshot["payload"]) != snapshot["checksum"]:
        raise ProcessLibraryError("Library snapshot integrity failure")
    payload = json.loads(snapshot["payload"])
    if payload.get("space") != space:
        raise ProcessLibraryError("Incompatible library embedding space")
    for row in payload["rows"]:
        owned = connection.execute('SELECT 1 FROM process_versions v JOIN processes p ON p.process_id=v.process_id '
            'WHERE v.version_id=? AND v.process_id=? AND p.library_id=?',
            (row['version_id'], row['process_id'], snapshot['library_id'])).fetchone()
        if not owned:
            raise ProcessLibraryError('Snapshot member ownership failure')
        saved = connection.execute("SELECT vector_json FROM library_vectors WHERE version_id=? AND space=?",
            (row["version_id"], space)).fetchone()
        if saved is None or content_hash(saved[0]) != row["vector_sha256"]:
            raise ProcessLibraryError("Library snapshot vector integrity failure")
        row["vector"] = json.loads(saved[0])
    return _validate(payload, space)


def indexed_versions(database):
    snapshot = active_snapshot(database)
    return {r["version_id"] for r in snapshot["rows"]} if snapshot else set()


def activate_snapshot(database, snapshot_id, space):
    """Explicit rollback to a previously validated snapshot in the same space."""
    with _connect(database, write=True) as connection:
        require_pipeline(connection)
        row = connection.execute("SELECT * FROM library_snapshots WHERE snapshot_id=?", (snapshot_id,)).fetchone()
        if row is not None and scoped_library() and row["library_id"] != scoped_library():
            raise LibraryNotFoundError("Snapshot not found")
        if row is None or content_hash(row["payload"]) != row["checksum"]:
            raise ProcessLibraryError("Snapshot missing or corrupt")
        _read_payload(connection, row, space)
        connection.execute("INSERT INTO library_active VALUES (?,?) ON CONFLICT(library_id) "
            "DO UPDATE SET snapshot_id=excluded.snapshot_id", (row["library_id"], snapshot_id))


def _publish(connection, library_id, space):
    active = connection.execute("SELECT s.space FROM library_active a JOIN library_snapshots s ON s.snapshot_id=a.snapshot_id WHERE a.library_id=?", (library_id,)).fetchone()
    if active and active[0] != space:
        raise ProcessLibraryError("Embedding space change requires a separate library migration")
    # Keep the last indexed version until a newer one finishes; one row per process.
    selected = connection.execute("SELECT p.process_id,v.version_id,d.content,d.checksum_sha256,e.vector_json,a.content AS source_content,a.checksum_sha256 AS source_sha256 "
        "FROM library_vectors e JOIN process_versions v ON v.version_id=e.version_id "
        "JOIN processes p ON p.process_id=v.process_id JOIN descriptions d ON d.description_id=e.description_id "
        "JOIN artifacts a ON a.version_id=v.version_id AND a.role='source' "
        "WHERE p.library_id=? AND e.space=? ORDER BY v.created_at DESC,v.version_id DESC", (library_id, space))
    rows, seen = [], set()
    for row in selected:
        if row["process_id"] in seen:
            continue
        seen.add(row["process_id"])
        if content_hash(row["source_content"]) != row["source_sha256"]:
            raise ProcessLibraryError("Snapshot source integrity failure")
        rows.append({"process_id": row["process_id"], "version_id": row["version_id"],
            "text": row["content"], "description_sha256": row["checksum_sha256"],
            "source_sha256": row["source_sha256"], "vector_sha256": content_hash(row["vector_json"]),
            "vector": json.loads(row["vector_json"])})
    payload = _validate({"space": space, "dimensions": DIMENSIONS, "rows": rows}, space)
    # The immutable manifest references immutable per-version vectors instead of
    # duplicating all vector bytes on every incremental publication.
    for row in rows:
        del row["vector"]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    identity = content_hash(raw)
    connection.execute("INSERT OR IGNORE INTO library_snapshots VALUES (?,?,?,?,?,?)",
        (identity, library_id, space, raw, identity, _now()))
    connection.execute("INSERT INTO library_active VALUES (?,?) ON CONFLICT(library_id) "
        "DO UPDATE SET snapshot_id=excluded.snapshot_id", (library_id, identity))


def claim_stage(settings):
    with _connect(settings.process_library_db_path, write=True) as connection:
        require_pipeline(connection)
        now = time.time()
        # Discover durable P2 outputs after conversion, including previous jobs/restarts.
        connection.execute("INSERT OR IGNORE INTO library_tasks(version_id,status,updated_at) "
            "SELECT DISTINCT a.version_id,'pending_description',? FROM artifacts a JOIN process_versions v ON v.version_id=a.version_id "
            "JOIN processes p ON p.process_id=v.process_id WHERE ((a.role='derived' AND a.format='dot') OR (a.role='source' AND a.format IN ('dot','bpmn_xml') AND NOT EXISTS (SELECT 1 FROM import_items i WHERE i.version_id=a.version_id))) "
            + ("AND EXISTS (SELECT 1 FROM library_owners o WHERE o.library_id=p.library_id)" if settings.auth_mode == 'session' else ""), (now,))
        connection.execute("UPDATE library_tasks SET status='failed',error_code='lease_exhausted',lease_token=NULL,lease_until=NULL "
            "WHERE status IN ('describing','indexing') AND lease_until<=? AND attempts>=?",
            (now, settings.process_library_import_max_attempts))
        row = connection.execute("SELECT t.* FROM library_tasks t JOIN process_versions v ON v.version_id=t.version_id "
            "JOIN processes p ON p.process_id=v.process_id WHERE (t.status IN ('pending_description','pending_index') "
            "OR (t.status IN ('describing','indexing') AND t.lease_until<=?)) "
            + ("AND EXISTS (SELECT 1 FROM library_owners o WHERE o.library_id=p.library_id) " if settings.auth_mode == 'session' else "")
            + "ORDER BY t.updated_at,t.version_id LIMIT 1", (now,)).fetchone()
        if row is None:
            return None
        task = dict(row)
        task["status"] = "describing" if task["status"] in {"pending_description", "describing"} else "indexing"
        task["lease_token"] = _id("lease")
        connection.execute("UPDATE library_tasks SET status=?,attempts=attempts+1,lease_token=?,lease_until=?,updated_at=? WHERE version_id=?",
            (task["status"], task["lease_token"], now + settings.process_library_import_lease_seconds, now, task["version_id"]))
        return task


def retry_stage(settings, version_id):
    with _connect(settings.process_library_db_path, write=True) as connection:
        require_pipeline(connection)
        row = connection.execute("SELECT * FROM library_tasks WHERE version_id=?", (version_id,)).fetchone()
        if row is None or row["status"] != "failed" or row["attempts"] >= settings.process_library_import_max_attempts:
            raise ProcessLibraryError("Task is not eligible for retry")
        described = connection.execute("SELECT 1 FROM descriptions WHERE version_id=? AND source_type='model'", (version_id,)).fetchone()
        connection.execute("UPDATE library_tasks SET status=?,error_code=NULL,updated_at=? WHERE version_id=?",
            ("pending_index" if described else "pending_description", time.time(), version_id))
    return {"status": "retry_pending"}


def process_stage_once(settings, generator, retriever_factory):
    if not settings.process_library_index_enabled:
        return False
    task = claim_stage(settings)
    if task is None:
        return False
    stop = threading.Event()
    def heartbeat():
        while not stop.wait(max(1, settings.process_library_import_lease_seconds / 3)):
            with _connect(settings.process_library_db_path, write=True) as connection:
                now = time.time()
                connection.execute("UPDATE library_tasks SET lease_until=? WHERE version_id=? AND lease_token=? AND lease_until>?",
                    (now + settings.process_library_import_lease_seconds, task["version_id"], task["lease_token"], now))
    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        derived = None
        with _connect(settings.process_library_db_path) as connection:
            if task["status"] == "describing":
                artifact = connection.execute("SELECT * FROM artifacts WHERE version_id=? AND role='derived' AND format='dot'",
                    (task["version_id"],)).fetchone()
                if artifact is None:
                    source = connection.execute("SELECT * FROM artifacts WHERE version_id=? AND role='source'",
                        (task["version_id"],)).fetchone()
                    if not source or content_hash(source["content"]) != source["checksum_sha256"]:
                        raise ProcessLibraryError("Invalid description source")
                    # Single-file publications have no P2 conversion item. Prepare them
                    # in the worker, keeping model/conversion work out of HTTP requests.
                    import subprocess
                    import sys
                    completed = subprocess.run(
                        [sys.executable, "-m", "scripts.prepare_import_item",
                         "bpmn" if source["format"] == "bpmn_xml" else "dot"],
                        input=source["content"].encode("utf-8"), stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, check=True,
                        timeout=settings.process_library_import_conversion_seconds,
                        cwd=Path(__file__).resolve().parents[2])
                    if len(completed.stdout) > 4_000_000:
                        raise ProcessLibraryError("Conversion output exceeds limit")
                    converted = json.loads(completed.stdout)
                    dot = converted.get("dot")
                    if not isinstance(dot, str) or not dot.strip() or len(dot.encode("utf-8")) > 2_000_000:
                        raise ProcessLibraryError("Source cannot be described")
                    derived = (source["artifact_id"], dot)
                    artifact = {"content": dot, "checksum_sha256": content_hash(dot)}
                if content_hash(artifact["content"]) != artifact["checksum_sha256"]:
                    raise ProcessLibraryError("Invalid description input")
            else:
                description = connection.execute("SELECT * FROM descriptions WHERE version_id=? AND source_type='model' ORDER BY created_at DESC LIMIT 1",
                    (task["version_id"],)).fetchone()
                if not description or content_hash(description["content"]) != description["checksum_sha256"]:
                    raise ProcessLibraryError("Invalid embedding input")
        if task["status"] == "describing":
            cached = None
            if generator.identity is not None:
                with _connect(settings.process_library_db_path) as connection:
                    cached = connection.execute("SELECT d.content,d.checksum_sha256 FROM descriptions d JOIN process_versions v ON v.version_id=d.version_id "
                        "JOIN processes p ON p.process_id=v.process_id WHERE d.source_type='model' AND d.input_sha256=? AND d.processing_config=? "
                        "AND p.library_id=(SELECT p2.library_id FROM processes p2 JOIN process_versions v2 ON v2.process_id=p2.process_id WHERE v2.version_id=?) LIMIT 1",
                        (artifact["checksum_sha256"], json.dumps(generator.identity, sort_keys=True), task["version_id"])).fetchone()
            text = cached["content"] if cached and content_hash(cached["content"]) == cached["checksum_sha256"] else generator.generate_narrative(artifact["content"])
            if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > 100_000:
                raise ValueError("Invalid model description")
            identity = json.dumps(generator.identity, sort_keys=True)
            if not isinstance(generator.identity, dict) or not generator.identity:
                raise ValueError("Description model identity is missing")
        else:
            with _connect(settings.process_library_db_path) as connection:
                cached = connection.execute("SELECT e.vector_json FROM library_vectors e JOIN descriptions d ON d.description_id=e.description_id "
                    "JOIN process_versions v ON v.version_id=e.version_id JOIN processes p ON p.process_id=v.process_id "
                    "WHERE d.checksum_sha256=? AND e.space=? AND p.library_id=(SELECT p2.library_id FROM processes p2 "
                    "JOIN process_versions v2 ON v2.process_id=p2.process_id WHERE v2.version_id=?) LIMIT 1", (description["checksum_sha256"], embedding_space(settings), task["version_id"])).fetchone()
            if cached:
                vector = json.loads(cached[0])
            else:
                retriever = retriever_factory()
                retriever.index_documents([{"id": task["version_id"], "text": description["content"]}])
                vectors = retriever.corpus_dense_embeddings
                if tuple(vectors.shape) != (1, DIMENSIONS):
                    raise ValueError("Embedding dimensions changed")
                vector = vectors[0].tolist()
            if len(vector) != DIMENSIONS:
                raise ValueError("Invalid cached dimensions")
            if not all(math.isfinite(x) for x in vector):
                raise ValueError("Invalid embedding")
        with _connect(settings.process_library_db_path, write=True) as connection:
            owned = connection.execute("SELECT 1 FROM library_tasks WHERE version_id=? AND lease_token=? AND lease_until>?",
                (task["version_id"], task["lease_token"], time.time())).fetchone()
            if not owned:
                return True
            if task["status"] == "describing":
                if derived is not None:
                    from app.services.import_worker import processing_fingerprint
                    connection.execute("INSERT INTO artifacts VALUES (?,?,'derived','dot','workflow_graph',?,?,?,?,?,?)",
                        (_id("artifact"), task["version_id"], derived[1], artifact["checksum_sha256"],
                         len(derived[1].encode("utf-8")), derived[0], processing_fingerprint(), _now()))
                connection.execute("INSERT INTO descriptions VALUES (?,?,?,?,?,?,?,?)",
                    (_id("description"), task["version_id"], text, content_hash(text), "model", artifact["checksum_sha256"], identity, _now()))
                next_status = "pending_index"
            else:
                space = embedding_space(settings)
                connection.execute("INSERT INTO library_vectors VALUES (?,?,?,?)",
                    (task["version_id"], description["description_id"], space, json.dumps(vector, allow_nan=False)))
                library_id = connection.execute("SELECT p.library_id FROM process_versions v JOIN processes p ON p.process_id=v.process_id WHERE v.version_id=?",
                    (task["version_id"],)).fetchone()[0]
                _publish(connection, library_id, space)
                next_status = "ready"
            connection.execute("UPDATE library_tasks SET status=?,attempts=0,error_code=NULL,lease_token=NULL,lease_until=NULL,updated_at=? WHERE version_id=?",
                (next_status, time.time(), task["version_id"]))
    except Exception:  # noqa: BLE001 - isolate provider/storage failures without logging business data.
        with _connect(settings.process_library_db_path, write=True) as connection:
            connection.execute("UPDATE library_tasks SET status='failed',error_code=?,lease_token=NULL,lease_until=NULL,updated_at=? "
                "WHERE version_id=? AND lease_token=? AND lease_until>?",
                ("description_failed" if task["status"] == "describing" else "index_failed", time.time(), task["version_id"], task["lease_token"], time.time()))
    finally:
        stop.set()
        thread.join(timeout=6)
    return True


class LocalDescriptionGenerator:
    """Lazy adapter over the existing Model2Text weights/LoRA, not the Plan model."""
    def __init__(self):
        self._generator = None
        self.identity = None

    def generate_narrative(self, dot):
        from model2text.config import LLAMA3_BASE_MODEL_PATH, LLAMA3_LORA_PATH
        from model2text.dot_utils import clean_dot_for_model, remove_reference_labels
        from model2text.narrative_generator import INSTRUCTION, LLaMA3NarrativeGenerator
        if self._generator is None:
            base, adapter = Path(LLAMA3_BASE_MODEL_PATH), Path(LLAMA3_LORA_PATH)
            if not base.is_dir() or not adapter.is_dir():
                raise ValueError("Local Model2Text assets are missing")
            hashes = {}
            for root in (base, adapter):
                for path in sorted(root.rglob("*")):
                    if path.is_file():
                        digest = hashlib.sha256()
                        with path.open("rb") as stream:
                            for block in iter(lambda: stream.read(1024 * 1024), b""):
                                digest.update(block)
                        hashes[str(path.resolve())] = digest.hexdigest()
            self.identity = {"provider": "local_model2text", "base": str(base.resolve()),
                "adapter": str(adapter.resolve()), "files": hashes, "prompt_sha256": content_hash(INSTRUCTION),
                "cleaner_sha256": hashlib.sha256(Path(__file__).parents[2].joinpath("model2text/dot_utils.py").read_bytes()).hexdigest()}
            self._generator = LLaMA3NarrativeGenerator()
        return self._generator.generate_narrative(clean_dot_for_model(remove_reference_labels(dot)))


def remote_retriever(settings):
    from openai import OpenAI

    from model2text.retriever import SemanticRetriever
    if not settings.openai_api_key:
        raise ValueError("Embedding credentials missing")
    client = OpenAI(api_key=settings.openai_api_key,
        base_url=settings.openai_base_url, timeout=45, max_retries=0)
    if settings.flowseek_library_only:
        from app.services.demo_embedding import AuditedEmbeddingClient
        client = AuditedEmbeddingClient(client, Path(settings.llama_plan_audit_dir).parent / 'embedding')
    return SemanticRetriever(client=client)


def with_library_snapshot(retriever, settings):
    """Request-local view; never mutate the cached directory retriever."""
    import copy

    import numpy as np
    snapshot = active_snapshot(settings.process_library_db_path, embedding_space(settings))
    if snapshot is None:
        return retriever, {}
    base_url = getattr(retriever.client, "base_url", None)
    if base_url and str(base_url).rstrip("/") != (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/"):
        raise ProcessLibraryError("Query and document embedding providers differ")
    view = copy.copy(retriever)
    rows = snapshot["rows"]
    if retriever.corpus_dense_embeddings.shape[1] != DIMENSIONS:
        raise ProcessLibraryError("Legacy index dimensions do not match library vectors")
    view.corpus_ids = list(retriever.corpus_ids) + [r["process_id"] for r in rows]
    view.corpus_texts = list(retriever.corpus_texts) + [r["text"] for r in rows]
    view.corpus_dense_embeddings = np.concatenate([retriever.corpus_dense_embeddings,
        np.asarray([r["vector"] for r in rows], dtype=np.float32)])
    view._build_bm25_index(view.corpus_texts)
    return view, {r["process_id"]: {"version_id": r["version_id"], "snapshot_id": snapshot["snapshot_id"]} for r in rows}
