"""阶段11：数据增强、风险评分与组合分析。

完全基于已经入库的 daily_quotes / daily_basic / financial_indicators / positions / trades 等表，
不引入任何新依赖。所有指标都是确定性计算，便于在 LLM 报告之外做客观风险评分与组合归因。
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import mean
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from src.config import scoring_constants as scoring
from src.repositories.fundamental_store import FundamentalStore
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.market.market_data_service import list_daily_basic
from src.services.stock.stock_metadata_service import get_stock_metadata
from src.utils.coercion import to_float as _to_float
from src.utils.dates import flexible_date_value

_TIMESCALE_STORE = TimescaleHistoricalStore()
_FUNDAMENTAL_STORE = FundamentalStore()

# --------------------------------- utils -------------------------------------

def _percentile_rank(values: list[float], target: float) -> float | None:
    """计算 target 在 values 中的分位（0~1）。values 不要求排序。"""
    cleaned = [v for v in values if v is not None]
    if not cleaned:
        return None
    less_or_eq = sum(1 for v in cleaned if v <= target)
    return less_or_eq / len(cleaned)

# --------------------------------- 财务趋势分析 ------------------------------

FINANCIAL_TREND_FIELDS = (
    "roe",
    "grossprofit_margin",
    "netprofit_margin",
    "debt_to_assets",
    "current_ratio",
    "quick_ratio",
    "eps",
    "bps",
    "ocfps",
)

# VAL-04(修复车G ①·案A·裁定):YTD 累计口径字段(含 margin 类·裁定归累计型)——趋势判定走
# 同期比;其余(debt_to_assets/current_ratio/quick_ratio/bps)为时点/比率型,首尾比合法。
CUMULATIVE_TREND_FIELDS = frozenset({"roe", "grossprofit_margin", "netprofit_margin", "eps", "ocfps"})

def analyze_financial_trends(ts_code: str, periods: int = 8) -> dict[str, Any]:
    """对一只股票的近 N 期财务指标做趋势分析。"""
    rows = [
        {field: row.get(field) for field in ("end_date", *FINANCIAL_TREND_FIELDS)}
        for row in _FUNDAMENTAL_STORE.list_financial_indicators(ts_code=ts_code, limit=periods)
    ]
    rows = list(reversed(rows))  # 时间正序
    if not rows:
        return {"ts_code": ts_code, "periods": 0, "trends": {}, "series": []}

    # ②(前移):end_date 索引供 yoy 段与累计型趋势判定共用(同月日=同季对齐)。
    by_end_date: dict[str, dict[str, float | None]] = {}
    for r in rows:
        ed = flexible_date_value(r.get("end_date"))
        if ed is not None:
            by_end_date[ed.isoformat()] = {f: _to_float(r.get(f)) for f in FINANCIAL_TREND_FIELDS}

    series: list[dict[str, Any]] = []
    trends: dict[str, dict[str, Any]] = {}
    for field in FINANCIAL_TREND_FIELDS:
        values = [_to_float(r.get(field)) for r in rows]
        clean = [(r.get("end_date"), v) for r, v in zip(rows, values) if v is not None]
        if not clean:
            trends[field] = {"latest": None, "average": None, "direction": "UNKNOWN", "improving": None}
            continue
        only_values = [v for _, v in clean]
        latest = only_values[-1]
        average = mean(only_values)
        direction = "FLAT"
        improving: bool | None = None
        # VAL-04(公式科学性维修复车G ①·案A·2026-07-11):趋势基数按字段分型——
        # 累计型(roe/margin/eps/ocfps 为 YTD 累计口径)跨季直比是季节伪信号(Q1 累计 vs 年报
        # 累计几乎必然 DOWN·馈入风险评分 ANALYTICS_ROE_DOWNTREND_DELTA),改「最新期 vs 去年
        # 同期」(复用 yoy 同月日索引·零年化臆造);时点/比率型首尾比原样(跨季直比本合法)。
        # 同比基数缺(上市不满一年/窗口不足)→ UNKNOWN/None 诚实缺失。
        base_value: float | None = None
        if field in CUMULATIVE_TREND_FIELDS:
            latest_ed = flexible_date_value(clean[-1][0])
            prior_row = by_end_date.get(latest_ed.replace(year=latest_ed.year - 1).isoformat()) if latest_ed is not None else None
            base_value = prior_row.get(field) if prior_row else None
            if base_value is None:
                direction = "UNKNOWN"
        elif len(only_values) >= 2:
            base_value = only_values[0]
        if base_value is not None:
            diff = latest - base_value
            if abs(diff) < (
                abs(base_value) * scoring.ANALYTICS_TREND_FLAT_RELATIVE_THRESHOLD
                + scoring.ANALYTICS_TREND_FLAT_EPSILON
            ):
                direction = "FLAT"
            elif diff > 0:
                direction = "UP"
            else:
                direction = "DOWN"
            # debt_to_assets 越低越好，其它越高越好
            if field == "debt_to_assets":
                improving = latest < base_value
            else:
                improving = latest > base_value
        trends[field] = {
            "latest": latest,
            "average": average,
            "direction": direction,
            "improving": improving,
            "first": only_values[0],
            "last": latest,
            "trend_basis": "yoy_aligned" if field in CUMULATIVE_TREND_FIELDS else "first_last",
        }

    # ② yoy:本期 vs 去年同季度(end_date 年-1、同月日)同比%。基数 ≤0 或缺 → None(诚实,不算爆炸值/误导符号)。
    for r in rows:
        cur = {f: _to_float(r.get(f)) for f in FINANCIAL_TREND_FIELDS}
        ed = flexible_date_value(r.get("end_date"))
        prior = by_end_date.get(ed.replace(year=ed.year - 1).isoformat()) if ed is not None else None
        yoy: dict[str, float | None] = {}
        for f in FINANCIAL_TREND_FIELDS:
            base = prior.get(f) if prior else None
            now = cur.get(f)
            yoy[f] = round((now - base) / base * 100, 2) if (now is not None and base is not None and base > 0) else None
        series.append({"end_date": r["end_date"], **cur, "yoy": yoy})

    return {
        "ts_code": ts_code,
        "periods": len(rows),
        "trends": trends,
        "series": series,
    }

# --------------------------------- 估值分位 ----------------------------------

def analyze_valuation_percentile(ts_code: str, window_days: int = 365 * 3) -> dict[str, Any]:
    """估值分位：用近 N 天的 daily_basic 估算 PE_TTM / PB / PS_TTM / DV_TTM 的当前分位。

    VALUATION-CHUNK-PRUNING ③(2026-07-16):短 Redis 缓存(120s·键含 ts_code+window)——
    页面同时调 risk-score(内部算同一分位)与 valuation-percentile 端点=同基础结果被扫两遍;
    缓存让两读侧共享一份(口径零变·契约零变·无 Redis 时 get_or_set_json 透传直算)。"""
    from src.infrastructure.cache import cache_key, get_or_set_json

    return get_or_set_json(
        cache_key("valuation_percentile", ts_code.upper(), str(int(window_days))),
        lambda: _analyze_valuation_percentile_uncached(ts_code, window_days),
        ttl_seconds=120,
    )


def _analyze_valuation_percentile_uncached(ts_code: str, window_days: int = 365 * 3) -> dict[str, Any]:
    rows = list_daily_basic(ts_code, limit=window_days)
    if not rows:
        return {"ts_code": ts_code, "samples": 0, "percentiles": {}}

    latest = rows[0]
    metrics = ["pe_ttm", "pb", "ps_ttm", "dv_ttm"]
    percentiles: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        all_values = [_to_float(r.get(metric)) for r in rows]
        current = _to_float(latest.get(metric))
        if current is None:
            percentiles[metric] = {"current": None, "percentile": None, "min": None, "max": None, "median": None}
            continue
        clean = [v for v in all_values if v is not None]
        if not clean:
            percentiles[metric] = {"current": current, "percentile": None, "min": None, "max": None, "median": None}
            continue
        sorted_values = sorted(clean)
        median = sorted_values[len(sorted_values) // 2]
        percentile = _percentile_rank(clean, current)
        percentiles[metric] = {
            "current": current,
            "percentile": percentile,
            "min": sorted_values[0],
            "max": sorted_values[-1],
            "median": median,
            "samples": len(clean),
        }

    return {
        "ts_code": ts_code,
        "window_days": window_days,
        "samples": len(rows),
        "latest_trade_date": latest.get("trade_date"),
        "percentiles": percentiles,
    }


def portfolio_valuation_percentile(user_id: int, account_id: int | None = None, *, window_days: int = 365 * 3) -> dict[str, Any]:
    """组合估值分位 = Σ权重×个股估值分位(pe_ttm/pb/ps_ttm/dv_ttm、当前 vs 近 N 期分布)。

    **禁 per-股 N+1**:一次批量拉全持仓近 N 期 daily_basic(daily_basic_history_for_codes、ts_code=ANY),
    Python 分组算各股分位再按市值权重聚合。缺数据股剔除 + **权重重归一**(组合分位只对有数据股归一、不被缺数据低估),
    coverage 诚实标计入市值占比(让前端知道分位基于 X% 市值)。
    """
    from src.services.account.account_workspace_service import account_analysis_overview  # 局部 import 防循环依赖

    analysis = account_analysis_overview(user_id, account_id, realtime=False)
    weights: dict[str, float] = {}
    for entry in analysis.get("positions") or []:
        code = str(entry.get("ts_code") or "").upper()
        weight = _to_float(entry.get("weight"))
        if code and weight is not None and weight > 0:
            weights[code] = weights.get(code, 0.0) + weight
    if not weights:
        return {"account_id": account_id, "window_days": window_days, "holdings": 0,
                "covered_holdings": 0, "coverage": 0.0, "portfolio_percentiles": {}, "coverage_by_metric": {}}

    start_date = (date.today() - timedelta(days=window_days)).isoformat()
    history = _TIMESCALE_STORE.daily_basic_history_for_codes(ts_codes=sorted(weights), start_date=start_date)
    by_code: dict[str, list[dict[str, Any]]] = {}
    for row in history:
        by_code.setdefault(str(row.get("ts_code") or "").upper(), []).append(row)

    metrics = ["pe_ttm", "pb", "ps_ttm", "dv_ttm"]
    stock_pct: dict[str, dict[str, float | None]] = {}
    for code, code_rows in by_code.items():
        latest = code_rows[0]  # 查询 ORDER BY trade_date DESC → 首行为最新期(current)
        pcts: dict[str, float | None] = {}
        for metric in metrics:
            values = [v for v in (_to_float(r.get(metric)) for r in code_rows) if v is not None]
            current = _to_float(latest.get(metric))
            pcts[metric] = _percentile_rank(values, current) if (values and current is not None) else None
        stock_pct[code] = pcts

    total_weight = sum(weights.values())
    portfolio: dict[str, float | None] = {}
    coverage_by_metric: dict[str, float] = {}
    for metric in metrics:
        weighted_sum = 0.0
        covered_weight = 0.0
        for code, weight in weights.items():
            pct = stock_pct.get(code, {}).get(metric)
            if pct is not None:
                weighted_sum += weight * pct
                covered_weight += weight
        portfolio[metric] = round(weighted_sum / covered_weight, 4) if covered_weight > 0 else None  # 只对有数据股重归一
        coverage_by_metric[metric] = round(covered_weight / total_weight, 4) if total_weight else 0.0

    covered_codes = {code for code in weights if code in by_code}
    covered_weight_total = sum(weights[code] for code in covered_codes)
    return {
        "account_id": account_id,
        "window_days": window_days,
        "holdings": len(weights),
        "covered_holdings": len(covered_codes),
        "coverage": round(covered_weight_total / total_weight, 4) if total_weight else 0.0,  # 计入市值/总市值
        "portfolio_percentiles": portfolio,
        "coverage_by_metric": coverage_by_metric,
    }

# --------------------------------- 行业对比 ----------------------------------

def analyze_industry_comparison(ts_code: str, top: int = 10) -> dict[str, Any]:
    basic = get_stock_metadata(ts_code)
    peers: list[dict[str, Any]] = []
    target_rows = list_daily_basic(ts_code, limit=1)
    target_basic = target_rows[0] if target_rows else {}
    if basic is None or not basic.get("industry"):
        return {"ts_code": ts_code, "industry": None, "peers": [], "comparison": {}}
    industry = basic["industry"]
    try:
        peers = _TIMESCALE_STORE.daily_basic_peers_by_industry(industry=str(industry), limit=top)
    except (RuntimeError, SQLAlchemyError, ValueError):
        peers = []

    metrics = ["pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv"]
    comparison: dict[str, Any] = {}
    for metric in metrics:
        values = [_to_float(p.get(metric)) for p in peers if _to_float(p.get(metric)) is not None]
        target_value = _to_float(target_basic.get(metric))
        if not values or target_value is None:
            comparison[metric] = {"target": target_value, "industry_avg": None, "industry_median": None, "rank_pct": None}
            continue
        sorted_values = sorted(values)
        comparison[metric] = {
            "target": target_value,
            "industry_avg": mean(values),
            "industry_median": sorted_values[len(sorted_values) // 2],
            "rank_pct": _percentile_rank(values, target_value),
            "samples": len(values),
        }

    return {
        "ts_code": ts_code,
        "name": basic.get("name"),
        "industry": industry,
        "peers": peers,
        "comparison": comparison,
    }

# --------------------------------- 风险评分 ----------------------------------

def calculate_stock_risk_score(ts_code: str) -> dict[str, Any]:
    """0 ~ 100 的综合风险评分，分数越低越安全。"""
    trends = analyze_financial_trends(ts_code)
    valuation = analyze_valuation_percentile(ts_code)
    score = 0.0
    breakdown: list[dict[str, Any]] = []

    # 1) 财务质量（最高 50 分）
    t = trends.get("trends") or {}
    roe = (t.get("roe") or {}).get("latest")
    debt = (t.get("debt_to_assets") or {}).get("latest")
    netprofit_margin = (t.get("netprofit_margin") or {}).get("latest")
    grossprofit_margin = (t.get("grossprofit_margin") or {}).get("latest")
    roe_trend_up = (t.get("roe") or {}).get("improving")

    if roe is not None:
        if roe < scoring.ANALYTICS_ROE_HIGH_RISK_CUTOFF:
            score += scoring.ANALYTICS_ROE_HIGH_RISK_DELTA
            breakdown.append({"factor": "roe<5", "delta": scoring.ANALYTICS_ROE_HIGH_RISK_DELTA})
        elif roe < scoring.ANALYTICS_ROE_MEDIUM_RISK_CUTOFF:
            score += scoring.ANALYTICS_ROE_MEDIUM_RISK_DELTA
            breakdown.append({"factor": "roe<10", "delta": scoring.ANALYTICS_ROE_MEDIUM_RISK_DELTA})
    else:
        score += scoring.ANALYTICS_ROE_MISSING_DELTA
        breakdown.append({"factor": "roe missing", "delta": scoring.ANALYTICS_ROE_MISSING_DELTA})
    if debt is not None and debt > scoring.ANALYTICS_DEBT_RISK_CUTOFF:
        score += scoring.ANALYTICS_DEBT_RISK_DELTA
        breakdown.append({"factor": "debt_to_assets>70", "delta": scoring.ANALYTICS_DEBT_RISK_DELTA})
    if netprofit_margin is not None and netprofit_margin < scoring.ANALYTICS_NET_MARGIN_RISK_CUTOFF:
        score += scoring.ANALYTICS_NET_MARGIN_RISK_DELTA
        breakdown.append({"factor": "netprofit_margin<0", "delta": scoring.ANALYTICS_NET_MARGIN_RISK_DELTA})
    if grossprofit_margin is not None and grossprofit_margin < scoring.ANALYTICS_GROSS_MARGIN_RISK_CUTOFF:
        score += scoring.ANALYTICS_GROSS_MARGIN_RISK_DELTA
        breakdown.append({"factor": "grossprofit_margin<10", "delta": scoring.ANALYTICS_GROSS_MARGIN_RISK_DELTA})
    if roe_trend_up is False:
        score += scoring.ANALYTICS_ROE_DOWNTREND_DELTA
        breakdown.append({"factor": "roe下行", "delta": scoring.ANALYTICS_ROE_DOWNTREND_DELTA})

    # 2) 估值分位（最高 30 分）
    pct = (valuation.get("percentiles") or {})
    pe_pct = (pct.get("pe_ttm") or {}).get("percentile")
    pb_pct = (pct.get("pb") or {}).get("percentile")
    if pe_pct is not None:
        if pe_pct > scoring.ANALYTICS_PE_HIGH_PERCENTILE:
            score += scoring.ANALYTICS_PE_HIGH_DELTA
            breakdown.append({"factor": "PE 分位 >90%", "delta": scoring.ANALYTICS_PE_HIGH_DELTA})
        elif pe_pct > scoring.ANALYTICS_PE_MEDIUM_PERCENTILE:
            score += scoring.ANALYTICS_PE_MEDIUM_DELTA
            breakdown.append({"factor": "PE 分位 >75%", "delta": scoring.ANALYTICS_PE_MEDIUM_DELTA})
    if pb_pct is not None:
        if pb_pct > scoring.ANALYTICS_PB_HIGH_PERCENTILE:
            score += scoring.ANALYTICS_PB_HIGH_DELTA
            breakdown.append({"factor": "PB 分位 >90%", "delta": scoring.ANALYTICS_PB_HIGH_DELTA})
        elif pb_pct > scoring.ANALYTICS_PB_MEDIUM_PERCENTILE:
            score += scoring.ANALYTICS_PB_MEDIUM_DELTA
            breakdown.append({"factor": "PB 分位 >75%", "delta": scoring.ANALYTICS_PB_MEDIUM_DELTA})

    # 3) 数据完整性（最高 20 分）
    if trends.get("periods", 0) == 0:
        score += scoring.ANALYTICS_MISSING_FINANCIAL_DELTA
        breakdown.append({"factor": "缺少财务数据", "delta": scoring.ANALYTICS_MISSING_FINANCIAL_DELTA})
    if valuation.get("samples", 0) == 0:
        score += scoring.ANALYTICS_MISSING_VALUATION_DELTA
        breakdown.append({"factor": "缺少估值数据", "delta": scoring.ANALYTICS_MISSING_VALUATION_DELTA})

    score = min(score, scoring.ANALYTICS_MAX_RISK_SCORE)
    grade = (
        "LOW"
        if score < scoring.ANALYTICS_GRADE_LOW_CUTOFF
        else "MEDIUM"
        if score < scoring.ANALYTICS_GRADE_MEDIUM_CUTOFF
        else "HIGH"
        if score < scoring.ANALYTICS_GRADE_HIGH_CUTOFF
        else "CRITICAL"
    )

    return {
        "ts_code": ts_code,
        "score": round(score, 2),
        "grade": grade,
        "breakdown": breakdown,
        "input": {
            "trends_summary": {k: v.get("latest") for k, v in t.items()},
            "valuation_percentiles": {k: v.get("percentile") for k, v in pct.items()},
        },
    }

# --------------------------------- 账户组合分析 -----------------------------

