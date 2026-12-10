"""Request ownership context, copied into synchronous FastAPI handlers."""
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class Principal:
    user_id: str
    username: str
    library_id: str
    session_hash: str = ""
    csrf_token: str = ""


principal: ContextVar[Principal | None] = ContextVar("flowseek_principal", default=None)


def library_id() -> str | None:
    user = principal.get()
    return user.library_id if user else None
