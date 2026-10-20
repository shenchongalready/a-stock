"""ST-2 实现车(案 B·2026-07-10 裁定):code_to_ts_code 事实标准上移 shared 唯一乙实现·
乙派变体逐点归一·甲派 API 点(R1-R5)切乙补后缀。逐点回归 + 唯一 def 闭集。"""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── shared 标准:段位表全覆盖 ───────────────

@pytest.mark.parametrize("raw,expected", [
    ("600519", "600519.SH"),   # 沪主板
    ("688111", "688111.SH"),   # 科创板(6 段)
    ("510300", "510300.SH"),   # 沪基金/ETF(5 段·本次并集新入标准)
    ("900901", "900901.SH"),   # 沪 B
    ("000001", "000001.SZ"),   # 深主板
    ("300750", "300750.SZ"),   # 创业板
    ("150001", "150001.SZ"),   # 深基金(1 段·else 默认)
    ("200011", "200011.SZ"),   # 深 B(2 段·else 默认)
    ("430047", "430047.BJ"),   # 老三板 4 段
    ("830799", "830799.BJ"),   # 北交所 8 段
    ("920001", "920001.BJ"),   # 北交所新段(920 特化)
    ("901001", "901001.SZ"),   # 9-未启用段 → 默认深市(与原标准 else 同)
    ("600519.SH", "600519.SH"),  # 已带后缀原样
    ("aapl", "AAPL"),            # 非 6 位纯数字 → 原样大写不猜
    ("", ""),
])
def test_shared_standard_segment_map(raw, expected):
    from src.services.shared.ts_code import code_to_ts_code

    assert code_to_ts_code(raw) == expected


