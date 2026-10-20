from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
from src.services.research_portfolio.queries import *  # noqa: F403
from src.services.research_portfolio.mutations import *  # noqa: F403
from src.services.research_portfolio.sharing import *  # noqa: F403
from src.services.research_portfolio.cloning import *  # noqa: F403
from src.services.research_portfolio.comparison import *  # noqa: F403
from src.services.research_portfolio.rebalance import *  # noqa: F403
from src.services.research_portfolio.backtest import *  # noqa: F403
from src.services.research_portfolio.risk import *  # noqa: F403

# shim 块车(2026-07-10):原源码审计注释靶(51 行族)已删——审计测试改读
# facade + services/research_portfolio/*.py 拼接真源。

__all__ = ['_decimal', '_config_decimal', '_json', '_json_default', '_owned_portfolio', '_active_user_by_identifier', '_active_share_for_user', '_share_row', 'list_research_portfolios', 'list_shared_with_me', 'list_portfolio_shares', 'list_research_positions', 'get_research_portfolio', 'create_research_portfolio', 'update_research_portfolio', 'upsert_research_position', 'bulk_upsert_research_positions', 'delete_research_position', 'archive_research_portfolio', 'delete_research_portfolio', 'share_research_portfolio', 'revoke_research_portfolio_share', 'copy_research_portfolio', 'copy_shared_research_portfolio', '_portfolio_for_copy', 'create_snapshot_from_account', 'create_target_from_position_suggestions', 'compare_to_account', 'generate_rebalance_draft', 'backtest_research_portfolio', 'assess_risk_budget', '_research_portfolio_stress_tests', '_research_portfolio_risk_score', '_research_portfolio_risk_level', '_research_stress_row', '_rebalance_action', '_round_lot', '_rebalance_order_note', '_append_limit_violation', '_daily_closes', '_portfolio_equity_curve', '_benchmark_curve', '_equity_summary', '_suggestion_target_weight', '_portfolio_constraints', '_stock_metadata_by_code', '_normalize_target_rows', '_constraint_warnings']
