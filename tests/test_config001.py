from pathlib import Path

import pytest

from src.domain.schemas import LLMChatRequest
from src.infrastructure.llm_client import LLMClientBudgetExceeded, LLMClientError
from src.infrastructure.tushare_client import TushareClient
from src.infrastructure import tushare_client
from src.services.ops import config_service
from src.services.llm import llm_service


def test_config001_revision_defines_provider_and_profile_tables() -> None:
    source = Path("alembic/versions/20260608_008_config001_provider_settings.py").read_text(encoding="utf-8")

    assert 'revision = "20260608_008"' in source
    assert 'down_revision = "20260608_007"' in source
    assert '"system_provider_settings"' in source
    assert '"llm_profiles"' in source
    assert '"external_call_audits"' in source
    assert '"encrypted_secret"' in source
    assert '"encrypted_api_key"' in source


def test_official_llm_provider_urls_are_backend_controlled() -> None:
    providers = config_service.official_llm_providers()

    assert providers["OPENAI"]["base_url"] == "https://api.openai.com/v1"
    assert providers["DEEPSEEK"]["base_url"] == "https://api.deepseek.com/v1"
    assert all(value["base_url"].startswith("https://") for value in providers.values())


def test_custom_llm_profile_blocks_local_or_insecure_base_urls() -> None:
    with pytest.raises(ValueError):
        config_service._validate_custom_base_url("http://example.com/v1")
    with pytest.raises(ValueError):
        config_service._validate_custom_base_url("https://localhost/v1")
    with pytest.raises(ValueError):
        config_service._validate_custom_base_url("https://127.0.0.1/v1")
    with pytest.raises(ValueError):
        config_service._validate_custom_base_url("https://10.0.0.8/v1")
    with pytest.raises(ValueError):
        config_service._validate_custom_base_url("https://169.254.169.254/latest/meta-data")

    assert config_service._validate_custom_base_url("https://llm.example.com/v1") == "https://llm.example.com/v1"


def test_secret_encryption_masks_and_redacts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_service.settings, "config_secret_key", "test-secret-for-config-001")

    ciphertext = config_service.encrypt_secret("sk-test-secret-value")

    assert ciphertext
    assert "sk-test-secret-value" not in ciphertext
    assert config_service.decrypt_secret(ciphertext) == "sk-test-secret-value"
    assert config_service.mask_secret("sk-test-secret-value") == "sk-t...alue"
    assert "sk-test-secret-value" not in config_service.redact_error("authorization token api_key sk-test-secret-value")


def test_config_routes_enforce_admin_for_system_tushare_and_user_scope_for_llm() -> None:
    source = Path("src/api/config_routes.py").read_text(encoding="utf-8")

    assert '@router.put("/admin/config/system/tushare"' in source
    assert "actor: CurrentUser = Depends(admin_user)" in source
    assert '@router.post("/admin/config/system/tushare/test"' in source
    assert "def get_system_tushare_config_api(_: CurrentUser = Depends(current_user))" in source
    assert "config_service.list_llm_profiles(user.id)" in source
    assert "user_id=user.id" in source
    assert "profile_id=profile_id" in source
    assert "user_id=payload.user_id" not in source


def test_llm_route_overwrites_client_supplied_user_scope() -> None:
    source = Path("src/api/llm_routes.py").read_text(encoding="utf-8")

    assert "user: CurrentUser = Depends(current_user)" in source
    assert "payload.user_id = user.id" in source
    assert "payload.family_id = None" in source
    assert "list_llm_calls(limit=limit, task_type=task_type, status=status, user=user)" in source


def test_tushare_client_uses_system_config_not_user_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config_service,
        "get_system_tushare_runtime_config",
        lambda: {
            "token": "admin-token",
            "api_url": "https://tushare.example.com",
            "rate_per_minute": 7,
            "min_interval_seconds": 0.01,
            "parallel_workers": 2,
        },
    )
    monkeypatch.setattr(config_service.settings, "tushare_token", "")

    client = config_service.make_system_tushare_client()

    assert client.token == "admin-token"
    assert client.api_url == "https://tushare.example.com"


