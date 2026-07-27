from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api.operations_routes import _current_user_task_payload, _optional_int
from src.services.ops.auth_service import CurrentUser


def test_task_payload_rebinds_user_scope_and_keeps_profile_choice() -> None:
    user = CurrentUser(
        id=11,
        username="alice",
        display_name="Alice",
        email=None,
        role="USER",
        status="ACTIVE",
    )

    payload = _current_user_task_payload(
        {
            "family_id": 999,
            "user_id": 888,
            "created_by_user_id": 777,
            "account_id": 666,
            "llm_profile_id": 123,
            "ts_code": "000630.SZ",
        },
        user=user,
        account_id=22,
    )

    assert payload["family_id"] == 11
    assert payload["user_id"] == 11
    assert payload["account_id"] == 22
    assert payload["llm_profile_id"] == 123
    assert payload["ts_code"] == "000630.SZ"
    assert "created_by_user_id" not in payload


def test_task_llm_profile_id_parser_rejects_invalid_values() -> None:
    assert _optional_int(None) is None
    assert _optional_int("") is None
    assert _optional_int("123") == 123

    with pytest.raises(HTTPException) as exc_info:
        _optional_int("abc")

    assert exc_info.value.status_code == 400
    assert "llm_profile_id" in str(exc_info.value.detail)


def test_llm_profile_scope_guard_requires_current_user_and_enabled_profile() -> None:
    source = Path("src/services/ops/config_service.py").read_text(encoding="utf-8")
    guard = source[source.index("def assert_llm_profile_usable") :]

    assert "WHERE id = :profile_id" in guard
    assert "AND user_id = :user_id" in guard
    assert "AND enabled IS TRUE" in guard
    assert 'raise LookupError("LLM Profile 不存在、未启用或不属于当前用户")' in guard


def test_llm_profile_update_delete_do_not_leak_or_orphan_credentials() -> None:
    source = Path("src/services/ops/config_service.py").read_text(encoding="utf-8")
    update = source[source.index("def update_llm_profile") : source.index("def set_default_llm_profile")]
    delete = source[source.index("def delete_llm_profile") : source.index("def get_llm_runtime_profile")]

    assert "SELECT encrypted_api_key FROM llm_profiles WHERE id = :profile_id AND user_id = :user_id" in update
    assert '"encrypted_api_key": encrypted or existing["encrypted_api_key"]' in update
    assert "DELETE FROM llm_profiles" in delete
    assert "WHERE id = :profile_id AND user_id = :user_id" in delete
    assert "WHERE user_id = :user_id AND enabled IS TRUE" in delete
    assert "SET is_default = true" in delete


def test_auth_and_admin_boundaries_are_registered_for_config_and_scheduler() -> None:
    config_routes = Path("src/api/config_routes.py").read_text(encoding="utf-8")
    operations_routes = Path("src/api/operations_routes.py").read_text(encoding="utf-8")
    main = Path("src/main.py").read_text(encoding="utf-8")

    assert "allow_origins=_allowed_origins()" in main
    assert "def _origin_allowed" in main
    assert "CSRF_COOKIE_NAME" in main
    assert "CSRF_HEADER_NAME" in main
    assert "not _csrf_valid(request)" in main
    assert "origin not allowed" in main
    assert "csrf token missing or invalid" in main
    assert "PUBLIC_AUTH_PATHS" in main
    assert '"/auth/login"' in main
    assert '"/config/llm/profiles"' not in main[main.index("PUBLIC_AUTH_PATHS") : main.index("def _auth_public_path")]
    assert "actor: CurrentUser = Depends(admin_user)" in config_routes
    assert "def get_system_tushare_config_api(_: CurrentUser = Depends(current_user))" in config_routes
    assert "def scheduler_start_api(_user: CurrentUser = Depends(admin_user))" in operations_routes
    assert "def scheduler_stop_api(_user: CurrentUser = Depends(admin_user))" in operations_routes
    assert "def scheduler_trigger_job_api(name: str, _user: CurrentUser = Depends(admin_user))" in operations_routes


def test_csrf_and_origin_security_are_wired_through_backend_and_frontend() -> None:
    main = Path("src/main.py").read_text(encoding="utf-8")
    auth_service = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")
    auth_routes = Path("src/api/auth_routes.py").read_text(encoding="utf-8")
    settings = Path("src/config/settings.py").read_text(encoding="utf-8")
    env_example = Path(".env.example").read_text(encoding="utf-8")
    client = Path("web/src/api/client.ts").read_text(encoding="utf-8")

    assert 'CSRF_COOKIE_NAME = "a_stock_csrf"' in auth_service
    assert 'CSRF_HEADER_NAME = "x-csrf-token"' in auth_service
    assert "hmac.compare_digest(cookie_token, header_token)" in main
    assert "request.method not in SAFE_METHODS" in main
    assert "not using_bearer" in main
    assert "expose_headers=[CSRF_HEADER_NAME]" in main
    assert "def _attach_csrf_token" in main
    assert "response.delete_cookie(CSRF_COOKIE_NAME" in auth_routes
    assert "cors_allowed_origins" in settings
    assert "CORS_ALLOWED_ORIGINS=" in env_example
    assert 'const CSRF_COOKIE_NAME = "a_stock_csrf"' in client
    assert 'const CSRF_HEADER_NAME = "X-CSRF-Token"' in client
    assert "latestCsrfToken" in client
    assert "UNSAFE_METHODS.has(method.toUpperCase())" in client
    assert "readCookie(CSRF_COOKIE_NAME) ?? latestCsrfToken" in client
    assert "headers[CSRF_HEADER_NAME] = csrf" in client
    assert "resp.headers.get(CSRF_HEADER_NAME)" in client


