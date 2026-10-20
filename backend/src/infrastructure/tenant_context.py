from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Iterator


_current_user_id: ContextVar[int | None] = ContextVar("current_tenant_user_id", default=None)
_current_db_role: ContextVar[str | None] = ContextVar("current_tenant_db_role", default=None)

DB_ROLE_RUNTIME = "runtime"
DB_ROLE_BYPASS = "bypass"
DB_ROLE_OWNER = "owner"
_DB_ROLES = {DB_ROLE_RUNTIME, DB_ROLE_BYPASS, DB_ROLE_OWNER}


def current_user_id() -> int | None:
    return _current_user_id.get()


def set_current_user_id(user_id: int) -> Token[int | None]:
    return _current_user_id.set(int(user_id))


def reset_current_user_id(token: Token[int | None]) -> None:
    _current_user_id.reset(token)


def current_db_role() -> str | None:
    return _current_db_role.get()


def set_current_db_role(role: str) -> Token[str | None]:
    if role not in _DB_ROLES:
        raise ValueError(f"unsupported tenant DB role: {role}")
    return _current_db_role.set(role)


def reset_current_db_role(token: Token[str | None]) -> None:
    _current_db_role.reset(token)


@contextmanager
def db_role_context(role: str) -> Iterator[None]:
    token = set_current_db_role(role)
    try:
        yield
    finally:
        reset_current_db_role(token)