def test_tushare_provider_cooldown_fast_fails_without_sleep_or_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Limiter:
        def acquire(self) -> float:
            return 0.0

    sleeps: list[float] = []

    def fake_cooldown(_provider: str, _scope: str):
        return {"reason": "cooling", "remaining_ttl_seconds": 1}

    monkeypatch.setattr(tushare_client, "get_provider_cooldown", fake_cooldown)
    monkeypatch.setattr(tushare_client, "_remember_local_cooldown", lambda _seconds: None)
    monkeypatch.setattr(tushare_client.time, "sleep", lambda seconds: sleeps.append(float(seconds)))
    monkeypatch.setattr(tushare_client, "_record_tushare_call", lambda **_kwargs: None)
    monkeypatch.setattr(
        tushare_client,
        "get_shared_http_client",
        lambda: (_ for _ in ()).throw(AssertionError("cooldown must not touch transport")),
    )

    client = TushareClient(token="token", api_url="https://tushare.example.com", rate_limiter=_Limiter())

    with pytest.raises(tushare_client.TushareCooldownError) as exc_info:
        client._call_api("daily", max_retries=2)  # noqa: SLF001 - cooldown fast-fail contract

    assert exc_info.value.retry_after == 1.0
    assert sleeps == []


def test_tushare_config_exposes_parallel_workers() -> None:
    route_source = Path("src/api/config_routes.py").read_text(encoding="utf-8")
    config_source = Path("src/services/ops/config_service.py").read_text(encoding="utf-8")
    settings_source = Path("src/config/settings.py").read_text(encoding="utf-8")

    assert "parallel_workers" in route_source
    assert "get_system_tushare_parallel_workers" in config_source
    assert "tushare_parallel_workers" in settings_source
    assert 'TUSHARE_RATE_PER_MINUTE", "180"' in settings_source
    assert 'TUSHARE_MIN_INTERVAL_SECONDS", "0"' in settings_source


def test_public_sync_paths_use_admin_tushare_config_not_llm_profiles() -> None:
    backfill_source = Path("src/services/market/market_backfill_service.py").read_text(encoding="utf-8")
    scheduler_source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")
    health_source = Path("src/services/data_sync/data_source_health_service.py").read_text(encoding="utf-8")
    tushare_source = Path("src/infrastructure/tushare_client.py").read_text(encoding="utf-8")
    config_source = Path("src/services/ops/config_service.py").read_text(encoding="utf-8")

    # DM-3 Phase 2b: market coverage_summary/start_repair pruned (one carried a config guard); live sync paths stay guarded.
    assert backfill_source.count("config_service.is_system_tushare_configured()") >= 5
    assert "settings.tushare_token" not in backfill_source
    assert scheduler_source.count("config_service.is_system_tushare_configured()") >= 2
    assert "settings.tushare_token" not in scheduler_source
    assert "config_service.is_system_tushare_configured()" in health_source
    assert "config_service.make_system_tushare_client()" in health_source
    # CONSOLIDATE-001 P1: system (DB admin) tushare config is resolved by the service-layer
    # factory and injected; infra reads only Settings and imports no service layer.
    assert "get_system_tushare_runtime_config" in config_source
    assert "def make_system_tushare_client" in config_source
    assert "from src.services" not in tushare_source
    assert "get_llm_runtime_profile" not in tushare_source


