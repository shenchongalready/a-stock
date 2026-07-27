from fastapi import APIRouter

from src.api.account_workspace_routes import router as account_workspace_router
from src.api.alert_rule_routes import router as alert_rule_router
from src.api.analytics_routes import router as analytics_router
from src.api.auth_routes import router as auth_router
from src.api.config_routes import router as config_router
from src.api.decision_journal_routes import router as decision_journal_router
from src.api.llm_routes import router as llm_router
from src.api.macro_event_routes import router as macro_event_router
from src.api.management_routes import router as management_router
from src.api.market_routes import router as market_router
from src.api.news_event_routes import router as news_event_router
from src.api.operations_routes import router as operations_router
from src.api.quant_routes import router as quant_router
from src.api.quote_routes import router as quote_router
from src.api.research_data_routes import router as research_data_router
from src.api.research_portfolio_routes import router as research_portfolio_router
from src.api.shadow_routes import router as shadow_router
from src.api.stock_routes import router as stock_router
from src.api.system_routes import router as system_router
from src.api.technical_backtest_routes import router as technical_backtest_router
from src.api.theme_routes import router as theme_router
from src.api.trade_journal_routes import router as trade_journal_router


router = APIRouter()
router.include_router(auth_router)
router.include_router(system_router)
router.include_router(config_router)
router.include_router(decision_journal_router)
router.include_router(alert_rule_router)
router.include_router(account_workspace_router)
router.include_router(analytics_router)
router.include_router(llm_router)
router.include_router(macro_event_router)
router.include_router(management_router)
router.include_router(market_router)
router.include_router(news_event_router)
router.include_router(operations_router)
router.include_router(quant_router)
router.include_router(quote_router)
router.include_router(research_data_router)
router.include_router(research_portfolio_router)
router.include_router(shadow_router)
router.include_router(stock_router)
router.include_router(technical_backtest_router)
router.include_router(theme_router)
router.include_router(trade_journal_router)
