"""PERF-AUDIT ④(重复鉴权去重)+ ⑤a(idle touch 节流)。

④:current_user session 路复用 request.state.current_user(中间件已鉴权)→ 免重查 + 重 touch;api-token 路
仍重解析 + 逐路由 scope 校验(不复用)。⑤a:idle touch 写按 SESSION_TOUCH_THROTTLE_SECONDS 节流、idle 语义不破。
"""
from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import src.api.auth_dependencies as deps
import src.services.ops.auth_service as auth

pytestmark = pytest.mark.unit


# ───────────── ④ current_user 复用 request.state ─────────────
def _req(cached=None):
    state = SimpleNamespace()
    if cached is not None:
        state.current_user = cached
    return SimpleNamespace(state=state, method="GET", url=SimpleNamespace(path="/x"))


def test_session_path_reuses_state_no_requery(monkeypatch):
    sentinel = object()
    calls = {"session": 0}
    monkeypatch.setattr(deps, "get_user_by_session_token", lambda c: calls.update(session=calls["session"] + 1) or None)
    out = deps.current_user(_req(cached=sentinel), authorization=None, session_cookie="ck")
    assert out is sentinel  # 复用中间件设的 state.current_user
    assert calls["session"] == 0  # 不重查 session


def test_session_path_no_cache_falls_through(monkeypatch):
    user = object()
    calls = {"session": 0}
    monkeypatch.setattr(deps, "get_user_by_session_token", lambda c: (calls.update(session=calls["session"] + 1), user)[1])
    req = _req(cached=None)  # state 无 current_user
    out = deps.current_user(req, authorization=None, session_cookie="ck")
    assert out is user and calls["session"] == 1  # 原路、查一次
    assert req.state.current_user is user  # 回填 state


def test_bearer_path_reresolves_not_reuse_state(monkeypatch):
    cached = object()
    api_user = SimpleNamespace(api_token_scopes=[])
    monkeypatch.setattr(deps, "get_user_by_api_token", lambda t: api_user)
    monkeypatch.setattr(deps, "api_token_allows_request", lambda scopes, *, method, path: True)
    monkeypatch.setattr(deps, "get_user_by_session_token", lambda c: pytest.fail("Bearer 路不应查 session"))
    out = deps.current_user(_req(cached=cached), authorization="Bearer tok", session_cookie="ck")
    assert out is api_user  # Bearer 路重解析 api-token(含 scope 校验)、不复用 cached


# ───────────── ⑤a _should_touch_session 节流判定 ─────────────
def test_should_touch_when_last_seen_none():
    assert auth._should_touch_session(None, datetime.now(UTC)) is True


def test_should_touch_when_stale():
    now = datetime.now(UTC)
    assert auth._should_touch_session(now - timedelta(seconds=auth.SESSION_TOUCH_THROTTLE_SECONDS + 1), now) is True


def test_should_not_touch_when_recent():
    now = datetime.now(UTC)
    assert auth._should_touch_session(now - timedelta(seconds=auth.SESSION_TOUCH_THROTTLE_SECONDS - 1), now) is False


# ───────────── ⑤a get_user_by_session_token touch 节流(写/不写) ─────────────
class _Res:
    def __init__(self, row):
        self._row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self._row


class _Sess:
    def __init__(self, row):
        self._row = row
        self.executed: list[str] = []

    def execute(self, stmt, *a, **k):
        self.executed.append(str(stmt))
        return _Res(self._row)


def _scope(sess):
    @contextlib.contextmanager
    def _cm():
        yield sess

    return _cm


def _live_row(last_seen):
    now = auth.utcnow()
    return {
        "id": 1, "username": "u", "display_name": "U", "email": None, "role": "user", "status": "ACTIVE",
        "session_id": 9, "idle_expires_at": now + timedelta(hours=10), "absolute_expires_at": now + timedelta(days=10),
        "revoked_at": None, "last_seen_at": last_seen,
    }


def test_touch_skipped_when_recent(monkeypatch):
    sess = _Sess(_live_row(auth.utcnow() - timedelta(seconds=5)))  # 5s 前 < 60s
    monkeypatch.setattr(auth, "session_scope", _scope(sess))
    monkeypatch.setattr(auth, "_row_to_user", lambda r: "USER")
    assert auth.get_user_by_session_token("tok") == "USER"
    assert not any("UPDATE auth_sessions" in s for s in sess.executed)  # 节流:不写


def test_touch_written_when_stale(monkeypatch):
    sess = _Sess(_live_row(auth.utcnow() - timedelta(seconds=auth.SESSION_TOUCH_THROTTLE_SECONDS + 5)))
    monkeypatch.setattr(auth, "session_scope", _scope(sess))
    monkeypatch.setattr(auth, "_row_to_user", lambda r: "USER")
    assert auth.get_user_by_session_token("tok") == "USER"
    assert any("UPDATE auth_sessions" in s for s in sess.executed)  # 超节流:写、idle_expires_at 推进
