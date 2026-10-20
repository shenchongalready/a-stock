"""Multi-factor input layer for stock reports and factor validation.

The service intentionally starts with deterministic, explainable factors from
the local market data store. It gives the LLM a compact factor snapshot, and
gives humans a simple IC / RankIC / group spread validator before any ML layer
is introduced.

CONSOLIDATE T2-SLIMMING GFS-R3:内部 helpers 拆到 `factor_parts/`(common[imports+常量+
store 单例] / primitives[coercion+打分原语] / context[上下文装载+财报指标] / stats[统计原语] /
persistence[行构造+落库] / validation[验证+中性化,双向循环退保单 part],行为逐字等价、零逻辑改),
经 `from ... import *` import-time 再导出(零每调用开销)。

本模块仍**定义** `compute_factor_snapshot`(综合分热路径核心 + patch-seam 锚:`date`/
`_load_stock_context` 经此被 test_factor_governance_001 monkeypatch,走本模块 globals → seam 不破)
+ `backfill_missing_factor_data`(调 compute,搬出会循环 import)。`factor_service.anchors`/`.date`/
`._load_stock_context` 均经 re-export 在本模块可 patch。调用方/测试 import 零改。
"""
from __future__ import annotations

from src.services.factor.factor_parts.common import *  # noqa: F401,F403
from src.services.factor.factor_parts.context_batch import load_stock_contexts_batch  # noqa: F401 - 治理③:facade re-export(文档已宣传该入口·原缺导致 factor_service.load_stock_contexts_batch AttributeError)
from src.services.factor.factor_parts.primitives import *  # noqa: F401,F403
from src.services.factor.factor_parts.context import *  # noqa: F401,F403
from src.services.factor.factor_parts.stats import *  # noqa: F401,F403
from src.services.factor.factor_parts.persistence import *  # noqa: F401,F403
from src.services.factor.factor_parts.validation import *  # noqa: F401,F403

