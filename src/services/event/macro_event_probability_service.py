from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from src.infrastructure.http_client import get_shared_http_client
from src.infrastructure.postgres import execute, fetch_all


DISCLAIMER = "非投资依据"
POLYMARKET_SOURCE = "polymarket"
POLYMARKET_GAMMA_MARKETS_URL = "https://gamma-api.polymarket.com/markets"
POLYMARKET_TIMEOUT_SECONDS = 12.0
TASK_TYPE = "macro.polymarket_sync"
DEFAULT_CATEGORIES = {
    "fed": "rates",
    "rate": "rates",
    "inflation": "macro",
    "recession": "macro",
    "cpi": "macro",
    "election": "politics",
    "war": "geopolitics",
    "ukraine": "geopolitics",
    "israel": "geopolitics",
    "china": "geopolitics",
    "tariff": "geopolitics",
    "oil": "commodities",
}


def list_event_probabilities(*, category: str | None = None, limit: int = 100) -> dict[str, Any]:
    where = ["source = :source"]
    params: dict[str, Any] = {"source": POLYMARKET_SOURCE, "limit": int(limit)}
    if category:
        where.append("category = :category")
        params["category"] = category.strip().lower()
    rows = fetch_all(
        f"""
        SELECT question, outcome, probability, end_date, fetched_at
        FROM macro_event_probabilities
        WHERE {" AND ".join(where)}
          AND COALESCE(resolved, false) IS FALSE
        ORDER BY fetched_at DESC, probability DESC NULLS LAST, question ASC, outcome ASC
        LIMIT :limit
        """,
        params,
    )
    return {"disclaimer": DISCLAIMER, "rows": [_response_row(row) for row in rows]}


def run_polymarket_sync(*, category: str | None = None, limit: int = 100) -> dict[str, Any]:
    markets = fetch_polymarket_markets(limit=limit)
    rows: list[dict[str, Any]] = []
    category_filter = category.strip().lower() if category else None
    for market in markets:
        normalized_rows = normalize_polymarket_market(market)
        if category_filter:
            normalized_rows = [row for row in normalized_rows if row.get("category") == category_filter]
        rows.extend(normalized_rows)
    upserted = upsert_event_probabilities(rows)  # 治理⑤:单事务批量(原 per-row execute 各开 session=N+1)
    return {
        "source": POLYMARKET_SOURCE,
        "fetched": len(markets),
        "normalized": len(rows),
        "upserted": upserted,
        "disclaimer": DISCLAIMER,
    }


def fetch_polymarket_markets(*, limit: int = 100) -> list[dict[str, Any]]:
    response = get_shared_http_client().request(
        "GET",
        POLYMARKET_GAMMA_MARKETS_URL,
        params={
            "closed": "false",
            "archived": "false",
            "active": "true",
            "limit": int(limit),
            "order": "volume",
            "ascending": "false",
        },
        timeout=POLYMARKET_TIMEOUT_SECONDS,
        retries=2,
    )
    payload = response.json()
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        rows = payload.get("markets") or payload.get("data") or payload.get("results") or []
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def normalize_polymarket_market(market: dict[str, Any]) -> list[dict[str, Any]]:
    slug = str(market.get("slug") or market.get("market_slug") or market.get("conditionId") or "").strip()
    question = str(market.get("question") or market.get("title") or "").strip()
    if not slug or not question:
        return []
    outcomes = _jsonish(market.get("outcomes")) or _jsonish(market.get("outcome")) or []
    prices = (
        _jsonish(market.get("outcomePrices"))
        or _jsonish(market.get("outcome_prices"))
        or _jsonish(market.get("prices"))
        or []
    )
    if not isinstance(outcomes, list):
        outcomes = []
    if not isinstance(prices, list):
        prices = []
    if not outcomes and market.get("tokens"):
        tokens = _jsonish(market.get("tokens"))
        if isinstance(tokens, list):
            outcomes = [token.get("outcome") for token in tokens if isinstance(token, dict)]
            prices = [token.get("price") for token in tokens if isinstance(token, dict)]
    category = _infer_category(market, question)
    end_date = _parse_date(market.get("endDate") or market.get("end_date") or market.get("endDateIso"))
    volume = _decimal(market.get("volume") or market.get("volumeNum") or market.get("liquidity"))
    resolved = bool(market.get("resolved") or market.get("closed"))

    rows: list[dict[str, Any]] = []
    for idx, outcome in enumerate(outcomes):
        outcome_text = str(outcome or "").strip()
        if not outcome_text:
            continue
        probability = _probability(prices[idx] if idx < len(prices) else None)
        rows.append(
            {
                "source": POLYMARKET_SOURCE,
                "market_slug": slug,
                "question": question,
                "category": category,
                "outcome": outcome_text,
                "probability": probability,
                "volume": volume,
                "end_date": end_date,
                "resolved": resolved,
                "raw": market,
            }
        )
    return rows


