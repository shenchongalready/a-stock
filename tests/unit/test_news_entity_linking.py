"""A-1 新闻-股票实体关联 · 逻辑 DoD 十条(DB-free)。真库行为(覆盖率/锁/内存/护栏)归 Codex gate。"""
from __future__ import annotations

import json

import pytest

import src.services.news.news_entity_linking_service as el
import src.services.news.news_pg_writer_service as writer

pytestmark = pytest.mark.unit


_ROWS = [
    {"ts_code": "601318.SH", "name": "中国平安", "aliases": []},
    {"ts_code": "000001.SZ", "name": "平安银行", "aliases": []},
    {"ts_code": "600519.SH", "name": "贵州茅台", "aliases": ["茅台"]},
    {"ts_code": "000591.SZ", "name": "太阳能", "aliases": []},  # ② 真实简称=常用词 → 歧义通道
    {"ts_code": "603000.SH", "name": "人民网", "aliases": []},
    {"ts_code": "002656.SZ", "name": "ST摩登", "aliases": []},  # ② ST 原形必收
    {"ts_code": "600584.SH", "name": "长电科技", "aliases": ["江苏长电"]},  # ④ alias
]


@pytest.fixture()
def dictionary():
    return el.build_name_dictionary(_ROWS)


@pytest.fixture()
def matcher(dictionary):
    return el.NameMatcher(list(dictionary.keys()))


# ── ① 重叠消解:最长匹配优先、吞被覆盖短命中 ──
def test_overlap_resolution_longest_wins(matcher, dictionary):
    row = {"title": "中国平安银行大厦挂牌;贵州茅台创新高"}
    links = el.extract_name_links(row, matcher, dictionary)
    codes = {l["ts_code"] for l in links}
    assert "601318.SH" in codes  # 「中国平安」(0,4) 最长解(等长重叠取 start 靠前)
    assert "000001.SZ" not in codes  # 「平安银行」(2,6) 与之重叠 → 被吞
    assert "600519.SH" in codes
    maotai = [l for l in links if l["ts_code"] == "600519.SH"]
    assert all(l["matched_text"] == "贵州茅台" for l in maotai)  # 「茅台」被「贵州茅台」吞、不双记


# ── ② 停用词只挡修饰 token;真实简称常用词进歧义通道不排除;ST 原形收录 ──
def test_stopword_vs_generic_name_split(dictionary, matcher):
    assert "中国" not in dictionary and "ST" not in dictionary  # 孤立修饰词/裸 ST 不入典
    assert "ST摩登" in dictionary  # ST 原形必收
    row = {"title": "太阳能产业迎政策利好,ST摩登涨停"}
    links = el.extract_name_links(row, matcher, dictionary)
    solar = next(l for l in links if l["ts_code"] == "000591.SZ")
    assert solar["confidence"] == 0.55 and solar["metadata"]["ambiguous_unresolved"] is True  # 歧义、不排除
    st = next(l for l in links if l["ts_code"] == "002656.SZ")
    assert st["confidence"] == 0.85  # 唯一名正常命中


# ── ③ 幂等不降级:冲突键 (news_id,ts_code[,relation_type]) + 不覆盖高信 ──
def test_upsert_no_downgrade_sql():
    cap: list = []

    class _S:
        def execute(self, statement, params):
            cap.append((str(statement), params))

    n = el.upsert_links_no_downgrade(
        _S(),
        news_id=11,
        links=[{"ts_code": "600519.SH", "match_method": "text_name", "confidence": 0.85, "matched_text": "贵州茅台", "metadata": {"hit_field": "title"}}],
    )
    assert n == 1
    sql, params = cap[0]
    assert "ON CONFLICT (news_id, ts_code, relation_type)" in sql  # 冲突键(relation_type 恒 mentioned ≡ spec)
    assert "WHERE news_stock_links.confidence < EXCLUDED.confidence" in sql  # 严禁覆盖更高信(0.95 不被刷 0.85)
    assert params["confidence"] == 0.85


