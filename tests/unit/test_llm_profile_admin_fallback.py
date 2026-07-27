"""LLM-PROFILE-ADMIN-FALLBACK(裁定 79d4ca1·2026-07-14):get_llm_runtime_profile 四态——
仅 admin 无个人 profile 时兜底 System .env(house 5.5);非 admin 恒 None(隔离不变);
个人 profile 可用恒优先;兜底 profile 恒 provider=ENV/id=None(audit 可见)。"""

from __future__ import annotations

import pytest

import src.services.ops.config_service as svc

pytestmark = pytest.mark.unit


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    *,
    profile_row: dict | None,
    role: str | None,
    env_ok: bool = True,
    decrypt_ok: bool = True,
) -> None:
    def fake_fetch_one(sql, params=None):
        if "FROM app_users" in sql:
            return {"role": role} if role is not None else None
        if "FROM llm_profiles" in sql:
            return profile_row
        raise AssertionError(sql)

    monkeypatch.setattr(svc, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(svc, "decrypt_secret", lambda value: "pk" if decrypt_ok else None)
    monkeypatch.setattr(svc.settings, "llm_base_url", "https://llm.example/" if env_ok else "")
    monkeypatch.setattr(svc.settings, "llm_api_key", "sk-env" if env_ok else "")
    monkeypatch.setattr(svc.settings, "llm_model", "gpt-5.5" if env_ok else "")


_PERSONAL_ROW = {"id": 9, "user_id": 1, "name": "mine", "provider": "packy", "encrypted_api_key": "enc"}


def test_admin_without_profile_falls_back_to_system_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, profile_row=None, role="ADMIN")
    out = svc.get_llm_runtime_profile(1)
    assert out is not None
    assert out["provider"] == "ENV" and out["provider_kind"] == "SYSTEM"
    assert out["name"] == "System .env" and out["id"] is None  # audit 行 provider=ENV+profile_id=null=兜底可见
    assert out["model"] == "gpt-5.5"


def test_admin_with_personal_profile_prefers_personal(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, profile_row=dict(_PERSONAL_ROW), role="ADMIN")
    out = svc.get_llm_runtime_profile(1)
    assert out["id"] == 9 and out["api_key"] == "pk"  # 个人可用恒优先·不走兜底


def test_non_admin_without_profile_stays_none(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, profile_row=None, role="USER")
    assert svc.get_llm_runtime_profile(2) is None  # 隔离不变·不蹭系统 key


def test_user_id_none_uses_system_env_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, profile_row=None, role=None)
    out = svc.get_llm_runtime_profile(None)
    assert out is not None and out["provider"] == "ENV"


def test_admin_decrypt_failure_also_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, profile_row=dict(_PERSONAL_ROW), role="ADMIN", decrypt_ok=False)
    out = svc.get_llm_runtime_profile(1)
    assert out is not None and out["provider"] == "ENV"  # api_key 解不出=不可用 → admin 兜底


def test_admin_fallback_none_when_env_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, profile_row=None, role="ADMIN", env_ok=False)
    assert svc.get_llm_runtime_profile(1) is None  # .env 三件不齐 → 兜底也 None(真核①前置核此坑)