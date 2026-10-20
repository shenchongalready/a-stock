from pathlib import Path

import pytest

from src.services.portfolio import portfolio_risk_service, position_sizing_service


def test_account002_revision_defines_research_portfolio_tables() -> None:
    source = Path("alembic/versions/20260610_025_account002_research_portfolios.py").read_text(encoding="utf-8")

    assert 'revision = "20260610_025"' in source
    assert 'down_revision = "20260609_024"' in source
    assert '"research_portfolios"' in source
    assert '"research_portfolio_positions"' in source
    assert '"source_account_id"' in source
    assert "portfolio_type IN ('TARGET', 'SIMULATION', 'SNAPSHOT')" in source
    assert "uq_research_portfolio_positions_code" in source
    assert '["user_id"], ["app_users.id"]' in source
    assert '["source_account_id"], ["investment_accounts.id"]' in source


def test_account002h_revision_defines_research_portfolio_shares() -> None:
    source = Path("alembic/versions/20260610_026_account002_research_portfolio_shares.py").read_text(encoding="utf-8")

    assert 'revision = "20260610_026"' in source
    assert 'down_revision = "20260610_025"' in source
    assert '"research_portfolio_shares"' in source
    assert "permission IN ('VIEW')" in source
    assert "status IN ('ACTIVE', 'REVOKED')" in source
    assert "owner_user_id <> shared_with_user_id" in source
    assert "uq_research_portfolio_active_share" in source
    assert '["portfolio_id"], ["research_portfolios.id"]' in source
    assert '["owner_user_id"], ["app_users.id"]' in source
    assert '["shared_with_user_id"], ["app_users.id"]' in source


def test_account002_services_are_user_scoped_and_not_real_account_authority() -> None:
    service_source = Path("src/services/research_portfolio_service.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/research_portfolio").glob("*.py")))
    route_source = Path("src/api/research_portfolio_routes.py").read_text(encoding="utf-8")

    assert "WHERE p.id = :portfolio_id AND p.user_id = :user_id" in service_source
    assert "WHERE p.user_id = :user_id AND p.status <> 'ARCHIVED'" in service_source
    assert "WHERE user_id = :user_id AND portfolio_id = :portfolio_id" in service_source
    assert "account_workspace_service.account_overview(user_id, account_id" in service_source
    assert "def create_snapshot_from_account" in service_source
    assert "def compare_to_account" in service_source
    assert "def create_target_from_position_suggestions" in service_source
    assert "def backtest_research_portfolio" in service_source
    assert "def generate_rebalance_draft" in service_source
    assert "def assess_risk_budget" in service_source
    assert "def share_research_portfolio" in service_source
    assert "def revoke_research_portfolio_share" in service_source
    assert "def copy_research_portfolio" in service_source
    assert "def copy_shared_research_portfolio" in service_source
    assert "def list_shared_with_me" in service_source
    assert "research_portfolio_shares" in service_source
    assert "permission, status, note" in service_source
    assert "source_account_id" in service_source
    assert '"source_account_id": None' in service_source
    assert "ClickHouse" not in service_source
    assert "ts_daily_quotes" in service_source
    assert "调仓草案仅用于投研推演" in service_source
    assert "max_drawdown_budget" in service_source
    assert "concentration_hhi" in service_source
    assert "risk_level" in service_source
    assert "stress_tests" in service_source
    assert "research_portfolio_stress_v1" in service_source
    assert "generate_position_suggestions(realtime=True, exposure=exposure)" in service_source
    assert '"source": "position_suggestions"' in service_source
    assert "def update_research_portfolio" in service_source
    assert "def delete_research_position" in service_source
    assert "def archive_research_portfolio" in service_source
    assert "def delete_research_portfolio" in service_source
    assert "def _constraint_warnings" in service_source
    assert "def _normalize_target_rows" in service_source
    assert "def _stock_metadata_by_code" in service_source
    assert "target_weights_normalized" in service_source
    assert "industry_weight_limit" in service_source
    assert "trade_filtered_by_min_amount" in service_source
    assert "min_trade_amount_filtered" in service_source
    assert "account_positions" not in service_source
    assert "account_trades" not in service_source
    assert "recalculate_positions(" not in service_source

    assert 'APIRouter(prefix="/research-portfolios"' in route_source
    assert route_source.count("Depends(current_user)") >= 5
    assert "ResearchPortfolioCreate" in route_source
    assert "ResearchPortfolioUpdate" in route_source
    assert "PositionSuggestionTargetCreate" in route_source
    assert "create_position_suggestion_target_api" in route_source
    assert "ResearchPositionBulkUpsert" in route_source
    assert "AccountSnapshotCreate" in route_source
    assert "delete_research_position_api" in route_source
    assert "archive_research_portfolio_api" in route_source
    assert "backtest_research_portfolio_api" in route_source
    assert "research_portfolio_rebalance_draft_api" in route_source
    assert "research_portfolio_risk_budget_api" in route_source
    assert "share_research_portfolio_api" in route_source
    assert "revoke_research_portfolio_share_api" in route_source
    assert "copy_research_portfolio_api" in route_source
    assert "copy_shared_research_portfolio_api" in route_source
    assert "list_shared_research_portfolios_api" in route_source


