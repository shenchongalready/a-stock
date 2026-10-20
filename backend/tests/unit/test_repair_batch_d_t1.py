"""读码维修复车D:T1 收口第二批(ST-4 AUTH_ENABLED / ST-2 指纹输入归一 / ST-3 action_queue
收口 / MP-2 周级 job / K45-F8 premarket 归 5.5·2026-07-10)。"""
from __future__ import annotations

import inspect
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── ST-4:AUTH_ENABLED 收进 settings ───────────────


def test_st4_auth_enabled_reads_settings(monkeypatch):
    from src.config.settings import settings
    from src.services.ops import auth_service

    monkeypatch.setattr(settings, "auth_enabled", False)
    assert auth_service.auth_enabled() is False
    monkeypatch.setattr(settings, "auth_enabled", True)
    assert auth_service.auth_enabled() is True
    # 剥注释后断言(注释里提及旧读法属正当·FACTORHIST 教训模式)
    src = "\n".join(line.split("#")[0] for line in inspect.getsource(auth_service.auth_enabled).splitlines())
    assert "settings.auth_enabled" in src and "env_flag" not in src  # 直读 env 回潮哨兵


def test_st4_settings_env_mapping_and_coercion(monkeypatch):
    from src.config.settings import Settings, _settings_values_from_env

    monkeypatch.setenv("AUTH_ENABLED", "0")
    assert _settings_values_from_env()["auth_enabled"] == "0"
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    assert _settings_values_from_env()["auth_enabled"] == "true"  # 缺省 true 保真
    assert Settings(auth_enabled="0").auth_enabled is False  # pydantic 布尔化法
    assert Settings().auth_enabled is True
    with pytest.raises(Exception):
        Settings(auth_enabled="banana")  # 非法值启动即炸=fail-loud(优于静默 False 关鉴权)


# ─────────────── ST-2:指纹输入归一(两径同一) ───────────────


def test_st2_workspace_and_import_shapes_same_fingerprint():
    from src.services.account.trade_write import normalized_trade_fingerprint

    workspace_payload = {  # API pydantic 形状:date/time 对象·Decimal·裸码·小写 side
        "trade_date": date(2026, 7, 10), "trade_time": time(9, 31), "ts_code": "600519",
        "side": "buy", "price": Decimal("10.5"), "quantity": Decimal("100"), "external_id": "EXT1",
    }
    import_normalized = {  # import _normalize 产出形状:iso 文本·str(Decimal)·带后缀大写
        "trade_date": "2026-07-10", "trade_time": "09:31:00", "ts_code": "600519.SH",
        "side": "BUY", "price": "10.5", "quantity": "100", "external_id": "EXT1",
    }
    assert normalized_trade_fingerprint(7, 3, workspace_payload) == normalized_trade_fingerprint(7, 3, import_normalized)
    # 幂等:已归一 dict 二次归一不变
    assert normalized_trade_fingerprint(7, 3, import_normalized) == normalized_trade_fingerprint(
        7, 3, dict(import_normalized)
    )


def test_st2_normalization_actually_changes_raw_hash():
    from src.services.account.trade_write import normalized_trade_fingerprint, trade_fingerprint

    raw = {"trade_date": "2026-07-10", "ts_code": "600519", "side": "buy", "price": "10.50"}
    assert normalized_trade_fingerprint(7, 3, raw) != trade_fingerprint(7, 3, raw)  # 原始 payload 径已死


def test_st2_both_services_route_through_normalizer():
    import src.services.account.account_trade_import_service as ati
    import src.services.account.account_workspace_service as aws

    for fn in (aws._fingerprint, ati._fingerprint):
        src = inspect.getsource(fn)
        assert "normalized_trade_fingerprint(" in src  # 两径都过归一化门(单侧归一=漂移复发)
    # import 的 ts_code wrapper 收编单一实现
    assert "fingerprint_ts_code(" in inspect.getsource(ati._normalize_ts_code)


# ─────────────── ST-3:action_queue INSERT 收口 ───────────────


def test_st3_action_queue_insert_closed_set():
    hits = [
        p.relative_to(_REPO_ROOT).as_posix()
        for p in (_REPO_ROOT / "src").rglob("*.py")
        if "INSERT INTO action_queue" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert hits == ["src/services/action_queue_producers.py"], f"action_queue 写点外溢:{hits}"


def test_st3_enqueue_action_session_and_portfolio(monkeypatch):
    import src.services.action_queue_producers as producers

    captured: dict[str, Any] = {}

    class FakeResult:
        def mappings(self):
            return self

        def one_or_none(self):
            return {"id": 1}

    class FakeSession:
        def execute(self, sql, params):
            captured["sql"], captured["params"] = str(sql), params
            return FakeResult()

    out = producers.enqueue_action(
        user_id=7, source_type="ALERT", source_id=9, ts_code="000001.sz", action="BUY",
        priority=10, payload={"k": 1}, portfolio_id=5, session=FakeSession(),
    )
    assert out == {"id": 1}  # session 径:用调用方事务(trigger+action 原子)
    assert ":portfolio_id" in captured["sql"] and captured["params"]["portfolio_id"] == 5
    assert captured["params"]["ts_code"] == "000001.SZ"
    assert "ON CONFLICT (user_id, source_type, source_id) DO NOTHING" in captured["sql"]


def test_st3_alert_paths_delegate_to_enqueue(monkeypatch):
    import src.services.action_queue_producers as producers
    import src.services.alert_rule.queue as aq

    captured: dict[str, Any] = {}

    def fake_enqueue(**kwargs):
        captured.update(kwargs)
        return {"id": 2}

    monkeypatch.setattr(producers, "enqueue_action", fake_enqueue)
    params = {"family_id": 1, "user_id": 7, "account_id": None, "portfolio_id": 4,
              "ts_code": "000001.SZ", "stock_name": "平安银行", "source_id": 99,
              "action": "BUY", "priority": 10, "payload": {"price": 10.5}}
    out = aq._enqueue_alert_action(params)
    assert out == {"id": 2}
    assert captured["source_type"] == "ALERT" and captured["portfolio_id"] == 4
    assert captured["payload"] == {"price": 10.5}  # dict 透传·序列化归 enqueue_action 统一


# ─────────────── MP-2:C-4 周级 job 注册 ───────────────


def test_mp2_theme_auto_propose_weekly_registered():
    import src.schedulers.jobs as jobs

    assert callable(jobs.job_theme_auto_propose)
    src = inspect.getsource(jobs)
    block = src.split('name="theme_auto_propose"')[1][:400]
    assert "cron_weekdays=(6,)" in block and "cron_hour=22" in block  # 周日 22:00·C-2/C-0f 链后


# ─────────────── K45-F8:premarket 归 5.5 ───────────────


def test_k45f8_premarket_summary_fallback_routed_to_grok():
    # REPORT-LINE-SWITCH(096cdac·2026-07-15)替 K45-F8 旧裁:报告线主线=DeepSeek v4-pro
    # override;此表仅 override env 缺回落时生效=后备档 Grok-4.5(gpt-5.5 不达可用率退役)。
    from src.services.llm.llm_service import TASK_MODEL_ROUTER

    assert TASK_MODEL_ROUTER["premarket_summary"] == "grok-4.5"
    assert "gpt-5.5" not in TASK_MODEL_ROUTER.values()  # 5.5 退役防复活哨兵
