import pytest

from src.services import alert_rule_service
from src.services.ops import decision_journal_service, theme_service


def _deny_account(*, user_id: int, account_id: int):
    raise LookupError("investment account not found")


def test_trade_plan_create_rejects_account_owned_by_another_user(monkeypatch):
    monkeypatch.setattr(
        decision_journal_service,
        "_source_report_for_user",
        lambda user_id, report_id: {"id": report_id, "user_id": user_id, "report_type": "stock_analysis"},
    )
    monkeypatch.setattr(decision_journal_service, "get_stock_name", lambda _ts_code: "Ping An")
    monkeypatch.setattr(
        decision_journal_service,
        "fetch_one_returning",
        lambda *_args, **_kwargs: {"id": 1, "user_id": 1, "account_id": 22},
    )
    monkeypatch.setattr(decision_journal_service, "assert_account_owned", _deny_account, raising=False)

    with pytest.raises(LookupError, match="investment account not found"):
        decision_journal_service.create_trade_plan(
            1,
            {
                "ts_code": "000001.SZ",
                "direction": "BUY",
                "source_report_id": 9,
                "account_id": 22,
                "status": "DRAFT",
            },
        )


def test_alert_rule_create_rejects_account_owned_by_another_user(monkeypatch):
    monkeypatch.setattr(alert_rule_service, "get_stock_name", lambda _ts_code: "Ping An")
    monkeypatch.setattr(
        alert_rule_service,
        "fetch_one_returning",
        lambda *_args, **_kwargs: {"id": 1, "user_id": 1, "account_id": 22, "rule_type": "PRICE_REACH_BUY"},
    )
    monkeypatch.setattr(alert_rule_service, "assert_account_owned", _deny_account, raising=False)

    with pytest.raises(LookupError, match="investment account not found"):
        alert_rule_service.create_alert_rule(
            1,
            {
                "ts_code": "000001.SZ",
                "rule_type": "PRICE_REACH_BUY",
                "account_id": 22,
                "threshold_value": 10,
            },
        )


def test_watchlist_group_create_rejects_account_owned_by_another_user(monkeypatch):
    monkeypatch.setattr(
        theme_service,
        "fetch_one_returning",
        lambda *_args, **_kwargs: {"id": 1, "user_id": 1, "account_id": 22, "name": "Leaked group"},
    )
    monkeypatch.setattr(theme_service, "assert_account_owned", _deny_account, raising=False)

    with pytest.raises(LookupError, match="investment account not found"):
        theme_service.create_watchlist_group(1, {"name": "Leaked group", "account_id": 22})
