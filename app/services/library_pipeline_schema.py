"""Additive P3 schema; model work never runs in a schema transaction."""

PIPELINE_DDL = (
    """CREATE TABLE library_tasks (
      version_id TEXT PRIMARY KEY REFERENCES process_versions(version_id),
      status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
      lease_token TEXT, lease_until REAL, error_code TEXT, updated_at REAL NOT NULL)""",
    """CREATE TABLE library_vectors (
      version_id TEXT PRIMARY KEY REFERENCES process_versions(version_id),
      description_id TEXT NOT NULL REFERENCES descriptions(description_id),
      space TEXT NOT NULL, vector_json TEXT NOT NULL)""",
    """CREATE TABLE library_snapshots (
      snapshot_id TEXT PRIMARY KEY, library_id TEXT NOT NULL REFERENCES libraries(library_id),
      space TEXT NOT NULL, payload TEXT NOT NULL, checksum TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE library_active (
      library_id TEXT PRIMARY KEY REFERENCES libraries(library_id),
      snapshot_id TEXT NOT NULL REFERENCES library_snapshots(snapshot_id))""",
)
PIPELINE_COLUMNS = {
    "library_tasks": {"version_id", "status", "attempts", "lease_token", "lease_until", "error_code", "updated_at"},
    "library_vectors": {"version_id", "description_id", "space", "vector_json"},
    "library_snapshots": {"snapshot_id", "library_id", "space", "payload", "checksum", "created_at"},
    "library_active": {"library_id", "snapshot_id"},
}