def test_sole_definition_closed_set():
    # 闭集闸:全库 def code_to_ts_code 仅 shared 一份;zt_pool 为 re-export(既有 import 面兼容)
    hits = [
        str(p.relative_to(_REPO_ROOT))
        for p in (_REPO_ROOT / "src").rglob("*.py")
        if "def code_to_ts_code" in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert hits == ["src/services/shared/ts_code.py"], hits
    import src.services.providers.eastmoney_zt_pool_service as zt
    import src.services.shared.ts_code as shared

    assert zt.code_to_ts_code is shared.code_to_ts_code


def test_converged_points_all_delegate():
    # 乙派归一点闭集:各函数体必须委托 shared(本地 _infer 复活即红)
    import src.repositories.mootdx_provider as mootdx
    import src.services.account.account_trade_import_service as ati
    import src.services.account.valuation_service as val
    import src.services.event.signal_event_service as sig
    import src.services.market.intraday_quote_service as intraday
    import src.services.market.level2_orderbook_service as l2
    import src.services.providers.baidu_concept_service as baidu
    import src.services.providers.cninfo_client_service as cninfo
    import src.services.providers.eastmoney_client_service as em
    import src.services.providers.iwencai_nl_service as iwencai
    import src.services.providers.ths_hot_service as ths
    import src.services.report.report_input_snapshot_service as ris
    import src.workflows.stock_analysis.common as sac

    fns = [em.normalize_ts_code, em.symbol_to_ts_code, ris._normalize_ts_code, sac._infer_ts_code,
           cninfo._infer_ts_code, baidu._infer_ts_code, val._infer_ts_code, mootdx._normalize_ts_code,
           intraday._normalize_ts_code, sig._normalize_ts_code,
           iwencai._with_suffix, l2._to_qt_code, ths._market_to_suffix]
    for fn in fns:
        assert "code_to_ts_code(" in inspect.getsource(fn), f"{fn.__module__}.{fn.__name__} 未委托 shared"
    # ati._normalize_ts_code(修复车D ST-2):链式委托——收编 trade_write.fingerprint_ts_code,
    # 后者内委托 shared(wrapper 单一实现·指纹与导入同一化法)
    from src.services.account.trade_write import fingerprint_ts_code

    assert "fingerprint_ts_code(" in inspect.getsource(ati._normalize_ts_code)
    assert "code_to_ts_code(" in inspect.getsource(fingerprint_ts_code)


# ─────────────── 乙派变体逐点回归(变化面钉住) ───────────────

def test_variant_no_bj_now_infers_bj():
    # 旧无 BJ 变体(mootdx/baidu/valuation/intraday):830799 旧→SZ 错,现→BJ;5 基金段→SH 保持
    from src.repositories.mootdx_provider import _normalize_ts_code as mootdx_n
    from src.services.account.valuation_service import _infer_ts_code as val_i
    from src.services.market.intraday_quote_service import _normalize_ts_code as intraday_n
    from src.services.providers.baidu_concept_service import _infer_ts_code as baidu_i

    for fn in (mootdx_n, val_i, intraday_n, baidu_i):
        assert fn("830799") == "830799.BJ", fn.__module__
        assert fn("510300") == "510300.SH", fn.__module__  # 5 基金段行为不变
        assert fn("600519.SH") == "600519.SH", fn.__module__  # 已带后缀不变


def test_variant_blind_9_sh_fixed():
    # 旧盲 9→SH 变体(eastmoney/report_snapshot/sa_common/cninfo/signal_event/iwencai):920 误吞修
    from src.services.event.signal_event_service import _normalize_ts_code as sig_n
    from src.services.providers.eastmoney_client_service import normalize_ts_code as em_n
    from src.services.providers.iwencai_nl_service import _with_suffix
    from src.services.report.report_input_snapshot_service import _normalize_ts_code as ris_n
    from src.workflows.stock_analysis.common import _infer_ts_code as sac_i

    for fn in (em_n, ris_n, sac_i):
        assert fn("920001") == "920001.BJ", fn.__module__  # 旧→.SH 错
        assert fn("900901") == "900901.SH", fn.__module__  # 沪 B 保持
    assert sig_n("920001") == "920001.BJ" and sig_n("sh 600519") == "600519.SH"  # digits 抽取壳保留
    assert _with_suffix("920001") == "920001.BJ"
    assert _with_suffix("AAPL.US") == "AAPL.US" and _with_suffix(None) is None  # 非 6 位原样(不 upper)


def test_variant_trade_import_etf_and_new_segments():
    from src.services.account.account_trade_import_service import _normalize_ts_code as ati_n

    assert ati_n("510300") == "510300.SH" and ati_n("560010") == "560010.SH"  # ETF 段保持(并入 5 全段)
    assert ati_n("920001") == "920001.BJ" and ati_n("830799") == "830799.BJ"
    assert ati_n("200011") == "200011.SZ"  # 深 B
    assert ati_n("sz000001") == "000001.SZ"  # digits 抽取壳保留


def test_variant_level2_and_ths_hot():
    from src.services.market.level2_orderbook_service import _to_qt_code
    from src.services.providers.ths_hot_service import _market_to_suffix

    assert _to_qt_code("600519.SH") == "sh600519" and _to_qt_code("000001") == "sz000001"
    assert _to_qt_code("830799") == "bj830799"  # 旧盲兜底 sh → 现正确 bj
    assert _market_to_suffix(17, "600519") == "SH" and _market_to_suffix(33, "000001") == "SZ"  # market 优先不变
    assert _market_to_suffix(22, "920001") == "BJ" and _market_to_suffix(22, "510300") == "SH"  # 启发式尾走 shared


# ─────────────── R1-R5:甲派 API 点裸码补后缀 ───────────────

def test_r1_to_r5_bare_code_gets_suffix():
    from src.services.alert_rule.helpers import _normalize_ts_code as r5
    from src.services.ops.decision_journal_service import _normalize_ts_code as r3
    from src.services.ops.theme_service import _normalize_ts_code as r4
    from src.services.ops.watchlist_service import _normalize_ts_code as r2
    from src.services.stock.stock_metadata_service import normalize_ts_code as r1

    for fn in (r1, r2, r3, r4, r5):
        assert fn("000001") == "000001.SZ", fn.__module__   # 裸码→补后缀(旧:原样返→JOIN/upsert 分叉)
        assert fn("600519") == "600519.SH", fn.__module__
        assert fn(" 600519.sh ") == "600519.SH", fn.__module__  # strip/upper 保持
    assert r1("") == ""  # R1 空串口径保持(不 raise)
    for fn in (r2, r3, r4, r5):
        with pytest.raises(ValueError):
            fn("")  # raise-if-empty 口径保持