# 清预存红车(2026-07-11)退役 test_account002_frontend_is_separate_from_real_account_workspace:
# 后端套件读 web/ 前端源做结构断言(组件名/文案/hook 名)是反模式——FE-REFACTOR 后 5 个旧路径
# 全不存在(web/src 已改 app/features 结构)长期红。前端结构归前端测试体系(Vitest/Ladle/
# Playwright);「研究组合不碰真实账户」的后端语义由本文件 services user-scoped 测与
# research_portfolio 隔离不变式测继续钉。原文见 git 历史。


def test_account002i_risk_policy_uses_factor_budget_and_stress(monkeypatch) -> None:
    monkeypatch.setattr(
        portfolio_risk_service,
        "compute_market_regime",
        lambda: {"market_phase": "weak", "market_label": "弱势"},
    )
    # 清预存红车(2026-07-11)B1 判型=纯逻辑测 mock 漏·补桩留 unit:PM-3b 子项2 给
    # analyze_portfolio_risk_exposure 新增批读径(doc 批读+数据日期+缺仓 refresh 入队三处 DB),
    # 原测只 mock 单股 live 径。桩语义:批读空 map+日期 None → 全持仓走 fall-back 单股 live
    # (compute_factor_snapshot 已 mock)·测试原语义(9 因子纯算)不变。
    monkeypatch.setattr(portfolio_risk_service, "read_latest_factor_snapshot_documents", lambda codes: {})
    monkeypatch.setattr(portfolio_risk_service, "latest_factor_data_date", lambda: None)
    monkeypatch.setattr(portfolio_risk_service, "enqueue_factor_snapshot_refresh", lambda ts_code, target_date: None)

    def fake_factor(ts_code: str, persist: bool = True):  # persist: PM-3b 子项2 fall-back 走 persist=False
        weak = ts_code == "000001.SZ"
        return {
            "composite_score": 38 if weak else 72,
            "composite_direction": "weak" if weak else "strong",
            "summary": {"missing": ["quality"] if weak else []},
            "factors": [
                {"key": "valuation", "score": 30 if weak else 70},
                {"key": "quality", "score": 32 if weak else 68},
                {"key": "growth", "score": 35 if weak else 62},
                {"key": "leverage", "score": 36 if weak else 65},
                {"key": "momentum", "score": 28 if weak else 66},
                {"key": "liquidity", "score": 40 if weak else 70},
                {"key": "event", "score": 30 if weak else 58},
                {"key": "dividend_adjustment", "score": 60},
                {"key": "data_quality", "score": 45 if weak else 80},
            ],
        }

    monkeypatch.setattr(portfolio_risk_service, "compute_factor_snapshot", fake_factor)

    overview = {
        "account_id": 1,
        "scope": "account",
        "total_market_value": 100000.0,
        "current_cash": 10000.0,
        "total_assets": 110000.0,
        "current_cash_ratio": 0.0909,
        "current_equity_ratio": 0.9091,
        "top1_weight": 0.6,
        "top3_weight": 1.0,
        "hhi": 0.52,
        "industry_exposure": [
            {"industry": "银行", "market_value": 60000.0, "weight": 0.6},
            {"industry": "半导体", "market_value": 40000.0, "weight": 0.4},
        ],
        "positions": [
            {"ts_code": "000001.SZ", "stock_name": "弱票", "industry": "银行", "market_value": 60000.0, "weight": 0.6},
            {"ts_code": "000002.SZ", "stock_name": "强票", "industry": "半导体", "market_value": 40000.0, "weight": 0.4},
        ],
    }

    exposure = portfolio_risk_service.analyze_portfolio_risk_exposure(overview=overview)
    suggestions = position_sizing_service.generate_position_suggestions(exposure=exposure, max_drawdown_budget=0.08)

    assert exposure["factor_budget"]["breach_count"] >= 1
    assert exposure["stress_tests"]["worst_case"]["loss_pct_of_assets"] < 0
    assert any(row["type"] == "stress_test" for row in exposure["risk_drivers"])
    assert suggestions["policy"]["factor_budget_breach_count"] >= 1
    assert suggestions["policy"]["worst_stress_loss_pct"] > 0
    assert suggestions["target_equity_exposure"] <= 0.6
    assert any("因子预算" in rule or "压力测试" in rule for rule in suggestions["policy"]["rules"])
