"""P2 additive task schema, shared by explicit migrations and initialization."""

IMPORT_DDL = (
    """CREATE TABLE import_jobs (
      job_id TEXT PRIMARY KEY, library_id TEXT NOT NULL REFERENCES libraries(library_id),
      source_namespace TEXT NOT NULL, archive_name TEXT NOT NULL,
      archive_sha256 TEXT, upload_bytes INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL, actor TEXT NOT NULL, created_at REAL NOT NULL,
      updated_at REAL NOT NULL, receive_deadline REAL NOT NULL, error_code TEXT,
      error_message TEXT, total_files INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE import_payloads (
      checksum TEXT PRIMARY KEY, byte_size INTEGER NOT NULL, content BLOB NOT NULL)""",
    """CREATE TABLE import_items (
      item_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES import_jobs(job_id),
      ordinal INTEGER NOT NULL, relative_path TEXT NOT NULL, file_format TEXT NOT NULL,
      checksum TEXT REFERENCES import_payloads(checksum), byte_size INTEGER NOT NULL,
      status TEXT NOT NULL, process_id TEXT REFERENCES processes(process_id),
      version_id TEXT REFERENCES process_versions(version_id),
      error_code TEXT, error_message TEXT, warnings_json TEXT NOT NULL DEFAULT '[]',
      attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
      retryable INTEGER NOT NULL DEFAULT 0, available_at REAL NOT NULL DEFAULT 0,
      lease_token TEXT, lease_until REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
      UNIQUE(job_id, relative_path))""",
    "CREATE INDEX import_item_queue ON import_items(status, available_at, lease_until)",
    """CREATE TABLE import_sources (
      library_id TEXT NOT NULL REFERENCES libraries(library_id), source_namespace TEXT NOT NULL,
      relative_path TEXT NOT NULL, process_id TEXT NOT NULL REFERENCES processes(process_id),
      version_id TEXT NOT NULL REFERENCES process_versions(version_id),
      PRIMARY KEY(library_id, source_namespace, relative_path))""",
)

IMPORT_COLUMNS = {
    "import_jobs": {"job_id", "library_id", "source_namespace", "archive_name", "archive_sha256",
                    "upload_bytes", "status", "actor", "created_at", "updated_at", "receive_deadline",
                    "error_code", "error_message", "total_files"},
    "import_payloads": {"checksum", "byte_size", "content"},
    "import_items": {"item_id", "job_id", "ordinal", "relative_path", "file_format", "checksum",
                     "byte_size", "status", "process_id", "version_id", "error_code", "error_message",
                     "warnings_json", "attempts", "max_attempts", "retryable", "available_at",
                     "lease_token", "lease_until", "created_at", "updated_at"},
    "import_sources": {"library_id", "source_namespace", "relative_path", "process_id", "version_id"},
}
