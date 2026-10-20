from __future__ import annotations

import json
import os
import subprocess
import sys
from copy import deepcopy
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import research_data_routes
from src.services.providers import eastmoney_capital_layer_service as capital


pytestmark = pytest.mark.unit

_TODAY = date(2026, 7, 21)


def _provider_row(free_date: object, market_cap: object) -> dict:
    return {
        "FREE_DATE": free_date,
        "HOLDER_NAME": f"holder-{free_date}",
        "FREE_MARKET_CAP": market_cap,
    }


def _install_rows(monkeypatch: pytest.MonkeyPatch, rows: list[dict]) -> None:
    monkeypatch.setattr(capital, "_shanghai_today", lambda: _TODAY)
    monkeypatch.setattr(
        capital,
        "_try_datacenter_reports",
        lambda *_args, **_kwargs: (deepcopy(rows), "RPT_LIFT_STAGE", None),
    )


def test_unlock_summary_uses_one_closed_sorted_window_and_preserves_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _provider_row("2026-07-24", 999),
        _provider_row("not-a-date", 888),
        _provider_row("2026-07-23", 30),
        _provider_row(None, 777),
        _provider_row("2026-07-20", 666),
        _provider_row("2026-07-21", 0),
        _provider_row("2026-07-22", 20),
    ]
    _install_rows(monkeypatch, rows)

    result = capital.fetch_unlock_warnings("000001.SZ", days=2)

    assert [item["free_date"] for item in result["items"]] == [
        "2026-07-24",
        "not-a-date",
        "2026-07-23",
        None,
        "2026-07-20",
        "2026-07-21",
        "2026-07-22",
    ]
    assert result["summary"] == {
        "upcoming_count": 3,
        "upcoming_market_cap": 50,
        "next_free_date": "2026-07-21",
    }


@pytest.mark.parametrize("days", [0, -1, -365])
def test_days_zero_and_negative_only_include_shanghai_today(
    monkeypatch: pytest.MonkeyPatch,
    days: int,
) -> None:
    _install_rows(
        monkeypatch,
        [
            _provider_row("2026-07-22", 9),
            _provider_row("2026-07-21", 0),
            _provider_row("2026-07-20", 7),
        ],
    )

    assert capital.fetch_unlock_warnings("000001.SZ", days=days)["summary"] == {
        "upcoming_count": 1,
        "upcoming_market_cap": 0,
        "next_free_date": "2026-07-21",
    }


def test_unlock_empty_or_invalid_dates_stay_honest_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_rows(monkeypatch, [_provider_row("2026-02-30", 1), _provider_row(None, 2)])

    result = capital.fetch_unlock_warnings("000001.SZ", days=365)

    assert result["summary"] == {
        "upcoming_count": 0,
        "upcoming_market_cap": 0,
        "next_free_date": None,
    }
    assert len(result["items"]) == 2


def test_fixed_utc_instant_has_identical_shanghai_window_in_four_process_timezones() -> None:
    script = r'''
import json
import time
from datetime import datetime as RealDateTime, timezone

from src.services.providers import eastmoney_capital_layer_service as service

if hasattr(time, "tzset"):
    time.tzset()

class FixedDateTime(RealDateTime):
    @classmethod
    def now(cls, tz=None):
        fixed = RealDateTime(2026, 7, 20, 16, 30, tzinfo=timezone.utc)
        return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)

service.datetime = FixedDateTime
service._try_datacenter_reports = lambda *_args, **_kwargs: ([
    {"FREE_DATE": "2026-07-20", "FREE_MARKET_CAP": 99},
    {"FREE_DATE": "2026-07-21", "FREE_MARKET_CAP": 0},
    {"FREE_DATE": "2026-07-22", "FREE_MARKET_CAP": 22},
], "RPT_LIFT_STAGE", None)
print(json.dumps(service.fetch_unlock_warnings("000001.SZ", days=0)["summary"], sort_keys=True))
'''
    outputs = []
    for process_tz in ("UTC", "Pacific/Honolulu", "Asia/Tokyo", "America/Los_Angeles"):
        env = os.environ.copy()
        env["TZ"] = process_tz
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=os.getcwd(),
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        outputs.append(json.loads(completed.stdout))

    assert outputs == [
        {"next_free_date": "2026-07-21", "upcoming_count": 1, "upcoming_market_cap": 0}
    ] * 4


def test_capital_snapshot_http_envelope_and_payload_shape_remain_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = {
        "ts_code": "000001.SZ",
        "fetched_at": "2026-07-21T10:00:00",
        "margin_trading": {"items": []},
        "block_trades": {"items": [], "summary": {}},
        "holder_num": {"items": []},
        "dividend_history": {"items": [], "summary": {}},
        "unlock_warnings": {
            "source": "RPT_LIFT_STAGE",
            "items": [],
            "summary": {"upcoming_count": 0, "upcoming_market_cap": 0, "next_free_date": None},
            "error": None,
        },
        "structured_signal": {"signal_count": 0, "risk_count": 0, "confidence": 0.5, "signals": []},
    }
    monkeypatch.setattr(research_data_routes, "fetch_capital_layer_snapshot", lambda _code: deepcopy(snapshot))
    app = FastAPI()
    app.include_router(research_data_routes.router)

    response = TestClient(app).get("/capital/stocks/000001.SZ/snapshot")

    assert response.status_code == 200
    assert response.json() == {"success": True, "message": "ok", "data": snapshot}
