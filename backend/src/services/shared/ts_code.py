"""ts_code 归一唯一乙实现(ST-2 案 B·2026-07-10 架构师裁定)。

事实标准 `code_to_ts_code` 自 eastmoney_zt_pool_service **上移至此**(920/900 特化·
ir_record/ths_hot/dragon_tiger_seats 等多模块既有复用 + 「严禁本地 _infer」约定),并按
ST-2 测绘证据补 **5 段=沪基金/ETF→SH**(原 mootdx/valuation/baidu/trade_import 各变体
自行补的段位并集;沪基金 5xxxxx 全部上交所,原涨停池调用面不涉此段=零影响)。

段位表(6 位纯数字):6/5→SH · 0/3→SZ · 4/8→BJ · 920→BJ(北交所新段) · 900→SH(沪B)·
其余(1/2/9-未启用段)→SZ 默认(含 1x 深基金、200 深B)。已带后缀或非 6 位纯数字 → 原样
大写、不猜。**推断后缀一律 import 此处,禁本地 _infer**(闭集测钉:全库唯一 def)。
"""
from __future__ import annotations

from typing import Any


def code_to_ts_code(code: Any) -> str:
    c = str(code or "").strip()
    if len(c) == 6 and c.isdigit():
        if c[0] in ("6", "5"):
            return f"{c}.SH"
        if c[0] in ("0", "3"):
            return f"{c}.SZ"
        if c[0] in ("4", "8"):
            return f"{c}.BJ"
        if c.startswith("920"):  # 北交所新主板段(首位 9、非默认深市)
            return f"{c}.BJ"
        if c.startswith("900"):  # 沪 B(首位 9、上交所)
            return f"{c}.SH"
        return f"{c}.SZ"  # 默认深市(含 1x 深基金、200 深 B、9-未启用段)
    return c.upper()
