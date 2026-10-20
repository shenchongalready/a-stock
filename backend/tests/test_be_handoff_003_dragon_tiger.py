from __future__ import annotations

from datetime import date

from src.services.market import dragon_tiger_market_service


def test_be_handoff_003_dragon_tiger_filters_by_ts_code_hit(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    def fake_fetch_page(rows_sql, count_sql, params, *, limit, offset, max_limit):
        calls.append(
            {
                "rows_sql": rows_sql,
                "count_sql": count_sql,
                "params": params,
                "limit": limit,
                "offset": offset,
                "max_limit": max_limit,
            }
        )
        return {
            "rows": [
                {
                    "trade_date": date(2026, 6, 1),
                    "ts_code": "000001.SZ",
                    "provider": "eastmoney",
                    "name": "平安银行",
                    "close": 10.5,
                    "pct_chg": 7.1,
                    "net_buy_amt": 88000000,
                    "buy_amt": 120000000,
                    "sell_amt": 32000000,
                    "turnover": 18.5,
                    "reason": "日涨幅偏离值达到7%的前5只证券",
                    "raw": {},
                }
            ],
            "total": 1,
            "limit": 20,
            "offset": 0,
        }

    monkeypatch.setattr(dragon_tiger_market_service, "fetch_page", fake_fetch_page)

    result = dragon_tiger_market_service.fetch_dragon_tiger_by_ts_code(
        ts_code="000001.sz",
        days_back=30,
        limit=20,
        offset=0,
    )

    assert result["ts_code"] == "000001.SZ"
    assert result["total"] == 1
    assert result["limit"] == 20
    assert result["offset"] == 0
    assert result["provider"] == "eastmoney"
    assert result["source"] == "ts_dragon_tiger_details"
    assert result["source_quality"] == "timescale_cache"
    assert result["items"][0]["trade_date"] == "2026-06-01"
    assert result["items"][0]["explanation"] == "日涨幅偏离值达到7%的前5只证券"
    assert calls[0]["params"]["ts_code"] == "000001.SZ"
    assert "ts_code = :ts_code" in calls[0]["rows_sql"]
    assert "LIMIT :limit OFFSET :offset" in calls[0]["rows_sql"]


def test_be_handoff_003_dragon_tiger_filters_by_ts_code_empty(monkeypatch) -> None:
    def fake_fetch_page(rows_sql, count_sql, params, *, limit, offset, max_limit):
        return {"rows": [], "total": 0, "limit": limit, "offset": offset}

    monkeypatch.setattr(dragon_tiger_market_service, "fetch_page", fake_fetch_page)

    result = dragon_tiger_market_service.fetch_dragon_tiger_by_ts_code(
        ts_code="600000.SH",
        days_back=30,
        limit=10,
        offset=5,
    )

    assert result["items"] == []
    assert result["total"] == 0
    assert result["limit"] == 10
    assert result["offset"] == 5
    assert result["trade_date"] is None
    assert result["source_quality"] == "empty_cache"