def test_make_system_tushare_client_injects_resolved_config_equivalently(monkeypatch: pytest.MonkeyPatch) -> None:
    # CONSOLIDATE-001 P1 equivalence: the service-layer factory must inject the EXACT
    # config the old TushareClient.__init__ resolved internally — token/api_url fall
    # back to settings via `or`, rate/interval via _coalesce. Capture the kwargs the
    # factory passes to the infra client to prove value-for-value equivalence.
    from src.services.ops import config_service

    monkeypatch.setattr(
        config_service,
        "get_system_tushare_runtime_config",
        lambda: {
            "token": "db-token",
            "api_url": "https://db.example.com/",
            "rate_per_minute": 42,
            "min_interval_seconds": 0.25,
        },
    )
    captured: dict[str, object] = {}

    class _CaptureClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("src.infrastructure.tushare_client.TushareClient", _CaptureClient)

    config_service.make_system_tushare_client(timeout=77)
    assert captured == {
        "token": "db-token",
        "api_url": "https://db.example.com/",
        "rate_per_minute": 42,
        "min_interval_seconds": 0.25,
        "timeout": 77,
    }

    # Empty DB token → settings fallback (the `or settings.tushare_token` branch).
    monkeypatch.setattr(config_service.settings, "tushare_token", "env-fallback-token")
    monkeypatch.setattr(
        config_service,
        "get_system_tushare_runtime_config",
        lambda: {"token": "", "api_url": "https://x/", "rate_per_minute": 5, "min_interval_seconds": 0.0},
    )
    captured.clear()
    config_service.make_system_tushare_client()
    assert captured["token"] == "env-fallback-token"
    assert captured["timeout"] == 60


def test_data_source_health_uses_real_pings_for_registered_services() -> None:
    health_source = Path("src/services/data_sync/data_source_health_service.py").read_text(encoding="utf-8")

    assert "_ping_planned" not in health_source
    # T5 补登(2026-07-10):两现役主源入册(fqkline 指数日线/slist 概念板块·baidu_concept 降 fallback 位)
    for key in ("eastmoney_research", "ths_eps_forecast", "baidu_concept", "dragon_tiger_market",
                "tencent_index_kline", "eastmoney_slist"):
        assert f'"key": "{key}"' in health_source
    # north_minute 断言口径修:原「源文本 grep」被 F-003 的 RETIRED_SOURCE_KEYS 字面误命中——
    # 真不变式=SOURCES 静态项不回潮 + 退役集在册(读侧排除历史 DB row)
    assert '"key": "north_minute"' not in health_source
    assert '"north_minute"' in health_source.split("RETIRED_SOURCE_KEYS")[1][:120]
    assert '"ping": _ping_eastmoney_research' in health_source
    assert '"ping": _ping_ths_eps_forecast' in health_source
    assert '"ping": _ping_baidu_concept' in health_source
    assert '"ping": _ping_dragon_tiger_market' in health_source
    assert '"ping": _ping_mootdx_l2' in health_source
    assert '"ping": _ping_tencent_index_kline' in health_source
    assert '"ping": _ping_eastmoney_slist' in health_source


def test_external_call_audit_query_is_user_scoped_by_default() -> None:
    source = Path("src/services/ops/config_service.py").read_text(encoding="utf-8")
    llm_source = Path("src/services/llm/llm_service.py").read_text(encoding="utf-8")

    fn = source[source.index("def list_external_call_audits") :]
    assert "if not include_all_users:" in fn
    assert 'where.append("user_id = :user_id")' in fn
    assert 'params["user_id"] = user_id' in fn
    assert "include_all_users=user.is_admin" in llm_source


@pytest.mark.skip(reason="frontend static contract moved out of backend fast suite")
def test_settings_page_exposes_config_center_without_leaking_secrets() -> None:
    source = Path("web/src/pages/SettingsPage.tsx").read_text(encoding="utf-8")

    assert 'value: "config", label: "配置中心"' in source
    assert "function TushareConfigPanel" in source
    assert "当前账号不是管理员，只能查看 Tushare 可用状态" in source
    assert "function LLMProfilesPanel" in source
    assert "官方地址由后端注册表固定，用户不能覆盖" in source
    assert "留空保留原密钥" in source
    assert "token_mask" in source
    assert "api_key_mask" in source
    assert "type=\"password\"" in source
    assert "selectedProvider?.base_url" in source
    assert "disabled={form.provider_kind === \"OFFICIAL\"}" in source


def test_user_llm_without_profile_does_not_fallback_to_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_service, "get_llm_runtime_profile", lambda user_id, profile_id=None: None)
    monkeypatch.setattr(config_service, "record_external_call_audit", lambda **kwargs: {"id": 1})
    monkeypatch.setattr(llm_service, "_record_llm_call", lambda **kwargs: {"id": 1})

    with pytest.raises(LLMClientError, match="当前用户未配置可用 LLM Profile"):
        llm_service.chat(LLMChatRequest(user_id=123, prompt="hello"))