def test_csrf_and_same_origin_helpers_accept_only_matching_tokens() -> None:
    from src import main

    good_request = SimpleNamespace(cookies={"a_stock_csrf": "token-1"}, headers={"x-csrf-token": "token-1"})
    missing_header = SimpleNamespace(cookies={"a_stock_csrf": "token-1"}, headers={})
    mismatched = SimpleNamespace(cookies={"a_stock_csrf": "token-1"}, headers={"x-csrf-token": "token-2"})

    assert main._csrf_valid(good_request)
    assert not main._csrf_valid(missing_header)
    assert not main._csrf_valid(mismatched)
    assert main._same_origin("http://127.0.0.1:5173", "127.0.0.1:5173", "http")
    assert not main._same_origin("https://evil.example", "127.0.0.1:5173", "http")


@pytest.mark.slow
def test_frontend_config_and_workflow_pages_expose_profile_controls_without_mojibake() -> None:
    settings = Path("web/src/pages/SettingsPage.tsx").read_text(encoding="utf-8")
    workflows = Path("web/src/pages/WorkflowsPage.tsx").read_text(encoding="utf-8")
    operations_hooks = Path("web/src/api/operationsHooks.ts").read_text(encoding="utf-8")
    system_hooks = Path("web/src/api/systemHooks.ts").read_text(encoding="utf-8")

    assert 'value: "config", label: "配置中心"' in settings
    assert "function LLMProfilesPanel" in settings
    assert "function LLMProfileField" in workflows
    assert "默认配置" in workflows
    assert "llm_profile_id: llmProfileId" in workflows
    assert "删除 LLM Profile 前请输入名称" in settings
    assert "生成一次性密码重置码前请输入用户名" in settings
    assert "确认${nextStatus === \"DISABLED\" ? \"禁用\" : \"启用\"}用户前请输入用户名" in settings
    assert "confirmText" in settings
    assert "confirm_text: text" in settings
    assert "confirm_text=${encodeURIComponent(confirmText)}" in system_hooks
    assert "confirm_text: confirmText" in operations_hooks
    assert "mutationFn: ({ userId, status, confirmText }" in operations_hooks
    assert "mutationFn: (body: { user_id: number; expires_in_minutes?: number; confirm_text: string })" in operations_hooks
    assert "״̬" not in settings + workflows
    assert "֪ͨ" not in settings + workflows


@pytest.mark.slow
def test_frontend_news_governance_panel_and_search_explanation_are_wired() -> None:
    settings = Path("web/src/pages/SettingsPage.tsx").read_text(encoding="utf-8")
    news_page = Path("web/src/pages/NewsPage.tsx").read_text(encoding="utf-8")
    operations_hooks = Path("web/src/api/operationsHooks.ts").read_text(encoding="utf-8")
    research_hooks = Path("web/src/api/researchHooks.ts").read_text(encoding="utf-8")
    types = Path("web/src/api/types.ts").read_text(encoding="utf-8")

    assert 'value: "news-governance", label: "新闻治理", content: <NewsGovernanceTab isAdmin={isAdmin} />' in settings
    assert "function NewsGovernanceTab" in settings
    assert "useNewsGovernanceAudit(isAdmin)" in settings
    assert "useNewsObjectRefs({ limit: 12 }, isAdmin)" in settings
    assert "useReplayNewsIngestBatch()" in settings
    assert "window.confirm" in settings
    assert "Dry-run" in settings
    assert "新闻证据链抽样" in settings
    assert "function NewsObjectRefRowView({ item }" in settings
    assert "<NewsObjectRefRowView key={ref.id} item={ref} />" in settings
    assert "<NewsObjectRefRowView key={ref.id} ref={ref} />" not in settings
    assert "/admin/news/governance-audit" in operations_hooks
    assert "export function useNewsGovernanceAudit(enabled = true)" in operations_hooks
    assert "enabled," in operations_hooks
    assert "/admin/news/ingest-batches/${batch_id}/replay" in operations_hooks
    assert 'invalidateQueries({ queryKey: ["admin", "news-governance-audit"] })' in operations_hooks
    assert "export interface NewsGovernanceAudit" in types
    assert "export interface NewsIngestReplayResult" in types

    assert "useNewsSearch" in news_page
    assert "function RankingExplanation" in news_page
    assert "function TelegraphItem" in news_page
    assert "<RankingExplanation news={news} />" in news_page
    assert "<EvidenceLinks refs={news.evidence_refs ?? []} />" in news_page
    assert "ranking_explanation" in news_page
    assert "/news/search" in research_hooks


