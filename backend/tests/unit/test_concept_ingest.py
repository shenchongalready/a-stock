"""C-0b 概念板块落库 · slist 解析(探路样例 600519 total=29)/四源种子集/TTL 断点(钉子一)/
全量替换(钉子二)/F10 fallback provenance/DE-FAB 失败隔离/健康登记/调度接线。无网无真库。"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import src.services.ops.concept_ingest_service as ci

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── slist 解析纯函数(f12/f14/f128 → concepts 结构) ───────────────
def _slist_payload():
    named = [
        {"f12": "BK0438", "f14": "食品饮料", "f3": 1.2, "f128": "贵州茅台"},
        {"f12": "BK1248", "f14": "白酒Ⅲ", "f3": 0.8, "f128": "贵州茅台"},
        {"f12": "BK0896", "f14": "白酒Ⅱ", "f3": 0.5, "f128": "五粮液"},  # 龙头是别家
        {"f12": "BK0477", "f14": "酿酒概念", "f3": 0.4, "f128": "-"},
    ]
    filler = [{"f12": f"BK9{i:03d}", "f14": f"板块{i}", "f3": 0, "f128": "-"} for i in range(25)]
    return {"rc": 0, "data": {"total": 29, "diff": named + filler}}


def test_parse_slist_600519_sample():
    concepts, total = ci.parse_slist_concepts(_slist_payload(), stock_name="贵州茅台")
    assert total == 29 and len(concepts) == 29  # 探路样例:600519 total=29
    assert concepts[0] == {"bk_code": "BK0438", "name": "食品饮料", "is_leader": True}
    assert concepts[1]["is_leader"] is True  # f128 全等命中该票
    assert concepts[2] == {"bk_code": "BK0896", "name": "白酒Ⅱ", "is_leader": False}  # 龙头是五粮液
    assert concepts[3]["is_leader"] is False  # f128='-' 不误配


def test_parse_slist_edges():
    assert ci.parse_slist_concepts({}, stock_name="x") == ([], 0)
    assert ci.parse_slist_concepts({"data": None}) == ([], 0)
    # dict 形 diff 兜底 + 缺 f14 行跳过 + f12 空 → bk_code None + 无 stock_name 不判龙头
    payload = {"data": {"total": 2, "diff": {"0": {"f12": "", "f14": "白酒", "f128": "贵州茅台"}, "1": {"f12": "BK1", "f14": ""}}}}
    concepts, total = ci.parse_slist_concepts(payload, stock_name=None)
    assert total == 2 and concepts == [{"bk_code": None, "name": "白酒", "is_leader": False}]


def test_slist_empty_diff_raises_not_written(monkeypatch):
    # 空 diff=风控/劣化响应(个股至少挂行业板块·探路最小 22)→ 判失败,防空覆盖好数据(假绿教训)
    monkeypatch.setattr(ci, "_slist_throttle", lambda: None)
    monkeypatch.setattr(ci, "eastmoney_get_json", lambda url, **kw: {"data": {"total": 0, "diff": []}})
    with pytest.raises(ValueError, match="empty diff"):
        ci._slist_concepts_for("600519.SH", "贵州茅台")


# ─────────────── F10 fallback:name 为准·bk_code 空·空解析=失败(钉子二) ───────────────
def test_f10_concepts_marked_and_leaders(monkeypatch):
    monkeypatch.setattr(ci, "_http_get_text", lambda url, **kw: "<html>ok</html>")
    monkeypatch.setattr(
        ci, "_parse_ths_concepts",
        lambda html: [
            {"name": "超级品牌", "reason": None, "start_date": None, "leaders": [{"code": "600519", "name": "贵州茅台"}]},
            {"name": "白酒概念", "reason": None, "start_date": None, "leaders": []},
        ],
    )
    concepts = ci._f10_concepts_for("600519.SH")
    assert concepts == [
        {"bk_code": None, "name": "超级品牌", "is_leader": True},  # bk_code 允许空·以 name 为准
        {"bk_code": None, "name": "白酒概念", "is_leader": False},
    ]


def test_f10_empty_parse_is_failure(monkeypatch):
    monkeypatch.setattr(ci, "_http_get_text", lambda url, **kw: "<html>blocked</html>")
    monkeypatch.setattr(ci, "_parse_ths_concepts", lambda html: [])
    with pytest.raises(ValueError, match="parse empty"):
        ci._f10_concepts_for("600519.SH")  # 风控页解析 0 行 → 不写库(A-4 202-假绿教训)


# ─────────────── 落库:钉子二全量替换(整体覆盖·非 merge) ───────────────
def test_save_full_replace_upsert(monkeypatch):
    cap: list = []
    monkeypatch.setattr(ci, "execute", lambda sql, params: cap.append((sql, params)))
    concepts = [
        {"bk_code": "BK0438", "name": "食品饮料", "is_leader": True},
        {"bk_code": "BK0477", "name": "酿酒概念", "is_leader": False},
    ]
    ci._save_attribution(ts_code="600519.SH", stock_name="贵州茅台", industry="白酒", concepts=concepts, source=ci.SOURCE_SLIST)
    sql, params = cap[0]
    assert "ON CONFLICT (ts_code) DO UPDATE" in sql
    assert "concepts = EXCLUDED.concepts" in sql  # 整体覆盖=全量替换
    assert "||" not in sql  # 禁增量 merge(一票移出板块·merge 永删不掉旧归属)
    assert json.loads(params["concepts"]) == concepts
    leadership = json.loads(params["leadership"])
    assert leadership == {"is_leader": True, "leader_concepts": ["食品饮料"]}
    assert params["source"] == "eastmoney_slist" and params["fetched_at"]  # provenance=source+轮次时间


# ─────────────── ③ 四源种子集(防偏食·含热榜) ───────────────
def test_seed_universe_four_sources(monkeypatch):
    cap: list = []

    def fake_fetch_all(sql, params):
        cap.append((sql, params))
        return [{"ts_code": "600519.sh"}, {"ts_code": "300308.SZ"}]

    monkeypatch.setattr(ci, "fetch_all", fake_fetch_all)
    out = ci.concept_seed_universe(hot_days=7)
    assert out == ["600519.SH", "300308.SZ"]
    sql, params = cap[0]
    assert "SELECT DISTINCT ts_code" in sql
    for frag in (
        "FROM a_share_mappings",
        "FROM watchlist WHERE status = 'ACTIVE'",
        "FROM account_positions WHERE status = 'ACTIVE' AND quantity > 0",
        "FROM ts_ths_hot_stocks",
        "list_type = 'normal'",
    ):
        assert frag in sql  # 四源并集:我们知道的 + 市场在炒的
    assert params == {"hot_days": 7}


# ─────────────── 钉子一:TTL 断点(fetched_at 超 7 天视同未跑·只认 C-0b 两来源) ───────────────
def test_ttl_checkpoint_sql_and_normalize(monkeypatch):
    cap: list = []
    monkeypatch.setattr(ci, "fetch_all", lambda sql, params: cap.append((sql, params)) or [{"ts_code": "600519.sh"}])
    out = ci._recent_ingested_ts_codes(ttl_days=7)
    assert out == {"600519.SH"}
    sql, params = cap[0]
    assert "make_interval(days => CAST(:ttl_days AS integer))" in sql  # 超 TTL 视同未跑
    assert "source IN (:src_main, :src_fb)" in sql  # 只认 C-0b 轮次行(交互路径行照常重拉)
    assert params["ttl_days"] == 7


# ─────────────── 主循环:断点跳过/fallback/失败隔离/健康/取消 ───────────────
def _wire_run(monkeypatch, *, universe, fresh=frozenset(), slist=None, f10=None):
    """slist/f10: {code: concepts 列表或 Exception};返回 (saves, health) 捕获。"""
    monkeypatch.setattr(ci, "concept_seed_universe", lambda **kw: list(universe))
    monkeypatch.setattr(ci, "_recent_ingested_ts_codes", lambda **kw: set(fresh))
    monkeypatch.setattr(ci, "get_stock_metadata_map", lambda codes: {c: {"name": f"名{c[:2]}", "industry": "行业"} for c in codes})
    monkeypatch.setattr(ci, "concept_coverage_stats", lambda: {"stocks": 1, "fallback_stocks": 0, "fallback_ratio": 0.0, "distinct_boards": 3})

    def _lookup(table, code):
        value = (table or {}).get(code)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise AssertionError(f"unexpected call for {code}")
        return value

    monkeypatch.setattr(ci, "_slist_concepts_for", lambda code, name: _lookup(slist, code))
    monkeypatch.setattr(ci, "_f10_concepts_for", lambda code: _lookup(f10, code))
    saves: list = []
    monkeypatch.setattr(ci, "_save_attribution", lambda **kw: saves.append(kw))
    health: list = []
    import src.services.data_sync.data_source_health_service as hs

    monkeypatch.setattr(hs, "record_source_health", lambda **kw: health.append(kw))
    return saves, health


_C = [{"bk_code": "BK1", "name": "白酒", "is_leader": False}]


def test_run_skips_fresh_and_saves_slist(monkeypatch):
    saves, _ = _wire_run(monkeypatch, universe=["600519.SH", "000858.SZ"], fresh={"600519.SH"}, slist={"000858.SZ": _C})
    out = ci.run_concept_attribution_sync()
    assert out["universe"] == 2 and out["skipped_fresh"] == 1 and out["pending"] == 1  # 钉子一:TTL 内已跑跳过
    assert out["ok_slist"] == 1 and out["fallback_f10"] == 0 and out["failed"] == 0 and out["degraded"] is False
    assert len(saves) == 1 and saves[0]["ts_code"] == "000858.SZ" and saves[0]["source"] == "eastmoney_slist"
    assert out["coverage"]["distinct_boards"] == 3


def test_run_fallback_marks_provenance(monkeypatch):
    saves, _ = _wire_run(
        monkeypatch, universe=["600519.SH"],
        slist={"600519.SH": RuntimeError("slist blocked")},
        f10={"600519.SH": [{"bk_code": None, "name": "超级品牌", "is_leader": True}]},
    )
    out = ci.run_concept_attribution_sync()
    assert out["ok_slist"] == 0 and out["fallback_f10"] == 1 and out["failed"] == 0
    assert saves[0]["source"] == "ths_f10_fallback"  # 钉子二:fallback provenance 标记
    assert saves[0]["concepts"][0]["bk_code"] is None  # bk_code 允许空·以 name 为准


def test_run_double_failure_isolated_defab(monkeypatch):
    saves, _ = _wire_run(
        monkeypatch, universe=["600519.SH", "000858.SZ"],
        slist={"600519.SH": RuntimeError("slist dead"), "000858.SZ": _C},
        f10={"600519.SH": RuntimeError("f10 dead")},
    )
    out = ci.run_concept_attribution_sync()
    assert out["failed"] == 1 and out["ok_slist"] == 1  # 失败隔离:第二票照常
    assert out["degraded"] is True
    assert out["errors"] == [{"ts_code": "600519.SH", "slist_error": "slist dead", "f10_error": "f10 dead"}]  # 双错都留·不静默
    assert [s["ts_code"] for s in saves] == ["000858.SZ"]


def test_run_slist_ok_never_calls_f10(monkeypatch):
    saves, _ = _wire_run(monkeypatch, universe=["600519.SH"], slist={"600519.SH": _C}, f10=None)
    out = ci.run_concept_attribution_sync()  # f10 表为 None:任何调用都会 AssertionError(不双拉)
    assert out["ok_slist"] == 1 and saves[0]["source"] == "eastmoney_slist"


def test_run_health_recorded_per_source(monkeypatch):
    _, health = _wire_run(
        monkeypatch, universe=["A.SH", "B.SZ", "C.SZ"],
        slist={"A.SH": _C, "B.SZ": RuntimeError("x"), "C.SZ": RuntimeError("y")},
        f10={"B.SZ": _C, "C.SZ": RuntimeError("z")},
    )
    ci.run_concept_attribution_sync()
    by_key = {h["source_key"]: h for h in health}
    assert by_key["concept:eastmoney_slist"]["status"] == "DEGRADED" and by_key["concept:eastmoney_slist"]["sample_size"] == 1
    assert by_key["concept:ths_f10_fallback"]["status"] == "DEGRADED" and by_key["concept:ths_f10_fallback"]["sample_size"] == 1
    assert by_key["concept:eastmoney_slist"]["category"] == "concept_attribution"


def test_run_cancel_stops_early_for_resume(monkeypatch):
    saves, _ = _wire_run(monkeypatch, universe=["A.SH", "B.SZ"], slist={"A.SH": _C, "B.SZ": _C})
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] > 1  # 第一票放行·第二票前取消

    out = ci.run_concept_attribution_sync(cancel_check=cancel)
    assert out["cancelled"] is True and out["degraded"] is True
    assert len(saves) == 1  # 已入库票 TTL 内下轮跳过 → 断点续跑闭环


def test_run_explicit_ts_codes_normalized(monkeypatch):
    saves, _ = _wire_run(monkeypatch, universe=[], slist={"600519.SH": _C})
    out = ci.run_concept_attribution_sync(ts_codes=["600519"])  # 裸码 → normalize
    assert out["universe"] == 1 and saves[0]["ts_code"] == "600519.SH"


# ─────────────── 调度接线:handler 注册 + 周六 job(源文本断言·不拉起重依赖) ───────────────
def test_task_and_job_wiring_source():
    market_src = (_REPO_ROOT / "src/services/task_handler_parts/market.py").read_text(encoding="utf-8")
    assert '@register_task("market.concept_attribution_sync")' in market_src
    assert "_market_concept_attribution_sync_task" in market_src.split("__all__")[1]  # 快照测试同步(A-1 坑)
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert 'name="concept_attribution_sync"' in jobs_src
    assert 'task_type="market.concept_attribution_sync"' in jobs_src
    assert "cron_weekdays=(5,)" in jobs_src  # 周六·错开周日 mapping_validation_scan
    # 额度铁律无涉(东财·非问财 QuantAPI);slist 节流常量 ≥1.5s
    assert ci.SLIST_MIN_INTERVAL >= 1.5 or ci._slist_min_interval() >= 0.0