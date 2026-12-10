"""Schema-4 account/session storage; never initializes or migrates on HTTP access."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from functools import lru_cache
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from app.services.auth_context import Principal
from app.services.library_store import ProcessLibraryError, _connect, _id, _now, _require_current

HASHER = PasswordHasher(memory_cost=65536, time_cost=3, parallelism=1)
HASH_SLOTS = threading.BoundedSemaphore(2)


class AccountError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def require_auth_schema(connection):
    _require_current(connection)
    if connection.execute("PRAGMA user_version").fetchone()[0] != 4:
        raise ProcessLibraryError("Run the explicit schema-4 migration before enabling accounts")


def token_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _attempt(database, username, remote_ip, *, login):
    if not Path(database).is_file():
        raise ProcessLibraryError("Initialize schema 4 explicitly before enabling accounts")
    with _connect(database, write=True) as c:
        require_auth_schema(c)
        now = time.time()
        c.execute("DELETE FROM auth_attempts WHERE attempted_at<?", (now-900,))
        if c.execute("SELECT COUNT(*) FROM auth_attempts WHERE remote_ip=?", (remote_ip,)).fetchone()[0] >= 30:
            raise AccountError("Too many attempts. Please try again later.", 429)
        if login and c.execute("SELECT COUNT(*) FROM auth_attempts WHERE username_key=? AND failed=1", (username,)).fetchone()[0] >= 5:
            raise AccountError("Too many attempts. Please try again later.", 429)
        attempt = _id("attempt")
        c.execute("INSERT INTO auth_attempts VALUES (?,?,?,?,?)", (attempt, username, remote_ip, now, int(login)))
        return attempt


def register(database, username, password, remote_ip):
    _attempt(database, username.casefold(), remote_ip, login=False)
    with HASH_SLOTS:
        hashed = HASHER.hash(password)
    try:
        with _connect(database, write=True) as c:
            require_auth_schema(c)
            user_id, library_id = _id("user"), _id("library")
            c.execute("INSERT INTO users VALUES (?,?,?,?,?)", (user_id, username, username.casefold(), hashed, _now()))
            c.execute("INSERT INTO libraries VALUES (?,?,?)", (library_id, "My processes", _now()))
            c.execute("INSERT INTO library_owners VALUES (?,?)", (library_id, user_id))
        return {"user_id": user_id, "username": username}
    except ProcessLibraryError as exc:
        if isinstance(exc.__cause__, sqlite3.IntegrityError):
            raise AccountError("This username is already taken.", 409) from exc
        raise


@lru_cache(maxsize=1)
def _dummy_hash():
    with HASH_SLOTS:
        return HASHER.hash(secrets.token_urlsafe(24))


def login(database, username, password, remote_ip, duration):
    attempt = _attempt(database, username.casefold(), remote_ip, login=True)
    with _connect(database) as c:
        require_auth_schema(c)
        user = c.execute("SELECT * FROM users WHERE username_key=?", (username.casefold(),)).fetchone()
    hashed = user["password_hash"] if user else _dummy_hash()
    try:
        with HASH_SLOTS:
            HASHER.verify(hashed, password)
    except VerificationError:
        raise AccountError("Incorrect username or password.", 401) from None
    if not user:
        raise AccountError("Incorrect username or password.", 401)
    with _connect(database, write=True) as c:
        require_auth_schema(c)
        c.execute("UPDATE auth_attempts SET failed=0 WHERE attempt_id=?", (attempt,))
        token, csrf, now = secrets.token_urlsafe(32), secrets.token_urlsafe(32), time.time()
        c.execute("DELETE FROM auth_sessions WHERE expires_at<=?", (now,))
        c.execute("INSERT INTO auth_sessions VALUES (?,?,?,?,?)", (token_hash(token), user["user_id"], csrf, now, now+duration))
    if HASHER.check_needs_rehash(hashed):
        with HASH_SLOTS:
            updated = HASHER.hash(password)
        with _connect(database, write=True) as c:
            c.execute("UPDATE users SET password_hash=? WHERE user_id=?", (updated, user["user_id"]))
    return token, authenticate(database, token)


def authenticate(database, token):
    if not token or len(token) > 128:
        raise AccountError("Please sign in.", 401)
    with _connect(database) as c:
        require_auth_schema(c)
        row = c.execute("SELECT u.user_id,u.username,o.library_id,s.token_hash,s.csrf_token FROM auth_sessions s "
                        "JOIN users u ON u.user_id=s.user_id JOIN library_owners o ON o.user_id=u.user_id "
                        "WHERE s.token_hash=? AND s.expires_at>?", (token_hash(token), time.time())).fetchone()
        if row is None:
            raise AccountError("Your session has expired. Please sign in again.", 401)
        return Principal(*row)


def logout(database, user):
    with _connect(database, write=True) as c:
        require_auth_schema(c)
        c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (user.session_hash,))