@pytest.mark.slow
def test_frontend_ops_monitor_panel_is_wired() -> None:
    settings = Path("web/src/pages/SettingsPage.tsx").read_text(encoding="utf-8")
    system_hooks = Path("web/src/api/systemHooks.ts").read_text(encoding="utf-8")
    types = Path("web/src/api/types.ts").read_text(encoding="utf-8")

    assert 'value: "ops", label: "运维监控", content: <OpsMonitorTab isAdmin={isAdmin} />' in settings
    assert "function OpsMonitorTab" in settings
    assert "useOpsDashboard(24, isAdmin)" in settings
    assert "Tushare / 中转站吞吐" in settings
    assert "后台任务" in settings
    assert "同步任务" in settings
    assert "市场数据边界" in settings
    assert "事件验证边界" in settings
    assert "export function useOpsDashboard" in system_hooks
    assert "export function useOpsDashboard(hours = 24, enabled = true)" in system_hooks
    assert '"/admin/ops/dashboard"' in system_hooks
    assert "export interface OpsDashboard" in types
    assert "OpsTushareTelemetryEvent" in types


@pytest.mark.slow
def test_frontend_admin_only_queries_are_role_gated() -> None:
    market = Path("web/src/pages/MarketDataPage.tsx").read_text(encoding="utf-8")
    settings = Path("web/src/pages/SettingsPage.tsx").read_text(encoding="utf-8")
    operations_hooks = Path("web/src/api/operationsHooks.ts").read_text(encoding="utf-8")
    research_hooks = Path("web/src/api/researchHooks.ts").read_text(encoding="utf-8")
    system_hooks = Path("web/src/api/systemHooks.ts").read_text(encoding="utf-8")

    assert "useAuthMe" in market
    assert 'const isAdmin = me?.role === "ADMIN"' in market
    assert "useMarketSignalCoverage({ days: signalDays, max_symbols: signalMaxSymbols }, isAdmin)" in market
    assert "管理员可查看市场信号覆盖率" in market
    assert "export function useMarketSignalCoverage(" in operations_hooks
    assert '"/admin/timescale/market-signals/coverage"' in operations_hooks
    assert "enabled," in operations_hooks
    assert "retry: false" in operations_hooks

    assert '<OpsMonitorTab isAdmin={isAdmin} />' in settings
    assert '<DataSourceHealthTab isAdmin={isAdmin} />' in settings
    assert '<NewsGovernanceTab isAdmin={isAdmin} />' in settings
    assert '<BackupTab isAdmin={isAdmin} />' in settings
    assert "useDataSourceHealth(isAdmin)" in settings
    assert "useObjectAssets({" in settings and "}, isAdmin)" in settings
    assert "当前账号不是管理员，此模块已隐藏。" in settings
    assert "export function useDataSourceHealth(enabled = true)" in research_hooks
    assert "export function useOpsDashboard(hours = 24, enabled = true)" in system_hooks


@pytest.mark.slow
def test_test003_playwright_browser_smoke_is_wired() -> None:
    package_json = Path("web/package.json").read_text(encoding="utf-8")
    playwright_config = Path("web/playwright.config.ts").read_text(encoding="utf-8")
    e2e = Path("web/e2e/test003-news-governance.spec.ts").read_text(encoding="utf-8")
    web_gitignore = Path("web/.gitignore").read_text(encoding="utf-8")

    assert '"e2e:test003": "playwright test e2e/test003-news-governance.spec.ts"' in package_json
    assert '"@playwright/test"' in package_json
    assert "channel: \"chrome\"" in playwright_config
    assert "TEST003_E2E_USER" in e2e
    assert "TEST003_E2E_PASSWORD" in e2e
    assert "page.request.post(\"/api/auth/login\"" in e2e
    assert "配置中心" in e2e
    assert "系统 Tushare" in e2e
    assert "用户 LLM Profile" in e2e
    assert "新建 LLM Profile" in e2e
    assert "新闻治理" in e2e
    assert "新闻证据链抽样" in e2e
    assert "投资账户" in e2e
    assert "账户总览" in e2e
    assert "交易流水" in e2e
    assert "风险分析" in e2e
    assert "工作流" in e2e
    assert "工作流目录" in e2e
    assert "盘前播报" in e2e
    assert "个股深度分析" in e2e
    assert "LLM 配置" in e2e
    assert "默认配置" in e2e
    assert "跳过 LLM（仅出数据）" in e2e
    assert "跳过 LLM（仅技术 + 基本面 + 风险）" in e2e
    assert "排序解释" in e2e
    assert "consoleErrors" in e2e
    assert "test-results" in web_gitignore
    assert "playwright-report" in web_gitignore
