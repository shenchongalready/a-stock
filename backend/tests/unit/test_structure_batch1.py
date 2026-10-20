"""结构收敛车第一批(2026-07-10):ST-5 settings 收口(runtime_env 统一读点·10 文件)/
RC-2 券商流水坏形数值 reject(不伪 0)/ DF-5 未知来源置信度末端兜底删。各带等价测。"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── ST-5:runtime_env 语义 ───────────────

def test_env_flag_semantics(monkeypatch):
    from src.config.runtime_env import env_flag

    monkeypatch.delenv("X_FLAG", raising=False)
    assert env_flag("X_FLAG") is False and env_flag("X_FLAG", "true") is True  # 默认值生效
    for truthy in ("1", "true", "YES", "On"):
        monkeypatch.setenv("X_FLAG", truthy)
        assert env_flag("X_FLAG") is True, truthy
    for falsy in ("0", "false", "off", ""):
        monkeypatch.setenv("X_FLAG", falsy)
        assert env_flag("X_FLAG", "true") is False, falsy  # 显式设值覆盖默认


def test_env_interval_seconds_semantics(monkeypatch):
    from src.config.runtime_env import env_interval_seconds

    monkeypatch.delenv("X_IVL", raising=False)
    assert env_interval_seconds("X_IVL", 1.5) == 1.5
    monkeypatch.setenv("X_IVL", "0.2")
    assert env_interval_seconds("X_IVL", 1.5) == 0.2
    monkeypatch.setenv("X_IVL", "-3")
    assert env_interval_seconds("X_IVL", 1.5) == 0.0  # 下限 0(与原 max(0.0,·) 同)
    monkeypatch.setenv("X_IVL", "abc")
    assert env_interval_seconds("X_IVL", 1.5) == 1.5  # 非法回退默认(与原 except 同)


# ─────────────── ST-5:逐点等价 ───────────────

def test_auth_flags_equivalence(monkeypatch):
    # ST-4(修复车D)取代 ST-5 调用时读:AUTH_ENABLED 收进 settings(启动读定·安全开关不运行中翻转);
    # ALLOW_INSECURE_MULTIUSER 仍走 runtime_env 调用时读(不在本刀)
    from src.config.settings import settings
    from src.services.ops.auth_service import auth_enabled
    from src.services.ops.auth_startup_guard import allow_insecure_multiuser

    monkeypatch.delenv("ALLOW_INSECURE_MULTIUSER", raising=False)
    monkeypatch.setattr(settings, "auth_enabled", True)
    assert auth_enabled() is True and allow_insecure_multiuser() is False  # 默认 true/false 保真
    monkeypatch.setattr(settings, "auth_enabled", False)
    monkeypatch.setenv("ALLOW_INSECURE_MULTIUSER", "YES")
    assert auth_enabled() is False and allow_insecure_multiuser() is True


def test_throttle_intervals_equivalence(monkeypatch):
    from src.services.ops.concept_ingest_service import _slist_min_interval
    from src.services.ops.investor_qa_service import _qa_min_interval
    from src.services.providers.eastmoney_client_service import _em_min_interval

    for env in ("EASTMONEY_MIN_INTERVAL_SECONDS", "INVESTOR_QA_MIN_INTERVAL_SECONDS", "CONCEPT_SLIST_MIN_INTERVAL_SECONDS"):
        monkeypatch.delenv(env, raising=False)
    assert (_em_min_interval(), _qa_min_interval(), _slist_min_interval()) == (1.0, 1.0, 1.5)  # 各默认保真
    monkeypatch.setenv("EASTMONEY_MIN_INTERVAL_SECONDS", "junk")
    assert _em_min_interval() == 1.0  # 非法回退


def test_worker_heartbeat_strict_one_semantics(monkeypatch):
    from src.services.data_sync.worker_health_service import start_worker_heartbeat_thread

    monkeypatch.delenv("ASTOCK_WORKER_HEARTBEAT", raising=False)
    assert start_worker_heartbeat_thread() is False
    monkeypatch.setenv("ASTOCK_WORKER_HEARTBEAT", "true")
    assert start_worker_heartbeat_thread() is False  # 严格 "1" 语义钉住:通用真值不启


def test_iwencai_token_and_index_codes(monkeypatch):
    from src.services.market.index_daily_service import _DEFAULT_INDEX_DAILY_CODES, _load_index_daily_codes
    from src.services.providers.iwencai_nl_service import TOKEN_ENV, x_claw_configured

    monkeypatch.delenv(TOKEN_ENV, raising=False)
    assert x_claw_configured() is False
    monkeypatch.setenv(TOKEN_ENV, "tok")
    assert x_claw_configured() is True
    monkeypatch.delenv("INDEX_DAILY_CODES", raising=False)
    assert _load_index_daily_codes() == frozenset(_DEFAULT_INDEX_DAILY_CODES)
    monkeypatch.setenv("INDEX_DAILY_CODES", " 000001.sh ,399006.SZ,")
    assert _load_index_daily_codes() == frozenset({"000001.SH", "399006.SZ"})  # strip/upper 口径保真


def test_llm_provider_override_env_equivalence(monkeypatch):
    import src.services.llm.llm_service as llm

    task_type, spec = next(iter(llm.TASK_PROVIDER_OVERRIDE.items()))
    for key in (spec["base_url_env"], spec["api_key_env"], spec["model_env"]):
        monkeypatch.delenv(str(key), raising=False)
    assert llm._resolve_provider_override(task_type) is None  # env 不全 → 回落 System profile
    monkeypatch.setenv(str(spec["base_url_env"]), "https://x")
    monkeypatch.setenv(str(spec["api_key_env"]), "k")
    monkeypatch.setenv(str(spec["model_env"]), "m")
    out = llm._resolve_provider_override(task_type)
    assert out and out["base_url"] == "https://x" and out["model"] == "m"


def test_theme_auto_max_calls_via_domain_env():
    import inspect

    import src.services.news.theme_auto_propose_service as tap

    assert isinstance(tap.THEME_AUTO_MAX_CALLS, int) and tap.THEME_AUTO_MAX_CALLS == 300
    assert 'env_int("THEME_AUTO_MAX_CALLS", 300)' in inspect.getsource(tap)


def test_st5_services_layer_zero_direct_getenv():
    # 闭集闸:src/services 层 os.getenv/os.environ 直读清零——新增须走 runtime_env/domain_env
    hits = [
        str(p.relative_to(_REPO_ROOT))
        for p in (_REPO_ROOT / "src" / "services").rglob("*.py")
        if "os.getenv" in p.read_text(encoding="utf-8", errors="replace")
        or "os.environ" in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert hits == [], f"服务层 env 直读回潮:{hits}"


# ─────────────── RC-2:坏形数值 reject 不伪 0 ───────────────

def test_rc2_decimal_missing_vs_malformed():
    from src.services.account.account_trade_import_service import _decimal

    assert _decimal(None) == Decimal("0") and _decimal("") == Decimal("0") and _decimal("  ") == Decimal("0")
    assert _decimal("1,234.5") == Decimal("1234.5")  # 千分位口径保真
    assert _decimal("N/A") is None and _decimal("12..5") is None  # 坏形→None(不再伪 0)


def test_rc2_normalize_rejects_malformed_row():
    from src.services.account.account_trade_import_service import _normalize

    good = {"ts_code": "000001.SZ", "trade_date": "2026-07-10", "side": "BUY",
            "price": "10.5", "quantity": "100", "fee": "5", "tax": "0"}
    _, err = _normalize(good)
    assert err is None
    bad_fee = dict(good, fee="N/A")
    normalized, err = _normalize(bad_fee)
    assert err is not None and "invalid fee" in err  # 行 reject + error 列表(status→INVALID)
    assert normalized["fee"] is None  # 不伪 0 落库
    bad_amount = dict(good, amount="--")
    _, err = _normalize(bad_amount)
    assert err is not None and "invalid amount" in err
    # 原有校验口径保真
    _, err = _normalize(dict(good, price="0"))
    assert "price must be positive" in (err or "")


# ─────────────── DF-5:未知来源置信度诚实 None ───────────────

def _profile_with_row(monkeypatch, row):
    import src.services.event_query.impacts as imp

    monkeypatch.setattr(imp, "fetch_all", lambda *_a, **_k: [row])
    return imp.event_source_profile("e1")


def test_df5_unknown_source_confidence_none(monkeypatch):
    out = _profile_with_row(monkeypatch, {"source": "unheard_source", "confidence": None, "priority": None})
    assert out["confidence"] is None  # 末端 0.60 兜底已删·诚实 None
    assert out["priority"] == 10  # 排序中性缺省保留(非置信语义)


def test_df5_known_paths_unchanged(monkeypatch):
    from src.services.shared.confidence_engine import SOURCE_PROFILES

    known_source, known_profile = next(iter(SOURCE_PROFILES.items()))
    out = _profile_with_row(monkeypatch, {"source": known_source, "confidence": None, "priority": None})
    assert out["confidence"] == float(known_profile["confidence"])  # profile 命中路径不变
    out2 = _profile_with_row(monkeypatch, {"source": known_source, "confidence": 0.91, "priority": 5})
    assert out2["confidence"] == 0.91  # row 值优先不变
