from __future__ import annotations

import logging
from datetime import date
from typing import Any, Mapping

from src.quant.tca import build_tca_liquidity_snapshot
from src.utils.coercion import to_float
from src.utils.dates import flexible_date_value


logger = logging.getLogger(__name__)


def attach_tca_estimate(optimizer_result: Mapping[str, Any]) -> dict[str, Any]:
    """Add advisory-only TCA estimates to an optimizer result."""

    result = dict(optimizer_result)
    as_of = flexible_date_value(result.get("as_of"))
    target_rows = list(result.get("target_weights") or [])
    if as_of is None or not target_rows:
        result["tca_estimate"] = _insufficient(as_of, "missing_as_of_or_target_weights")
        result["capacity"] = _empty_capacity(as_of, "missing_as_of_or_target_weights")
        return result
    target = _weights(target_rows, "weight")
    previous = _weights(target_rows, "previous_weight")
    aum_info = _aum(result)
    if aum_info is None:
        reason = "AUM 不可得"
        logger.error("portfolio advisory TCA rejected: %s", reason, extra={"as_of": as_of.isoformat()})
        result["tca_estimate"] = _insufficient(as_of, reason)
        result["capacity"] = _empty_capacity(as_of, reason)
        _mark_degraded(result, reason)
        provenance = dict(result.get("provenance") or {})
        provenance["tca"] = {"source": None, "estimate": False, "execution": False, "aum_basis": None, "reason": reason}
        result["provenance"] = provenance
        return result
    aum, aum_basis = aum_info
    try:
        snapshot = build_tca_liquidity_snapshot(
            as_of=as_of,
            target_weights=target,
            previous_weights=previous,
            aum=aum,
            universe=list(target),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("portfolio advisory TCA estimate unavailable", extra={"as_of": as_of.isoformat(), "error": str(exc)[:160]})
        result["tca_estimate"] = _insufficient(as_of, "tca_adapter_unavailable")
        result["capacity"] = _empty_capacity(as_of, "tca_adapter_unavailable")
        return result
    result["tca_estimate"] = _estimate(snapshot, aum_basis=aum_basis)
    result["capacity"] = _capacity(snapshot)
    provenance = dict(result.get("provenance") or {})
    provenance["tca"] = {
        "source": "src.quant.tca.pit.build_tca_liquidity_snapshot",
        "estimate": True,
        "execution": False,
        "aum_basis": aum_basis,
    }
    result["provenance"] = provenance
    return result


def _estimate(snapshot: Mapping[str, Any], *, aum_basis: str) -> dict[str, Any]:
    rows = [dict(row) for row in snapshot.get("rows") or []]
    ok = sum(1 for row in rows if row.get("status") == "ok")
    total_cost = 0.0
    components: dict[str, float] = {}
    for row in rows:
        for name, component in (row.get("components") or {}).items():
            if isinstance(component, Mapping) and component.get("status") == "ok" and "cost" in component:
                cost = float(component.get("cost") or 0.0)
                components[str(name)] = components.get(str(name), 0.0) + cost
                total_cost += cost
    latest_dates = [str((row.get("liquidity") or {}).get("latest_trade_date")) for row in rows if (row.get("liquidity") or {}).get("latest_trade_date")]
    return {
        "status": "ok" if ok == len(rows) and rows else "partial" if rows else "insufficient",
        "estimate": True,
        "confidence": "low",
        "coverage": {"ok": ok, "total": len(rows), "ratio": ok / len(rows) if rows else 0.0},
        "total_cost": total_cost,
        "components": components,
        "rows": rows,
        # 逐标的明细:引擎本就逐标的算(rows),此处透传行级 {ts_code, components}(不改算法、只暴露已有内存行级)。
        "tca": [
            {"ts_code": row.get("ts_code"), "components": row.get("components")}
            for row in rows
        ],
        "freshness": {
            "as_of": snapshot.get("as_of"),
            "latest_trade_date": max(latest_dates) if latest_dates else None,
            "source": "ts_daily_quotes.amount + qfq returns",
        },
        "aum_basis": aum_basis,
    }


def _capacity(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    rows = [dict(row) for row in snapshot.get("rows") or []]
    return {
        "portfolio": snapshot.get("portfolio_capacity") or {},
        "per_asset": [
            {
                "ts_code": row.get("ts_code"),
                "capacity": (row.get("components") or {}).get("capacity"),
                "data_quality": row.get("data_quality"),
            }
            for row in rows
        ],
        "estimate": True,
        "confidence": "low",
    }


def _weights(rows: list[Mapping[str, Any]], key: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        value = to_float(row.get(key))
        if code and value is not None:
            out[code] = float(value)
    return out


def _aum(result: Mapping[str, Any]) -> tuple[float, str] | None:
    for key in ("aum", "portfolio_value", "nav", "capital"):
        value = to_float(result.get(key))
        if value is not None and value > 0:
            return float(value), key
    return None


def _mark_degraded(result: dict[str, Any], reason: str) -> None:
    reasons = [str(item) for item in result.get("degrade_reasons") or []]
    if reason not in reasons:
        reasons.append(reason)
    result["degraded"] = True
    result["degrade_reasons"] = reasons


def _insufficient(as_of: date | None, reason: str) -> dict[str, Any]:
    return {
        "status": "insufficient",
        "estimate": True,
        "confidence": "low",
        "coverage": {"ok": 0, "total": 0, "ratio": 0.0},
        "total_cost": None,
        "components": {},
        "rows": [],
        "freshness": {"as_of": as_of.isoformat() if as_of else None, "latest_trade_date": None, "source": None},
        "reasons": [reason],
    }


def _empty_capacity(as_of: date | None, reason: str) -> dict[str, Any]:
    return {"portfolio": {"status": "insufficient", "reasons": [reason]}, "per_asset": [], "estimate": True, "as_of": as_of.isoformat() if as_of else None}
