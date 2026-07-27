"""涨跌停板档位兜底层(board-tier fallback)· 单位 = **小数(fraction、非百分点)**。

**权威判据是真实涨跌停价** `ts_daily_limits.up_limit/down_limit`(已编码板块/ST/取整/新股豁免):
有 limit 行时一律 `close >= up_limit` / `close <= down_limit`。本 helper **只在无 limit 行时按板档兜底**,
用名义板档 × 命中容差判涨跌停。ST 优先(名称含 ST 的股不论板块均 5%)。

板档(小数):
- 主板/中小板 10%(默认)
- 科创板 688 / 创业板 300·301 → 20%
- 北交所 8/4 开头 → 30%
- ST/*ST → 5%(ST 优先)

命中容差 `_LIMIT_HIT_FACTOR=0.98`:涨跌停价按 pre_close×(1±板档) 取整到分,实际涨跌幅略低于名义板档;
`0.10×0.98=0.098` 恰为旧 `TRADABLE_LIMIT_PCT`/回测 `9.8%` 阈值,主板行为等价。
"""
from __future__ import annotations

LIMIT_PCT_DEFAULT = 0.10  # 主板/中小板
_STAR_GEM = 0.20  # 科创板 688 / 创业板 300·301
_BSE = 0.30  # 北交所 8/4 开头
_ST = 0.05  # ST/*ST(名称含 ST)—— ST 优先
_LIMIT_HIT_FACTOR = 0.98  # 命中容差:取整后实际涨跌幅略低于名义板档(0.10×0.98=0.098=旧阈值)

_STAR_GEM_PREFIXES = ("300", "301", "688")
_BSE_PREFIXES = ("4", "8", "920")  # 北交所:老 4/8 开头 + 新主板码 920xxx


def _is_st(name: str | None) -> bool:
    return "ST" in str(name or "").upper()


def limit_pct_for(ts_code: str, name: str | None = None) -> float:
    """某股名义涨跌停板档(小数)。ST 优先 → 5%;否则按代码前缀分板。"""
    if _is_st(name):
        return _ST
    code = str(ts_code or "").strip().upper().split(".")[0]
    if code.startswith(_STAR_GEM_PREFIXES):
        return _STAR_GEM
    if code.startswith(_BSE_PREFIXES):
        return _BSE
    return LIMIT_PCT_DEFAULT


def limit_hit_threshold_frac(ts_code: str, name: str | None = None) -> float:
    """板档兜底的命中阈值(小数):名义板档 × 命中容差。涨停判 `pct_frac >= 此值`、跌停判 `<= -此值`。"""
    return limit_pct_for(ts_code, name) * _LIMIT_HIT_FACTOR


def is_limit_up_by_pct(pct_frac: float | None, ts_code: str, name: str | None = None) -> bool:
    """按涨跌幅(**小数**!非百分点)判涨停(板档兜底):`pct_frac >= 板档 × 命中容差`。"""
    if pct_frac is None:
        return False
    return pct_frac >= limit_hit_threshold_frac(ts_code, name)


def is_limit_down_by_pct(pct_frac: float | None, ts_code: str, name: str | None = None) -> bool:
    """按涨跌幅(**小数**!非百分点)判跌停(板档兜底):`pct_frac <= -(板档 × 命中容差)`。"""
    if pct_frac is None:
        return False
    return pct_frac <= -limit_hit_threshold_frac(ts_code, name)
