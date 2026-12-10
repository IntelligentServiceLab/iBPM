"""Cookie authentication and HTTP authorization boundary."""
from __future__ import annotations

import json
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.core.config import get_settings
from app.services import accounts
from app.services.auth_context import principal
from app.services.library_store import ProcessLibraryError

COOKIE = "flowseek_session"
router = APIRouter(prefix="/v1/auth", tags=["accounts"])


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str | None = Field(default=None, max_length=128)


class RegistrationCredentials(Credentials):
    password: str = Field(min_length=8, max_length=12)


def check_origin(request, settings):
    allowed = {x.strip().rstrip("/") for x in settings.auth_allowed_origins.split(",") if x.strip()}
    if settings.app_env == "production" and (not settings.auth_cookie_secure or any(not x.startswith("https://") for x in allowed)):
        raise HTTPException(503, "HTTPS Cookie/Origin configuration is required")
    if request.headers.get("origin", "").rstrip("/") not in allowed or request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "This request origin is not allowed.")


def check_csrf(request, settings, user):
    check_origin(request, settings)
    value = request.headers.get("x-csrf-token", "")
    if not value or not secrets.compare_digest(value, user.csrf_token):
        raise HTTPException(403, "Request verification failed. Refresh the page and try again.")


def session_payload(user):
    settings = get_settings()
    return {
        "mode": "session",
        "user": {
            "user_id": user.user_id,
            "username": user.username,
            "imports_enabled": settings.process_library_import_enabled and settings.process_library_upload_enabled,
        },
        "csrf_token": user.csrf_token,
    }


async def auth_boundary(request, call_next, settings):
    if not request.url.path.startswith("/v1/"):
        return await call_next(request)
    if settings.auth_mode == "legacy_local":
        if settings.app_env == "production" or settings.app_host not in {"127.0.0.1", "localhost", "::1"} or request.client.host not in {"127.0.0.1", "::1", "testclient"}:
            return JSONResponse({"detail": "Legacy mode is restricted to loopback development"}, status_code=403)
        from pathlib import Path
        if Path(settings.process_library_db_path).is_file():
            from app.services.library_store import _connect
            with _connect(settings.process_library_db_path) as c:
                if c.execute('PRAGMA user_version').fetchone()[0] == 4 and c.execute('SELECT COUNT(*) FROM users').fetchone()[0]:
                    return JSONResponse({"detail": "Account data requires session mode; legacy access is disabled"}, status_code=503)
        return await call_next(request)
    marker = None
    try:
        if not request.url.path.startswith("/v1/auth/"):
            user = await run_in_threadpool(accounts.authenticate, settings.process_library_db_path, request.cookies.get(COOKIE))
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                check_csrf(request, settings, user)
            marker = principal.set(user)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response
    except accounts.AccountError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status, headers={"Cache-Control": "no-store"})
    except HTTPException as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    except ProcessLibraryError:
        return JSONResponse({"detail": "The account database is not ready. Initialize or upgrade it explicitly."}, status_code=503)
    finally:
        if marker is not None:
            principal.reset(marker)


async def _credentials(request, schema: type[Credentials] = Credentials):
    settings = get_settings()
    if settings.auth_mode != 'session':
        raise HTTPException(503, "Enable session authentication to continue.")
    check_origin(request, settings)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "A JSON request is required.")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 8192:
            raise HTTPException(413, "The request is too large.")
    try:
        return schema.model_validate(json.loads(raw))
    except (ValueError, ValidationError):
        if schema is RegistrationCredentials:
            raise HTTPException(400, "Use a 3–32 character username (letters, numbers or underscores) and an 8–12 character password.") from None
        raise HTTPException(400, "Incorrect username or password.") from None


async def _account_call(function, *args):
    try:
        return await run_in_threadpool(function, *args)
    except accounts.AccountError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except ProcessLibraryError as exc:
        raise HTTPException(503, "The account database is not ready. Initialize or upgrade it explicitly.") from exc


@router.post("/register", status_code=201)
async def register(request: Request):
    body = await _credentials(request, RegistrationCredentials)
    if body.password != body.confirm_password:
        raise HTTPException(400, "Passwords do not match.")
    return await _account_call(accounts.register, get_settings().process_library_db_path, body.username, body.password, request.client.host)


@router.post("/login")
async def login(request: Request, response: Response):
    body, settings = await _credentials(request), get_settings()
    token, user = await _account_call(accounts.login, settings.process_library_db_path, body.username, body.password, request.client.host, settings.auth_session_seconds)
    response.set_cookie(COOKIE, token, max_age=settings.auth_session_seconds, httponly=True,
                        secure=settings.auth_cookie_secure, samesite="lax", path="/")
    response.headers["Cache-Control"] = "no-store"
    return session_payload(user)


@router.get("/session")
async def session(request: Request):
    if get_settings().auth_mode == "legacy_local":
        return {"mode": "legacy_local", "user": None, "csrf_token": ""}
    user = await _account_call(accounts.authenticate, get_settings().process_library_db_path, request.cookies.get(COOKIE))
    return session_payload(user)


@router.post("/logout")
async def logout(request: Request, response: Response):
    settings = get_settings()
    user = await _account_call(accounts.authenticate, settings.process_library_db_path, request.cookies.get(COOKIE))
    check_csrf(request, settings, user)
    await _account_call(accounts.logout, settings.process_library_db_path, user)
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=settings.auth_cookie_secure, samesite="lax")
    return {"status": "logged_out"}