# ── ④ aliases 纳入词典 ──
def test_aliases_included(dictionary, matcher):
    assert dictionary["茅台"]["codes"] == ["600519.SH"] and dictionary["江苏长电"]["codes"] == ["600584.SH"]
    links = el.extract_name_links({"summary": "江苏长电扩产"}, matcher, dictionary)
    assert links[0]["ts_code"] == "600584.SH" and links[0]["confidence"] == 0.85  # alias 唯一名同档


# ── ⑤ roundup 综述降噪:>K 全部降一档 + metadata.roundup ──
def test_roundup_downgrade():
    links = [{"ts_code": f"60000{i}.SH", "match_method": "text_name", "confidence": 0.85, "matched_text": "x", "metadata": {}} for i in range(9)]
    out = el.apply_roundup(links, k=8)
    assert all(l["confidence"] == 0.72 and l["metadata"]["roundup"] is True for l in out)  # 9 > 8 → 降档
    ok = el.apply_roundup(links[:8], k=8)
    assert all(l["confidence"] == 0.85 and "roundup" not in (l.get("metadata") or {}) for l in ok)  # 恰 8 不降


# ── ⑥ metadata 带 hit_field/hit_count ──
def test_metadata_hit_field_and_count(matcher, dictionary):
    row = {"title": "贵州茅台提价", "content": "贵州茅台经销商大会……贵州茅台批价上行"}
    link = el.extract_name_links(row, matcher, dictionary)[0]
    assert link["metadata"]["hit_field"] == "title"  # 首个命中字段按 title>summary>content
    assert link["metadata"]["hit_count"] == 3  # 全字段总次数


# ── ⑦ 回补队列:backlog(近3天存量)优先、预算截断 ──
def test_disambiguation_plan_backlog_first_and_budget():
    backlog = [{"id": f"b{i}"} for i in range(3)]
    fresh = [{"id": f"f{i}"} for i in range(4)]
    batch = el.plan_disambiguation_batch(backlog=backlog, fresh=fresh, budget_remaining=5)
    assert [r["id"] for r in batch] == ["b0", "b1", "b2", "f0", "f1"]  # 存量在前、截 5
    assert el.plan_disambiguation_batch(backlog=backlog, fresh=fresh, budget_remaining=0) == []


def test_run_disambiguation_budget_and_backfill():
    applied: list = []
    pending = [{"link_id": i, "ts_code": "000591.SZ", "matched_text": "太阳能", "candidates": ["000591.SZ"], "title": "t"} for i in range(10)]
    out = el.run_entity_disambiguation(
        llm_call=lambda p: '{"ts_code": "000591.SZ"}',
        fetch_pending=lambda days: pending,
        count_today_used=lambda: 497,  # 已用 497/500 → 只剩 3
        apply_resolution=lambda row, outcome: applied.append((row["link_id"], outcome.get("resolved"))),
        daily_budget=500,
    )
    assert out["processed"] == 3 and out["resolved"] == 3 and out["budget_exhausted"] is True  # 预算护栏
    assert out["pending_left"] == 7  # 剩余待次日回补
    exhausted = el.run_entity_disambiguation(
        llm_call=lambda p: "x", fetch_pending=lambda d: pending, count_today_used=lambda: 500,
        apply_resolution=lambda r, o: None, daily_budget=500,
    )
    assert exhausted["processed"] == 0 and exhausted["budget_exhausted"] is True  # 500/日耗尽 → 0


# ── AC 缺失回退:纯 Python 后端与结果等价 ──
def test_ac_fallback_pure_python(dictionary):
    m = el.NameMatcher(list(dictionary.keys()))
    assert m.backend in ("ahocorasick", "python")  # 环境有啥用啥(当前 venv 无 AC → python)
    hits = el.resolve_overlaps(m.find_all("中国平安银行大厦"))
    assert [(s, e, n) for s, e, n in hits] == [(0, 4, "中国平安")]  # 回退实现同样最长优先