_UPSERT_EVENT_PROBABILITY_SQL = """
        INSERT INTO macro_event_probabilities (
            source, market_slug, question, category, outcome, probability,
            volume, end_date, resolved, raw, fetched_at, updated_at
        )
        VALUES (
            :source, :market_slug, :question, :category, :outcome, :probability,
            :volume, :end_date, :resolved, CAST(:raw AS json), now(), now()
        )
        ON CONFLICT (source, market_slug, outcome) DO UPDATE SET
            question = EXCLUDED.question,
            category = EXCLUDED.category,
            probability = EXCLUDED.probability,
            volume = EXCLUDED.volume,
            end_date = EXCLUDED.end_date,
            resolved = EXCLUDED.resolved,
            raw = EXCLUDED.raw,
            fetched_at = now(),
            updated_at = now()
"""


def upsert_event_probability(row: dict[str, Any]) -> int:
    return execute(
        _UPSERT_EVENT_PROBABILITY_SQL,
        {
            **row,
            "probability": _decimal(row.get("probability")),
            "volume": _decimal(row.get("volume")),
            "raw": json.dumps(row.get("raw") or {}, ensure_ascii=False),
        },
    )


def upsert_event_probabilities(rows: list[dict[str, Any]]) -> int:
    """治理⑤(2026-07-09):单事务批量 upsert——逐行 SQL/参数与 upsert_event_probability 逐字
    等价,只是 N 次独立 session(N+1 形)收成 1 个 session/事务;~百行量级收益即显。"""
    if not rows:
        return 0
    from sqlalchemy import text as _text

    from src.infrastructure.postgres import session_scope

    count = 0
    with session_scope() as session:
        for row in rows:
            session.execute(
                _text(_UPSERT_EVENT_PROBABILITY_SQL),
                {
                    **row,
                    "probability": _decimal(row.get("probability")),
                    "volume": _decimal(row.get("volume")),
                    "raw": json.dumps(row.get("raw") or {}, ensure_ascii=False),
                },
            )
            count += 1
    return count


def _response_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "question": row.get("question"),
        "outcome": row.get("outcome"),
        "probability": float(row["probability"]) if row.get("probability") is not None else None,
        "end_date": row.get("end_date"),
        "fetched_at": row.get("fetched_at"),
    }


def _jsonish(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return value
    if value in (None, ""):
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return value


def _probability(value: Any) -> Decimal | None:
    result = _decimal(value)
    if result is None:
        return None
    if result < 0:
        return Decimal("0")
    if result > 1:
        return Decimal("1")
    return result.quantize(Decimal("0.00001"))


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    text = str(value)
    if len(text) >= 10:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    for fmt in ("%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _infer_category(market: dict[str, Any], question: str) -> str | None:
    explicit = market.get("category")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    text_parts = [question, str(market.get("description") or "")]
    tags = _jsonish(market.get("tags"))
    if isinstance(tags, list):
        text_parts.extend(str(tag.get("label") or tag.get("name") or tag) for tag in tags)
    text = " ".join(text_parts).lower()
    for keyword, category in DEFAULT_CATEGORIES.items():
        if keyword in text:
            return category
    return "macro"
