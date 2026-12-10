"""Schema 4 additive ownership: absent library owner means quarantined history."""
AUTH_DDL = (
    """CREATE TABLE users (user_id TEXT PRIMARY KEY, username TEXT NOT NULL,
    username_key TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE library_owners (library_id TEXT PRIMARY KEY REFERENCES libraries(library_id),
    user_id TEXT NOT NULL UNIQUE REFERENCES users(user_id))""",
    """CREATE TABLE auth_sessions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(user_id),
    csrf_token TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL)""",
    """CREATE TABLE auth_attempts (attempt_id TEXT PRIMARY KEY, username_key TEXT NOT NULL,
    remote_ip TEXT NOT NULL, attempted_at REAL NOT NULL, failed INTEGER NOT NULL)""",
    "CREATE INDEX auth_attempt_window ON auth_attempts(attempted_at)",
)
AUTH_COLUMNS = {
    "users": {"user_id", "username", "username_key", "password_hash", "created_at"},
    "library_owners": {"library_id", "user_id"},
    "auth_sessions": {"token_hash", "user_id", "csrf_token", "created_at", "expires_at"},
    "auth_attempts": {"attempt_id", "username_key", "remote_ip", "attempted_at", "failed"},
}


def upgrade(connection):
    for ddl in AUTH_DDL:
        connection.execute(ddl)
    connection.execute("PRAGMA user_version=4")