# ── 消歧分流:confirmed 0.82 / rejected / error ──
def test_disambiguate_one_branches():
    art = {"title": "太阳能板块大涨", "summary": None}
    ok = el.disambiguate_one(art, matched_text="太阳能", candidates=["000591.SZ"], llm_call=lambda p: '{"ts_code": "000591.SZ"}')
    assert ok == {"resolved": "000591.SZ", "confidence": 0.82}  # ⑨ LLM 确认 < 唯一名 0.85
    rej = el.disambiguate_one(art, matched_text="太阳能", candidates=["000591.SZ"], llm_call=lambda p: '{"ts_code": null}')
    assert rej["resolved"] is None
    err = el.disambiguate_one(art, matched_text="太阳能", candidates=["000591.SZ"], llm_call=lambda p: (_ for _ in ()).throw(RuntimeError("down")))
    assert err["resolved"] is None and "error" in err  # LLM 挂 → 保持未消歧、不造假


# ── confidence 档 + writer 合并(code 通道优先不被名称通道覆盖) ──
def test_confidence_tiers_and_writer_merge(matcher, dictionary):
    assert (el.CONF_UNIQUE_NAME, el.CONF_LLM_CONFIRMED, el.CONF_AMBIGUOUS) == (0.85, 0.82, 0.55)
    row = {"related_ts_codes": "600519.SH", "title": "贵州茅台与长电科技合作"}
    links = writer._extract_stock_codes(row, {}, matcher, dictionary)
    by_code = {l["ts_code"]: l for l in links}
    assert by_code["600519.SH"]["match_method"] == "related_ts_codes" and by_code["600519.SH"]["confidence"] == 0.95  # ③ 不被 0.85 覆盖
    assert by_code["600584.SH"]["match_method"] == "text_name" and by_code["600584.SH"]["confidence"] == 0.85  # 名称通道新增
    legacy = writer._extract_stock_codes(row, {})  # 不传 matcher → 旧行为(仅 related)
    assert [l["ts_code"] for l in legacy] == ["600519.SH"]


# ─────────────── BUG-002 · 消歧 llm_call 返 content(裁定包追发 2026-07-09) ───────────────
def test_bug002_llm_call_returns_content_not_response_object():
    # chat 返 LLMResponse 对象·直接 return → 下游 json.loads(str(raw)) 解析 repr 必失败
    # → 每日消歧任务静默全败(0.55 歧义从未升级)。修=取 .content;源断言钉死。
    import inspect

    src = inspect.getsource(el.run_entity_disambiguation_db)
    call_block = src[src.index("def llm_call") : src.index("with session_scope")]
    assert ").content" in call_block  # llm_call 返回字符串正文·非 LLMResponse repr


def test_bug002_parse_goes_through_content_string():
    # 整链:llm_call 给 JSON 字符串(=修后 .content 形)→ 正常 resolved(非恒 except)
    out = el.disambiguate_one(
        {"title": "t", "summary": "s"},
        matched_text="东方",
        candidates=["300059.SZ", "600811.SH"],
        llm_call=lambda prompt: '{"ts_code": "300059.SZ"}',
    )
    assert out == {"resolved": "300059.SZ", "confidence": el.CONF_LLM_CONFIRMED}


def test_bug002_object_response_would_fail_and_malformed_degrades_honestly(caplog):
    import logging
    from types import SimpleNamespace

    # 反例锁 bug 形态:对象(修前形)进解析 → 安全降级为未消歧 + warning(不静默吞·不造假)
    with caplog.at_level(logging.WARNING):
        out_obj = el.disambiguate_one(
            {"title": "t", "summary": "s"}, matched_text="东方", candidates=["300059.SZ"],
            llm_call=lambda prompt: SimpleNamespace(content='{"ts_code": "300059.SZ"}'),
        )
    assert out_obj["resolved"] is None and "error" in out_obj  # 对象响应不当字符串解析
    assert any("disambiguation llm failed" in r.message for r in caplog.records)
    # malformed JSON → 同样诚实降级(保持 0.55 未消歧·不 raise 不静默)
    out_bad = el.disambiguate_one(
        {"title": "t", "summary": "s"}, matched_text="东方", candidates=["300059.SZ"],
        llm_call=lambda prompt: "not json at all",
    )
    assert out_bad["resolved"] is None and "error" in out_bad