def compute_factor_snapshot(
    ts_code: str,
    *,
    include_external: bool = False,
    persist: bool = True,
    event_global_context: dict[str, Any] | None = None,
    market_regime: dict[str, Any] | None = None,
    stock_context: dict[str, Any] | None = None,
    event_stock_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute a compact multi-factor snapshot for one stock.

    PA-perf ③-1：``market_regime`` 可由批量调用方循环外预取一次传入（regime 按 latest_trade_date 单值、
    全股同），省去 per-stock 调 ``compute_market_regime()``（已 Redis 缓存、但仍 5000 次往返+反序列化）。
    PA-perf ③-2：``stock_context`` 可由批量调用方经 ``load_stock_contexts_batch`` 循环外一次预取传入,
    省去 per-stock ``_load_stock_context`` 的 9 查询 × N(真 587s 根因)。不传 → 走 ``_load_stock_context``
    单股(单股端点/portfolio_risk fall-back 不变;``_load_stock_context`` 仍为 patch-seam)。等价：批量切片
    ctx == 单股 ctx(同 列/order/limit/dedup,Codex 真库差分台终证)。``event_global_context`` 榜样的同构 hoist。
    """
    ctx = stock_context if stock_context is not None else _load_stock_context(ts_code)
    fundamental_as_of = (
        _date_value(ctx.get("_fundamental_as_of_date"))
        or _shanghai_fundamental_date()
    )
    regime = market_regime if market_regime is not None else compute_market_regime()
    factor_weights = regime.get("dynamic_weights") or FACTOR_WEIGHTS
    daily = ctx["daily_basic"]
    financial = ctx["financial"]
    quotes = ctx["quotes"]
    price_adjustment = ctx["price_adjustment"]
    incomes = ctx["incomes"]
    balances = ctx["balances"]
    cashflows = ctx["cashflows"]
    impacts = ctx["recent_impacts"]
    event_loop: dict[str, Any] = {}
    if impacts:
        try:
            # event_stock_stats 保留为显式调用方/兼容测试的可选注入 seam；readiness GET/scan
            # 已改读 factor_snapshot_documents，不经过本实时事件统计路径。不传则维持单股径。
            if event_stock_stats is not None:
                from src.services.event.event_factor_service import event_factor_global_context

                event_loop = {
                    "stock": event_stock_stats,
                    "global": event_global_context if event_global_context is not None else event_factor_global_context(days=365),
                }
            else:
                from src.services.event.event_factor_service import event_factor_context_for_stock

                event_loop = event_factor_context_for_stock(ts_code, days=365, global_context=event_global_context)
        except (ImportError, RuntimeError, ValueError, KeyError, TypeError, SQLAlchemyError):
            event_loop = {}

    close_key = "close_adj" if price_adjustment.get("adjusted") else "close"
    closes = [_to_float(q.get(close_key)) for q in quotes]
    closes = [v for v in closes if v is not None and v > 0]
    latest_close = closes[-1] if closes else None
    ret_20 = _pct_change(latest_close, closes[-21]) if len(closes) >= 21 else None
    ret_60 = _pct_change(latest_close, closes[-61]) if len(closes) >= 61 else None
    high_60 = max(closes[-60:]) if len(closes) >= 2 else None
    drawdown_60 = _pct_change(latest_close, high_60) if high_60 else None
    ma20 = mean(closes[-20:]) if len(closes) >= 20 else None
    ma60 = mean(closes[-60:]) if len(closes) >= 60 else None

    statement = _statement_metrics(financial, incomes, balances, cashflows)
    quality = statement["quality"]
    leverage = statement["leverage"]
    fundamental_diagnostics = statement["diagnostics"]
    growth = _income_growth(incomes)
    academic_scores = compute_academic_fundamental_scores_from_rows(
        ts_code=ts_code,
        as_of_date=fundamental_as_of,
        financial_indicators=[financial] if financial else [],
        income_statements=incomes,
        balance_sheets=balances,
        cashflow_statements=cashflows,
    )
    event_score = anchors.EVENT_NEUTRAL_SCORE
    if impacts:
        weighted = []
        for item in impacts:
            direction = str(item.get("impact_direction") or "").upper()
            conf = _to_float(item.get("final_confidence"))
            if conf is None:
                conf = anchors.EVENT_DEFAULT_CONFIDENCE
            base = (
                anchors.EVENT_POSITIVE_SCORE
                if direction == "POSITIVE"
                else anchors.EVENT_NEGATIVE_SCORE
                if direction == "NEGATIVE"
                else anchors.EVENT_NEUTRAL_SCORE
            )
            weighted.append(base * conf + anchors.EVENT_NEUTRAL_SCORE * (1 - conf))
        event_score = mean(weighted)
        global_highlights = ((event_loop.get("global") or {}).get("highlights") or {})
        loop_score = _to_float(global_highlights.get("fund_flow_avg_score")) or _to_float(global_highlights.get("announcement_win_rate"))
        if loop_score is not None:
            event_score = (
                event_score * anchors.EVENT_DIRECT_WEIGHT
                + min(100.0, loop_score * 100) * anchors.EVENT_LOOP_WEIGHT
            )

    dividend_evidence: dict[str, Any] = {
        "include_external": include_external,
        "price_adjust_mode": price_adjustment.get("mode"),
        "adj_factor_samples": price_adjustment.get("adj_factor_samples"),
        "missing_adj_factor_count": price_adjustment.get("missing_factor_count"),
    }
    dividend_score: float | None = (
        anchors.DIVIDEND_ADJUSTED_SCORE
        if price_adjustment.get("adjusted")
        else anchors.DIVIDEND_UNADJUSTED_SCORE
    )
    dividend_note = (
        "本地已有复权因子；动量、均线和回撤因子按前复权价格序列计算。"
        if price_adjustment.get("adjusted")
        else "本地缺少复权因子；除权除息附近的动量、均线和回撤可能失真。"
    )
    if include_external:
        try:
            from src.services.providers.eastmoney_capital_layer_service import fetch_dividend_history

            dividend = fetch_dividend_history(ts_code)
            summary = dividend.get("summary") or {}
            dividend_evidence = {**dividend_evidence, **summary}
            dividend_score = (
                anchors.DIVIDEND_EXTERNAL_ADJUSTED_SCORE
                if summary.get("cash_dividend_count") and price_adjustment.get("adjusted")
                else dividend_score
            )
            dividend_note = (
                "已拉取东财分红历史，且本地已有复权因子；技术因子已按前复权口径计算。"
                if price_adjustment.get("adjusted")
                else "已拉取东财分红历史，但本地缺少复权因子；需先同步 adj_factor 再校验技术因子。"
            )
        except (ImportError, RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
            dividend_evidence["error"] = str(exc)[:160]
            dividend_score = None

    factors = [
        _factor(
            key="valuation",
            label="估值",
            category="fundamental",
            score=_mean_present(
                [
                    _score_lower_better(
                        _to_float(daily.get("pe_ttm")),
                        best=anchors.VALUATION_PE_TTM.best,
                        worst=anchors.VALUATION_PE_TTM.worst,
                    ),
                    _score_lower_better(
                        _to_float(daily.get("pb")),
                        best=anchors.VALUATION_PB.best,
                        worst=anchors.VALUATION_PB.worst,
                    ),
                    _score_lower_better(
                        _to_float(daily.get("ps_ttm")),
                        best=anchors.VALUATION_PS_TTM.best,
                        worst=anchors.VALUATION_PS_TTM.worst,
                    ),
                ]
            ),
            evidence={"pe_ttm": _round(daily.get("pe_ttm")), "pb": _round(daily.get("pb")), "ps_ttm": _round(daily.get("ps_ttm"))},
            missing_reason="缺少 daily_basic 估值字段",
        ),
        _factor(
            key="quality",
            label="盈利质量",
            category="fundamental",
            score=_mean_present(
                [
                    _score_higher_better(
                        _to_float(quality.get("roe")),
                        best=anchors.QUALITY_ROE.best,
                        worst=anchors.QUALITY_ROE.worst,
                    ),
                    _score_higher_better(
                        _to_float(quality.get("grossprofit_margin")),
                        best=anchors.QUALITY_GROSSPROFIT_MARGIN.best,
                        worst=anchors.QUALITY_GROSSPROFIT_MARGIN.worst,
                    ),
                    _score_higher_better(
                        _to_float(quality.get("netprofit_margin")),
                        best=anchors.QUALITY_NETPROFIT_MARGIN.best,
                        worst=anchors.QUALITY_NETPROFIT_MARGIN.worst,
                    ),
                    _score_higher_better(
                        _to_float(quality.get("ocfps")),
                        best=anchors.QUALITY_OCFPS.best,
                        worst=anchors.QUALITY_OCFPS.worst,
                    ),
                    _score_higher_better(
                        _to_float(quality.get("ocf_to_profit")),
                        best=anchors.QUALITY_OCF_TO_PROFIT.best,
                        worst=anchors.QUALITY_OCF_TO_PROFIT.worst,
                    ),
                    _score_higher_better(
                        _to_float(quality.get("free_cashflow_margin")),
                        best=anchors.QUALITY_FREE_CASHFLOW_MARGIN.best,
                        worst=anchors.QUALITY_FREE_CASHFLOW_MARGIN.worst,
                    ),
                ]
            ),
            evidence={
                "end_date": quality.get("end_date"),
                "annualization_factor": _round(quality.get("annualization_factor")),
                "roe_raw": _round(quality.get("roe_raw")),
                "roe": _round(quality.get("roe")),
                "grossprofit_margin": _round(quality.get("grossprofit_margin")),
                "netprofit_margin": _round(quality.get("netprofit_margin")),
                "ocfps_raw": _round(quality.get("ocfps_raw")),
                "ocfps": _round(quality.get("ocfps")),
                "ocf_to_profit": _round(quality.get("ocf_to_profit")),
                "free_cashflow_margin": _round(quality.get("free_cashflow_margin")),
                "source": quality.get("source"),
                "diagnostics": fundamental_diagnostics.get("quality"),
            },
            confidence=0.75 if financial else 0.55 if (incomes or balances or cashflows) else 0.25,
            missing_reason=(fundamental_diagnostics.get("quality") or {}).get("reason") or "缺少 financial_indicators",
        ),
        _factor(
            key="growth",
            label="成长",
            category="fundamental",
            score=_mean_present(
                [
                    _score_higher_better(
                        growth.get("revenue_yoy"),
                        best=anchors.GROWTH_REVENUE_YOY.best,
                        worst=anchors.GROWTH_REVENUE_YOY.worst,
                    ),
                    _score_higher_better(
                        growth.get("net_profit_yoy"),
                        best=anchors.GROWTH_NET_PROFIT_YOY.best,
                        worst=anchors.GROWTH_NET_PROFIT_YOY.worst,
                    ),
                ]
            ),
            evidence=growth,
            confidence=0.65,
            missing_reason="缺少可同比的 income_statements",
        ),
        _factor(
            key="leverage",
            label="杠杆风险",
            category="risk",
            score=_mean_present(
                [
                    _score_lower_better(
                        _to_float(leverage.get("debt_to_assets")),
                        best=anchors.LEVERAGE_DEBT_TO_ASSETS.best,
                        worst=anchors.LEVERAGE_DEBT_TO_ASSETS.worst,
                    ),
                    _score_higher_better(
                        _to_float(leverage.get("current_ratio")),
                        best=anchors.LEVERAGE_CURRENT_RATIO.best,
                        worst=anchors.LEVERAGE_CURRENT_RATIO.worst,
                    ),
                    _score_higher_better(
                        _to_float(leverage.get("quick_ratio")),
                        best=anchors.LEVERAGE_QUICK_RATIO.best,
                        worst=anchors.LEVERAGE_QUICK_RATIO.worst,
                    ),
                ]
            ),
            evidence={
                "debt_to_assets": _round(leverage.get("debt_to_assets")),
                "current_ratio": _round(leverage.get("current_ratio")),
                "quick_ratio": _round(leverage.get("quick_ratio")),
                "source": leverage.get("source"),
                "diagnostics": fundamental_diagnostics.get("leverage"),
            },
            confidence=0.7 if financial else 0.5 if balances else 0.25,
            missing_reason=(fundamental_diagnostics.get("leverage") or {}).get("reason") or "缺少资产负债类财务指标",
        ),
        _factor(
            key="momentum",
            label="趋势动量",
            category="market",
            score=_mean_present(
                [
                    _score_band(
                        ret_20,
                        low=anchors.MOMENTUM_RET_20D.low,
                        high=anchors.MOMENTUM_RET_20D.high,
                        ideal_low=anchors.MOMENTUM_RET_20D.ideal_low,
                        ideal_high=anchors.MOMENTUM_RET_20D.ideal_high,
                    ),
                    _score_band(
                        ret_60,
                        low=anchors.MOMENTUM_RET_60D.low,
                        high=anchors.MOMENTUM_RET_60D.high,
                        ideal_low=anchors.MOMENTUM_RET_60D.ideal_low,
                        ideal_high=anchors.MOMENTUM_RET_60D.ideal_high,
                    ),
                    _score_higher_better(
                        _pct_change(latest_close, ma20),
                        best=anchors.MOMENTUM_CLOSE_TO_MA20.best,
                        worst=anchors.MOMENTUM_CLOSE_TO_MA20.worst,
                    ),
                    _score_higher_better(
                        _pct_change(ma20, ma60),
                        best=anchors.MOMENTUM_MA20_TO_MA60.best,
                        worst=anchors.MOMENTUM_MA20_TO_MA60.worst,
                    ),
                    _score_higher_better(
                        drawdown_60,
                        best=anchors.MOMENTUM_DRAWDOWN_60D.best,
                        worst=anchors.MOMENTUM_DRAWDOWN_60D.worst,
                    ),
                ]
            ),
            evidence={
                "ret_20d_pct": _round(ret_20),
                "ret_60d_pct": _round(ret_60),
                "drawdown_60d_pct": _round(drawdown_60),
                "price_adjust_mode": price_adjustment.get("mode"),
            },
            confidence=0.8 if len(closes) >= 60 else 0.45,
            missing_reason="缺少足够 daily_quotes",
        ),
        _factor(
            key="liquidity",
            label="流动性",
            category="market",
            score=_mean_present(
                [
                    _score_band(
                        _to_float(daily.get("turnover_rate")),
                        low=anchors.LIQUIDITY_TURNOVER_RATE.low,
                        high=anchors.LIQUIDITY_TURNOVER_RATE.high,
                        ideal_low=anchors.LIQUIDITY_TURNOVER_RATE.ideal_low,
                        ideal_high=anchors.LIQUIDITY_TURNOVER_RATE.ideal_high,
                    ),
                    _score_band(
                        _to_float(daily.get("volume_ratio")),
                        low=anchors.LIQUIDITY_VOLUME_RATIO.low,
                        high=anchors.LIQUIDITY_VOLUME_RATIO.high,
                        ideal_low=anchors.LIQUIDITY_VOLUME_RATIO.ideal_low,
                        ideal_high=anchors.LIQUIDITY_VOLUME_RATIO.ideal_high,
                    ),
                ]
            ),
            evidence={"turnover_rate": _round(daily.get("turnover_rate")), "volume_ratio": _round(daily.get("volume_ratio"))},
            confidence=0.7 if daily else 0.3,
            missing_reason="缺少 daily_basic 换手/量比",
        ),
        _factor(
            key="event",
            label="事件催化",
            category="event",
            score=event_score,
            evidence={
                "recent_event_count": len(impacts),
                "top_events": impacts[:3],
                "event_factor_loop": {
                    "stock_samples": ((event_loop.get("stock") or {}).get("samples")),
                    "stock_highlights": ((event_loop.get("stock") or {}).get("highlights")),
                    "global_highlights": ((event_loop.get("global") or {}).get("highlights")),
                    "global_top_event_types": ((event_loop.get("global") or {}).get("top_event_types") or [])[:5],
                },
            },
            confidence=0.75 if impacts else 0.35,
            note="按近 14 天事件影响方向和置信度聚合，并附带事件类型/来源市场验证统计供 LLM 判断历史有效性。",
        ),
        _factor(
            key="dividend_adjustment",
            label="分红除权",
            category="risk",
            score=dividend_score,
            evidence=dividend_evidence,
            confidence=0.55 if include_external else 0.35,
            missing_reason="外部分红数据不可用" if dividend_score is None else None,
            note=dividend_note,
        ),
    ]

    data_age = {
        "daily_basic_days": _days_old(daily.get("trade_date")),
        "daily_quotes_days": _days_old((quotes[-1] or {}).get("trade_date") if quotes else None),
        "financial_days": _days_old(financial.get("end_date")),
        "income_days": _days_old((incomes[0] or {}).get("end_date") if incomes else None),
        "balance_days": _days_old((balances[0] or {}).get("end_date") if balances else None),
        "cashflow_days": _days_old((cashflows[0] or {}).get("end_date") if cashflows else None),
    }
    missing_count = sum(1 for f in factors if f.get("score") is None)
    data_quality_score = _clamp(
        anchors.DATA_QUALITY_BASE_SCORE
        - missing_count * anchors.DATA_QUALITY_MISSING_PENALTY
        - sum(
            anchors.DATA_QUALITY_STALE_PENALTY
            for v in data_age.values()
            if v is not None and v > anchors.DATA_QUALITY_STALE_DAYS
        )
    )
    factors.append(
        _factor(
            key="data_quality",
            label="数据质量",
            category="data",
            score=data_quality_score,
            evidence={
                "data_age": data_age,
                "adj_factor_samples": price_adjustment.get("adj_factor_samples"),
                "missing_factor_count": missing_count,
            },
            confidence=0.9,
        )
    )
    for factor in factors:
        predictive_evidence = factor_science_predictive_evidence_for_factor(str(factor.get("key") or ""))
        if predictive_evidence is not None:
            factor["predictive_evidence"] = predictive_evidence

    composite_stats = _composite_from_factors(factors, factor_weights)
    composite = _to_float(composite_stats.get("score"))
    composite_coverage = _to_float(composite_stats.get("coverage"))

    top_positive = sorted([f for f in factors if _to_float(f.get("score")) is not None], key=lambda f: f["score"], reverse=True)[:3]
    top_negative = sorted([f for f in factors if _to_float(f.get("score")) is not None], key=lambda f: f["score"])[:3]
    missing = [f["key"] for f in factors if f.get("score") is None]
    missing_diagnostics = {
        str(f.get("key")): {
            "label": f.get("label"),
            "reason": f.get("missing_reason"),
            "evidence": f.get("evidence"),
            "actions": MISSING_FACTOR_ACTIONS.get(str(f.get("key")), {}).get("actions", []),
            "tables": MISSING_FACTOR_ACTIONS.get(str(f.get("key")), {}).get("tables", []),
        }
        for f in factors
        if f.get("score") is None
    }
    result = {
        "ts_code": ts_code,
        "name": ctx["basic"].get("name"),
        "industry": ctx["basic"].get("industry"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "factor_date": regime.get("latest_trade_date") or str((quotes[-1] or {}).get("trade_date") or "")[:10] or None,
        "composite_score": round(composite, 2) if composite is not None else None,
        "composite_direction": _direction(composite),
        "composite_coverage": round(composite_coverage, 4) if composite_coverage is not None else None,
        "weights": factor_weights,
        "base_weights": FACTOR_WEIGHTS,
        "factor_predictive_evidence": factor_science_predictive_evidence_payload(),
        "market_regime": {
            "market_phase": regime.get("market_phase"),
            "market_label": regime.get("market_label"),
            "style_tilts": regime.get("style_tilts"),
            "latest_trade_date": regime.get("latest_trade_date"),
            "adjustment_reasons": regime.get("adjustment_reasons"),
        },
        "factors": factors,
        "academic_fundamental_scores": academic_scores,
        "risk_signals": academic_scores.get("risk_signals") or [],
        "summary": {
            "top_positive": [{"key": f["key"], "label": f["label"], "score": f["score"]} for f in top_positive],
            "top_negative": [{"key": f["key"], "label": f["label"], "score": f["score"]} for f in top_negative],
            "missing": missing,
            "missing_actions": _missing_actions(missing),
            "missing_diagnostics": missing_diagnostics,
            "composite_coverage": round(composite_coverage, 4) if composite_coverage is not None else None,
            "composite_missing_weight": round(_to_float(composite_stats.get("missing_weight")) or 0.0, 6),
            "composite_neutral_score": anchors.MISSING_FACTOR_NEUTRAL_SCORE,
            "composite_method": "missing_factors_counted_as_neutral_score",
            "risk_signals": academic_scores.get("risk_signals") or [],
        },
    }
    try:
        tradable = tradable_snapshot(ts_code, as_of_date=_date_value(result.get("factor_date")))
    except (RuntimeError, SQLAlchemyError, ValueError, TypeError):
        tradable = {"ts_code": ts_code, "is_tradable": None, "can_enter": None, "can_exit": None, "reasons": ["tradable_check_unavailable"]}
    result["tradable_universe"] = tradable
    result["summary"]["tradable_universe"] = tradable
    result["timescale_synced"] = _persist_factor_snapshot(result) if persist else 0
    return result



def backfill_missing_factor_data(ts_code: str, *, years: int = 4) -> dict[str, Any]:
    """Sync source tables required by missing factors, then recompute snapshot."""
    years = max(1, min(int(years or 4), 10))
    today = date.today()
    try:
        start = today.replace(year=today.year - years)
    except ValueError:
        start = today.replace(month=2, day=28, year=today.year - years)

    before = compute_factor_snapshot(ts_code)
    missing = list((before.get("summary") or {}).get("missing") or [])
    actions: list[dict[str, Any]] = []

    def run(action: str, fn) -> None:
        if any(item.get("action") == action for item in actions):
            return
        try:
            result = fn(ts_code=ts_code, start_date=start, end_date=today)
            actions.append({"action": action, "ok": True, "result": result})
        except (RuntimeError, ValueError, LookupError, OSError, SQLAlchemyError) as exc:
            actions.append({"action": action, "ok": False, "error": str(exc)[:300]})

    from src.services.fundamental.fundamental_service import (
        sync_balance_sheet,
        sync_cashflow,
        sync_income,
    )
    from src.services.market.market_data_service import (
        sync_adj_factor,
        sync_daily_basic,
        sync_daily_quotes,
        sync_financial_indicator,
    )

    action_map = {
        "sync_financial_indicator": sync_financial_indicator,
        "sync_cashflow": sync_cashflow,
        "sync_income": sync_income,
        "sync_balance_sheet": sync_balance_sheet,
        "sync_daily_quotes": sync_daily_quotes,
        "sync_adj_factor": sync_adj_factor,
        "sync_daily_basic": sync_daily_basic,
    }
    for item in _missing_actions(missing):
        for action in item.get("actions") or []:
            fn = action_map.get(str(action))
            if fn is not None:
                run(str(action), fn)

    after = compute_factor_snapshot(ts_code)
    return {
        "ts_code": ts_code,
        "years": years,
        "start_date": start.isoformat(),
        "end_date": today.isoformat(),
        "missing_before": missing,
        "missing_after": (after.get("summary") or {}).get("missing") or [],
        "planned_actions": _missing_actions(missing),
        "actions": actions,
        "snapshot": after,
    }

def _days_old(value: Any) -> int | None:
    if not value:
        return None
    try:
        d = date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None
    return (date.today() - d).days