def test_llm_chat_accepts_explicit_profile_and_audits_requested_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: dict[str, object] = {}

    def fake_runtime(user_id: int | None, profile_id: int | None = None):
        requested["user_id"] = user_id
        requested["profile_id"] = profile_id
        return None

    monkeypatch.setattr(config_service, "get_llm_runtime_profile", fake_runtime)
    monkeypatch.setattr(config_service, "record_external_call_audit", lambda **kwargs: requested.setdefault("audit", kwargs) or {"id": 1})
    monkeypatch.setattr(llm_service, "_record_llm_call", lambda **kwargs: {"id": 1})

    with pytest.raises(LLMClientError):
        llm_service.chat(LLMChatRequest(user_id=123, llm_profile_id=456, prompt="hello"))

    assert requested["user_id"] == 123
    assert requested["profile_id"] == 456
    assert (requested["audit"] or {})["metadata"]["requested_profile_id"] == 456


def test_llm_chat_budget_exceeded_returns_honest_degraded_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    audits: list[dict] = []
    llm_calls: list[dict] = []

    class BudgetedClient:
        provider = "llm.example"
        model = "gpt-budget"

        def __init__(self, **kwargs):
            pass

        def chat(self, **kwargs):
            raise LLMClientBudgetExceeded("LLM budget exceeded: per_user_day used=1.5 limit=1.5")

    monkeypatch.setattr(
        config_service,
        "get_llm_runtime_profile",
        lambda user_id, profile_id=None: {
            "id": 9,
            "name": "Budget",
            "provider": "packyapi",
            "base_url": "https://llm.example/v1",
            "api_key": "secret",
            "model": "gpt-budget",
            "timeout_seconds": 10,
            "max_retries": 0,
        },
    )
    monkeypatch.setattr(config_service, "record_external_call_audit", lambda **kwargs: audits.append(kwargs) or {"id": 5})
    monkeypatch.setattr(llm_service, "_record_llm_call", lambda **kwargs: llm_calls.append(kwargs) or {"id": 6})
    monkeypatch.setattr(llm_service, "LLMClient", BudgetedClient)

    result = llm_service.chat(LLMChatRequest(user_id=123, task_type="stock_analysis", prompt="hello"))

    assert result["content"] is None
    assert result["llm_degraded"] is True
    assert "per_user_day" in result["degraded_reason"]
    assert result["usage"] == {}
    assert audits[0]["status"] == "BUDGET_EXCEEDED"
    assert llm_calls[0]["status"] == "BUDGET_EXCEEDED"


def test_report_workflows_propagate_explicit_llm_profile_to_tasks_and_prompts() -> None:
    schemas = Path("src/domain/schemas.py").read_text(encoding="utf-8")
    operations_routes = Path("src/api/operations_routes.py").read_text(encoding="utf-8")
    stock_routes = Path("src/api/stock_routes.py").read_text(encoding="utf-8")
    task_handlers = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    premarket = Path("src/workflows/premarket_workflow.py").read_text(encoding="utf-8")
    stock = Path("src/workflows/stock_analysis_workflow.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/workflows/stock_analysis").glob("*.py")))
    scheduler = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")

    assert "llm_profile_id: int | None = None" in schemas
    assert "def _assert_llm_profile_scope" in operations_routes
    assert "_assert_llm_profile_scope(user.id, payload.llm_profile_id)" in operations_routes
    assert '"llm_profile_id": payload.llm_profile_id' in operations_routes
    assert "config_service.assert_llm_profile_usable(user.id, options.llm_profile_id)" in stock_routes
    assert '"llm_profile_id": payload.llm_profile_id' in stock_routes
    assert 'llm_profile_id=payload.get("llm_profile_id")' in task_handlers
    assert 'llm_profile_id=state.get("llm_profile_id")' in premarket
    assert 'llm_profile_id=state.get("llm_profile_id")' in stock
    assert '"llm_profile_id": args.get("llm_profile_id")' in scheduler
