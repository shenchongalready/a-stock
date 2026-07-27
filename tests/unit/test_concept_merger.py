"""C-0c-REARCH · board-anchored 顺序累积:denylist 双层 / 预归并簇(钉子四) / 全排序键(钉子一) /
顺序累积(topic 集生长·钉子三上下文) / board 锚幂等(④硬门·中断续段同轨) / 改判两 helper(钉子二) /
针二 canonical 兜底 / 护栏串行计数 / DE-FAB(未知簇名·漏簇)。mock LLM·无真库(真 LLM 归 Codex)。"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import src.services.ops.concept_merger_service as cm
from src.config.concept_merger_config import classify_board

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── ① denylist 双层(exact + pattern·行业Ⅱ/Ⅲ 不硬删) ───────────────
@pytest.mark.parametrize(
    "name,reason",
    [
        ("融资融券", "exact"),
        ("富时罗素", "exact"),
        ("深股通", "exact"),
        ("央国企改革", "exact"),
        ("安徽板块", "exact"),  # catch-all .+板块$ 退役(裁定包 2026-07-09)→ 31 省显式 exact
        ("上海板块", "exact"),
        ("昨日涨停", "trade_status"),
        ("昨日高振幅", "trade_status"),
        ("ST股", "trade_status"),
        ("次新股", "trade_status"),
        ("破净股", "trade_status"),
        ("百元股", "trade_status"),
        ("低价股", "trade_status"),
        ("2025年报预增", "report_year"),
        ("2024三季报", "report_year"),
        ("2023中报扭亏", "report_year"),
        ("大盘股", "market_cap"),
        ("机构重仓", "market_cap"),
    ],
)
def test_denylist_hard_deny(name, reason):
    assert classify_board(name) == ("deny", reason)


@pytest.mark.parametrize(
    "name,reason",
    [
        ("科技风格", "style"),
        ("先进制造风格", "style"),
        ("成长风格", "style"),
        ("东方财富热股", "hotness"),
        ("最近多板", "hotness"),
        ("3连板", "hotness"),
        ("深证100R", "index_constituent"),
        ("上证380", "index_constituent"),
        ("创业成份", "index_constituent"),
        ("科创50", "index_constituent"),
        ("大盘成长", "size_style"),
        ("中盘成长", "size_style"),
        ("小盘成长", "size_style"),
        ("大盘价值", "size_style"),
        ("AH股", "listing_venue"),
        ("A+H股", "listing_venue"),
        ("题材股", "theme_label"),
        ("行业龙头", "theme_label"),
        ("龙头股", "theme_label"),
        ("专精特新", "theme_label"),
    ],
)
def test_denylist_v2_hits_noise(name, reason):
    assert classify_board(name) == ("deny", reason)  # v2:抽审漏杀补(据全 657 dump)


@pytest.mark.parametrize(
    "name",
    ["半导体概念", "国产芯片", "CPO概念", "低空经济", "存储芯片", "光通信模块", "商业航天", "锂电池", "算力", "数据中心", "光刻机"],
)
def test_denylist_v2_does_not_kill_real_chains(name):
    assert classify_board(name) == ("keep", None)  # 真产业链(dump 样本)必须 keep·不误杀(v2/v3 共用防线)


@pytest.mark.parametrize(
    "name,reason",
    [
        ("茅指数", "exact"),  # v3:龙头组合/风格指数(exact 最稳·不用 指数$)
        ("宁组合", "exact"),
        ("价值股", "market_cap"),  # v3:风格标签补进市值 exact 组(裁向)
        ("成长股", "market_cap"),
        ("破增发价股", "trade_status"),  # v3:^破.+价股$
        ("破发价股", "trade_status"),
    ],
)
def test_denylist_v3_hits(name, reason):
    assert classify_board(name) == ("deny", reason)


def test_denylist_industry_tier_low_priority_not_denied():
    assert classify_board("白酒Ⅲ") == ("low_priority", "industry_tier")  # 不硬删·可归并到行业
    assert classify_board("白酒Ⅱ") == ("low_priority", "industry_tier")


# ─────────────── v4(reseed 抽审·8 junk topic 溯源 dump 20260708·三类) ───────────────
@pytest.mark.parametrize(
    "name,reason",
    [
        # 风格 topic 种子 + 行情形态(exact·封闭词)
        ("趋势股", "exact"),
        ("权重股", "exact"),
        ("周期股", "exact"),
        ("近期新高", "exact"),
        ("百日新高", "exact"),
        ("历史新高", "exact"),
        ("超跌股", "exact"),
        ("破发股", "exact"),  # v3 ^破.+价股$ 不覆盖(无「价」字)
        ("微利股", "exact"),
        ("反转股", "exact"),
        # 地域/政策(exact 五个 + pattern 变体组)
        ("一带一路", "exact"),
        ("京津冀", "exact"),
        ("东北振兴", "exact"),
        ("滨海新区", "exact"),
        ("长江三角", "exact"),
        ("粤港自贸", "region_policy"),
        ("海南自贸", "region_policy"),
        ("湖北自贸", "region_policy"),
        ("上海自贸", "region_policy"),
        ("深圳特区", "region_policy"),
        ("成渝特区", "region_policy"),
        ("西部大开发", "region_policy"),
        ("雄安新区", "region_policy"),
        # 一级市场/股权持股标签(exact + 做市/参股变体 pattern)
        ("创投", "exact"),
        ("独角兽", "exact"),
        ("IPO受益", "exact"),
        ("北交所概念", "exact"),
        ("股权转让", "exact"),
        ("科创板做市商", "primary_market"),  # 创投桶变体
        ("科创板做市股", "primary_market"),  # 权重股桶变体
        # v4 回炉①:^参股 pattern(替 exact 三个·收 银行/保险)
        ("参股新三板", "primary_market"),
        ("参股期货", "primary_market"),
        ("参股券商", "primary_market"),
        ("参股银行", "primary_market"),
        ("参股保险", "primary_market"),
        # v4 回炉②:风格/指数/交易属性残余 11 个(keep→deny 显式决策)
        ("中字头", "exact"),
        ("中特估", "exact"),
        ("央视50_", "exact"),  # 尾下划线=东财原文
        ("长期破净", "exact"),
        ("红利股", "exact"),
        ("红利破净股", "exact"),
        ("转债标的", "exact"),
        ("AB股", "exact"),
        ("股权激励", "exact"),
        # 行业Ⅱ/Ⅲ low_priority 规则的显式例外——综合/Ⅱ/Ⅲ 全系无共同 driver、是垃圾抽屉行业、
        # 留着只会让 C-2 烧样本走 90 天归档,前置拦(防未来拿 C-0c v1「行业Ⅱ/Ⅲ 不硬删」质疑)
        ("综合", "exact"),
        ("综合Ⅱ", "exact"),
        ("综合Ⅲ", "exact"),
    ],
)
def test_denylist_v4_hits(name, reason):
    assert classify_board(name) == ("deny", reason)


@pytest.mark.parametrize(
    "name",
    [
        # 命门·禁误杀:周期股桶里的真行业/消费 board——只 deny 风格 seed、不 deny 行业本身,
        # 下轮增量它们自会重聚成消费 topic(派工原文)
        "白酒",
        "农林牧渔",
        "食品饮料",
        "猪肉概念",
        "生猪养殖",
        "纺织制造",
        "调味品概念",
        "宠物经济",
        # 一带一路桶里的基建真行业(地域政策 deny 不株连行业)
        "水利建设",
        "铁路基建",
        "工程建设",
        "装配建筑",
        # 权重股桶里的金融/地产真行业
        "银行",
        "券商概念",
        "住宅开发",
        "房地产开发",
        # v4 回炉③:4 个 borderline 锁 keep 观察一个周期、让 C-0f 门裁——
        # 蚂蚁概念(公司生态供应链语义)/REITs概念(真资产类+政策事件源)/化债(AMC)概念(政策事件源)/
        # 并购重组概念(架构师倾向偏 junk·下轮验证难看则 v5 直接杀不再议)
        "蚂蚁概念",
        "REITs概念",
        "化债(AMC)概念",
        "并购重组概念",
        # 产业链核心样本(v2/v3 防线延续)
        "半导体设备",
        "AI算力",
        "光模块",
        "创新药",
    ],
)
def test_denylist_v4_does_not_kill_real_industries(name):
    assert classify_board(name) == ("keep", None)


@pytest.mark.parametrize("name", ["CPO", "液冷", "人形机器人", "国产芯片", "华为概念", "固态电池", "低空经济"])
def test_denylist_keeps_real_chains(name):
    assert classify_board(name) == ("keep", None)  # 真产业链样本(台账)·长尾不按票数删


# ─────────────── 针二 canonical key(REARCH 降级为新 topic 名 dedup 兜底) ───────────────
def test_normalize_topic_key():
    assert cm.normalize_topic_key("光通信概念板块") == "光通信"
    assert cm.normalize_topic_key("光模块产业链") == "光模块"
    assert cm.normalize_topic_key(" 光模块 ") == "光模块"
    assert cm.normalize_topic_key("CPO") == "cpo"  # 拉丁 lower 稳定
    assert cm.normalize_topic_key("板块") == "板块"  # 全尾缀词不归空


# ─────────────── 钉子四 预归并簇 + 钉子一 全排序键 ───────────────
def _board(codes, bk_code=None):
    return {"bk_code": bk_code, "members": {c: {"stock_name": f"名{c[:4]}", "is_leader": False} for c in codes}}


def test_premerge_identical_and_jaccard():
    ten = [f"60{i:04d}.SH" for i in range(10)]
    kept = {
        "光通信": _board(ten, bk_code="BK1"),
        "光通信模块": _board(ten),  # 完全相同 → 并
        "CPO": _board(ten[:9]),  # 9/10 Jaccard=0.9 → 并(铁案)
        "液冷": _board([f"30{i:04d}.SZ" for i in range(10)]),  # 无重叠 → 独立
    }
    clusters = cm.premerge_clusters(kept)
    by_name = {c["name"]: c for c in clusters}
    assert len(clusters) == 2
    merged = by_name["光通信"]  # 成分最多者为簇名(平局取字典序小者)
    assert merged["boards"] == ["CPO", "光通信", "光通信模块"]  # 同簇必同 topic(簇为分配单位)
    assert merged["bk_code"] == "BK1" and len(merged["members"]) == 10


def test_premerge_below_threshold_and_small_sets_left_to_llm():
    ten = [f"60{i:04d}.SH" for i in range(10)]
    kept = {
        "甲": _board(ten),
        "乙": _board(ten[:5] + [f"00{i:04d}.SZ" for i in range(5)]),  # 5/15=0.33 < 0.9 → 不并
        "丙": _board(["600001.SH", "600002.SH"]),
        "丁": _board(["600001.SH", "600002.SH"]),  # 完全相同但 <5 票 → 删失样本非铁案·留 LLM
    }
    assert len(cm.premerge_clusters(kept)) == 4


def test_cluster_full_ordering_key():
    # 钉子一:member_count DESC → bk_code ASC NULLS LAST(空补 board_name) → board_name ASC
    kept = {
        "大簇": _board([f"60{i:04d}.SH" for i in range(9)], bk_code="BK9"),
        "乙码": _board(["000001.SZ", "000002.SZ"], bk_code="BK2"),
        "甲码": _board(["000003.SZ", "000004.SZ"], bk_code="BK1"),
        "光模块": _board(["000005.SZ", "000006.SZ"]),  # bk 空 → 补 board_name
        "液冷": _board(["000007.SZ", "000008.SZ"]),  # bk 空 → 补 board_name
    }
    order = [c["name"] for c in cm.premerge_clusters(kept)]
    assert order == ["大簇", "甲码", "乙码", "光模块", "液冷"]  # 同票数定序·中断重跑续段同轨


# ─────────────── run(顺序累积·mock LLM·串行确定序 → 索引 replies) ───────────────
_HINTS = {"ai", "semi", "robot", "auto", "energy", "bio", "space", "security", "tech", "consumer", "macro", "science"}
_ACTIVE_STATE = {"AI算力": {"status": "ACTIVE", "boards": ["AI服务器", "光模块"], "member_count": 15}}


def _wire(monkeypatch, *, boards, topic_state=None, assigned=frozenset(), replies=None, budget=(True, None)):
    monkeypatch.setattr(cm, "_load_board_members", lambda: boards)
    monkeypatch.setattr(cm, "_load_topic_state", lambda: {k: dict(v) for k, v in (topic_state or _ACTIVE_STATE).items()})
    monkeypatch.setattr(cm, "_assigned_board_nodes", lambda: set(assigned))
    monkeypatch.setattr(cm, "_valid_hint_keys", lambda: set(_HINTS))
    monkeypatch.setattr(cm, "_budget_allowed", lambda: budget)
    writes: list = []
    monkeypatch.setattr(cm, "execute", lambda sql, params: writes.append((sql, params)))
    prompts: list = []

    def llm_call(prompt):
        prompts.append(prompt)
        reply = (replies or [])[len(prompts) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    return writes, prompts, llm_call


def _a(cluster, topic, *, new=False, hints=("space",), desc="d", conf=0.9):
    out = {"cluster": cluster, "topic": topic, "is_new": new, "confidence": conf}
    if new:
        out.update({"description": desc, "sector_hints": list(hints)})
    return out


def _areply(*assignments):
    return json.dumps({"assignments": list(assignments)}, ensure_ascii=False)


def _space_boards():
    return {
        "航天电子甲": _board([f"60000{i}.SH" for i in range(6)], bk_code="BK1134"),
        "卫星导航乙": _board(["300001.SZ", "300002.SZ", "300003.SZ"]),
    }


def test_sequential_accumulation_topic_set_grows(monkeypatch):
    # ③ 核心:批 1 提议新 topic → 批 2 上下文带该 topic + 代表板块(钉子三)→ 归入同 topic
    replies = [
        _areply(_a("航天电子甲", "商业航天", new=True, hints=("space", "bogus"))),
        _areply(_a("卫星导航乙", "商业航天")),
    ]
    writes, prompts, llm_call = _wire(monkeypatch, boards=_space_boards(), replies=replies)
    out = cm.run_concept_topic_merge(llm_call, batch_size=1)
    assert out["llm_calls"] == 2 and out["topics_proposed"] == 1 and out["degraded"] is False
    assert out["assigned_new"] == 2 and out["members_seeded"] == 9
    # 钉子三:批 2 prompt 带已累积 topic 名 + 代表板块摘要(板块对板块判断)
    assert '"商业航天"' in prompts[1] and '"航天电子甲"' in prompts[1]
    assert '"AI算力"' in prompts[0] and '"光模块"' in prompts[0]  # 存量 ACTIVE 带代表板块
    topic_writes = [(s, p) for s, p in writes if "INSERT INTO mapping_topics" in s]
    member_writes = [(s, p) for s, p in writes if "INSERT INTO a_share_mappings" in s]
    assert len(topic_writes) == 1 and len(member_writes) == 9
    sql_t, params_t = topic_writes[0]
    # C-0f ④ 复活通道:DO UPDATE 仅当旧行 ARCHIVED(→PROPOSED);ACTIVE/PROPOSED 不动(原 DO NOTHING 语义)
    assert "ON CONFLICT (topic) DO UPDATE" in sql_t and "WHERE mapping_topics.status = 'ARCHIVED'" in sql_t
    assert "'PROPOSED'" in sql_t
    assert json.loads(params_t["sector_hints"]) == ["space"]  # bogus ∉ 12 赛道 → 过滤
    sql_m = member_writes[0][0]
    assert "ON CONFLICT (id) DO UPDATE" in sql_m and "WHERE a_share_mappings.status = 'ARCHIVED'" in sql_m
    assert "validation_stats" not in sql_m.split("DO UPDATE", 1)[1]  # 复活不动历史 stats(天然保留)
    assert {p["topic"] for _, p in member_writes} == {"商业航天"}  # 两簇同 topic 生长
    assert {p["node"] for _, p in member_writes} == {"航天电子甲", "卫星导航乙"}  # node=簇板块名(board 锚)
    refs = json.loads(member_writes[0][1]["evidence_refs"])
    assert refs["board_url"] == "https://quote.eastmoney.com/bk/90.BK1134.html" and refs["llm_merge_score"] == 0.9
    lat = next(p for _, p in member_writes if p["node"] == "卫星导航乙")
    assert json.loads(lat["evidence_refs"])["board_url"] is None  # bk_code 空(F10)→ url null
    pkg = out["review_package"]
    assert pkg["topics"][0]["seed_covered_total"] == 9 and "删失样本" in pkg["note"]


def test_board_anchor_idempotent_rerun(monkeypatch):
    # ④ 硬门:簇任一板块已有 LLM_PROPOSED 归属 → 跳过;全部已归 → llm 零调用·topics +0
    writes, prompts, llm_call = _wire(
        monkeypatch, boards=_space_boards(), assigned={"航天电子甲", "卫星导航乙"}, replies=[],
    )
    out = cm.run_concept_topic_merge(llm_call, batch_size=1)
    assert prompts == [] and out["llm_calls"] == 0
    assert out["topics_proposed"] == 0 and out["assigned_skipped"] == 2 and writes == []  # 同参重跑 +0


def test_board_anchor_matches_any_alias_board(monkeypatch):
    # 簇 canonical 换名(成分变化)也挡:锚命中簇内任一板块即跳过
    ten = [f"60{i:04d}.SH" for i in range(10)]
    boards = {"光通信": _board(ten, bk_code="BK1"), "光通信模块": _board(ten)}  # 预归并成一簇(canonical 光通信)
    writes, prompts, llm_call = _wire(monkeypatch, boards=boards, assigned={"光通信模块"}, replies=[])
    out = cm.run_concept_topic_merge(llm_call)
    assert prompts == [] and out["assigned_skipped"] == 1 and writes == []


def test_interrupt_resume_same_track(monkeypatch):
    # 钉子一:硬停截段 → 重跑(锚跳已归)续段与首跑同排序轨道
    boards = {
        "航天电子甲": _board([f"60000{i}.SH" for i in range(6)]),
        "卫星导航乙": _board(["300001.SZ", "300002.SZ", "300003.SZ"]),
        "低空经济丙": _board(["300009.SZ"]),
    }
    replies = [_areply(_a("航天电子甲", "商业航天", new=True))]
    writes, prompts, llm_call = _wire(monkeypatch, boards=boards, replies=replies)
    out = cm.run_concept_topic_merge(llm_call, batch_size=1, max_llm_calls=1)
    assert out["llm_calls"] == 1 and out["unassigned_left"] == 2  # 剩余批显式留 unassigned
    assert any("硬停" in r["reason"] for r in out["degrade_reasons"])
    # 重跑:锚=已归簇 → pending 从卫星导航乙(同轨下一段)开始
    replies2 = [_areply(_a("卫星导航乙", "商业航天2", new=True)), _areply(_a("低空经济丙", "低空经济", new=True))]
    writes2, prompts2, llm_call2 = _wire(monkeypatch, boards=boards, assigned={"航天电子甲"}, replies=replies2)
    out2 = cm.run_concept_topic_merge(llm_call2, batch_size=1)
    assert '"cluster": "卫星导航乙"' in prompts2[0]  # 续段首批=首跑被截的下一簇·同轨
    assert out2["assigned_skipped"] == 1 and out2["llm_calls"] == 2


def test_canonical_fallback_assigns_to_existing_not_recreate(monkeypatch):
    # 针二兜底:LLM 提近义新名「光模块产业链」·canonical 命中存量「光模块」→ 归入既有·不重造
    state = {"光模块": {"status": "ACTIVE", "boards": ["光模块"], "member_count": 6}}
    replies = [_areply(_a("航天电子甲", "光模块产业链", new=True)), _areply(_a("卫星导航乙", "AI算力"))]
    boards = _space_boards()
    writes, _, llm_call = _wire(monkeypatch, boards=boards, topic_state={**state, **_ACTIVE_STATE}, replies=replies)
    out = cm.run_concept_topic_merge(llm_call, batch_size=1)
    assert out["topics_proposed"] == 0 and out["assigned_existing"] == 2
    assert all("mapping_topics" not in s for s, _ in writes)  # 不建新 topic
    member_topics = {p["topic"] for s, p in writes if "a_share_mappings" in s}
    assert member_topics == {"光模块", "AI算力"}  # 成员挂既有 topic(PROPOSED 行·消费侧不可见)
    assert out["review_package"]["assignments_to_existing"][0]["topic"] == "光模块"


def test_unknown_cluster_and_missed_cluster_degrade(monkeypatch):
    # ⑦ DE-FAB:未知簇名不伪造(修 fresh 轮 seed 病)+ 漏簇显式留 unassigned
    replies = [_areply(_a("不存在的簇", "凭空topic", new=True)), _areply(_a("卫星导航乙", "卫星互联网", new=True))]
    writes, _, llm_call = _wire(monkeypatch, boards=_space_boards(), replies=replies)
    out = cm.run_concept_topic_merge(llm_call, batch_size=1)
    reasons = " | ".join(r["reason"] for r in out["degrade_reasons"])
    assert "未知/重复簇名" in reasons and "漏簇" in reasons
    assert out["unassigned_left"] == 1  # 航天电子甲被漏 → 下轮续
    assert all(p.get("node") != "航天电子甲" for _, p in writes)  # 未知簇零伪造
    assert out["topics_proposed"] == 1  # 正常批不受连坐


def test_llm_error_batch_isolated_serial(monkeypatch):
    replies = [RuntimeError("llm down"), _areply(_a("卫星导航乙", "卫星互联网", new=True))]
    writes, _, llm_call = _wire(monkeypatch, boards=_space_boards(), replies=replies)
    out = cm.run_concept_topic_merge(llm_call, batch_size=1)
    assert out["topics_proposed"] == 1 and out["unassigned_left"] == 1 and out["degraded"] is True
    assert any(p.get("topic") == "卫星互联网" for _, p in writes)  # 失败批隔离·成功批照常


def test_budget_suspenders_stop(monkeypatch):
    writes, prompts, llm_call = _wire(monkeypatch, boards=_space_boards(), replies=[], budget=(False, "per_feature_day exceeded"))
    out = cm.run_concept_topic_merge(llm_call)
    assert prompts == [] and out["llm_calls"] == 0 and writes == []
    assert "per_feature_day" in out["degrade_reasons"][0]["reason"] and out["unassigned_left"] == 2


def test_run_no_boards_or_no_profile_honest_skip(monkeypatch):
    monkeypatch.setattr(cm, "_load_board_members", lambda: {})
    out = cm.run_concept_topic_merge(lambda p: "")
    assert out["skipped"] is True and "C-0b" in out["reason"]
    monkeypatch.setattr(cm, "_default_llm_call", lambda pid: None)
    out2 = cm.run_concept_topic_merge(None)
    assert out2["skipped"] is True and out2["reason"] == "no llm profile"  # DE-FAB:缺配置不造假


# ─────────────── 钉子三 上下文构造 + prompt 显式 JSON ───────────────
def test_topics_context_truncates_low_member_topics(monkeypatch):
    monkeypatch.setattr(cm, "TOPIC_CONTEXT_MAX_WITH_BOARDS", 1)
    state = {
        "大topic": {"status": "ACTIVE", "boards": ["甲", "乙"], "member_count": 100},
        "小topic": {"status": "PROPOSED", "boards": ["丙"], "member_count": 2},
    }
    payload = cm._topics_context_payload(state)
    assert payload[0] == {"topic": "大topic", "boards": ["甲", "乙"]}
    assert payload[1] == {"topic": "小topic"}  # 截断低票摘要·保名字


def test_assign_prompt_requires_valid_json_and_system_prompt():
    cluster = {"name": "CPO", "boards": ["CPO"], "bk_code": "BK1", "members": {"600000.SH": {"stock_name": "甲", "is_leader": False}}, "low_priority": False}
    prompt = cm._assign_prompt([cluster], dict(_ACTIVE_STATE), set(_HINTS))
    assert "合法 JSON" in prompt and '"assignments"' in prompt and '"cluster": "CPO"' in prompt
    assert "JSON" in cm._SYSTEM_PROMPT and '"assignments"' in cm._SYSTEM_PROMPT  # 分配语义系统提示
    assert "system=_SYSTEM_PROMPT" in inspect.getsource(cm._default_llm_call)  # llm_service 模板不动·system 覆盖
    # v3 prompt 微调:产业链归属指引(不混并·新兴主题可自成 topic·general 不穷举)
    assert "产业链归属" in cm._SYSTEM_PROMPT and "不混并" in cm._SYSTEM_PROMPT
    assert "新能源车" in cm._SYSTEM_PROMPT and "低空经济" in cm._SYSTEM_PROMPT and "军工" in cm._SYSTEM_PROMPT


def test_parse_llm_assignments_variants():
    ok = '{"assignments":[{"cluster":"CPO","topic":"光模块"}]}'
    assert cm._parse_llm_assignments(ok)[0]["cluster"] == "CPO"
    assert cm._parse_llm_assignments(f"```json\n{ok}\n```")[0]["topic"] == "光模块"
    assert cm._parse_llm_assignments(f"前言\n{ok}\n后记")[0]["topic"] == "光模块"
    assert cm._parse_llm_assignments("垃圾输出") is None
    assert cm._parse_llm_assignments('{"topics": []}') is None  # 旧 2-pass 形状不再接受
    assert cm._parse_llm_assignments(None) is None
    assert cm._parse_llm_assignments('{"assignments":[{"cluster":"","topic":"x"},{"cluster":"y","topic":""}]}') == []


# ─────────────── ⑤ 改判退货通道(钉子二·抽审出口) ───────────────
class _FakeResult:
    rowcount = 3


class _FakeSession:
    def __init__(self, cap):
        self.cap = cap

    def execute(self, statement, params=None):
        self.cap.append((str(statement), params))
        return _FakeResult()


def _wire_session(monkeypatch):
    from contextlib import contextmanager

    cap: list = []

    @contextmanager
    def _scope():
        yield _FakeSession(cap)

    monkeypatch.setattr(cm, "session_scope", _scope)
    return cap


def test_rename_proposed_topic_cascades(monkeypatch):
    monkeypatch.setattr(
        cm, "fetch_all",
        lambda sql, params: [{"topic": "800G光模块", "status": "PROPOSED"}, {"topic": "AI算力", "status": "ACTIVE"}],
    )
    cap = _wire_session(monkeypatch)
    out = cm.rename_proposed_topic("800G光模块", "光通信")
    assert out["renamed"] == "800G光模块" and out["to"] == "光通信" and out["members_updated"] == 3
    topic_sql, topic_params = cap[0]
    assert "UPDATE mapping_topics SET topic = :new_topic" in topic_sql and "status = 'PROPOSED'" in topic_sql
    member_sql, member_params = cap[1]
    assert "substring(id FROM char_length(:old_topic_len) + 1)" in member_sql  # id=topic:node:ts_code 前缀级联
    assert "generated_by = :generated_by" in member_sql and member_params["generated_by"] == "LLM_CONCEPT_MERGER_v1"
    assert member_params["new_topic_id"] == "光通信" and member_params["old_topic_len"] == "800G光模块"  # 独立参同值


def test_rename_member_sql_no_param_reuse_across_type_contexts(monkeypatch):
    # rename-FIX 结构断言(A-3-FIX 形制·防复发):同名参不得跨类型上下文复用——
    # :new_topic 只喂 VARCHAR 列(不复用于 || 拼接);:old_topic 只喂 WHERE(不复用于 char_length)
    monkeypatch.setattr(
        cm, "fetch_all",
        lambda sql, params: [{"topic": "旧名", "status": "PROPOSED"}],
    )
    cap = _wire_session(monkeypatch)
    cm.rename_proposed_topic("旧名", "新名")
    member_sql = cap[1][0]
    set_id_part = member_sql.split("id =", 1)[1].split(",", 1)[0]
    assert ":new_topic_id" in set_id_part and ":new_topic " not in set_id_part and ":new_topic|" not in set_id_part
    assert member_sql.count(":new_topic,") == 1  # :new_topic 仅出现在 SET topic 一处
    assert ":old_topic_len" in set_id_part and "char_length(:old_topic)" not in member_sql
    assert member_sql.count("= :old_topic\n") + member_sql.count("= :old_topic ") == 1  # 仅 WHERE 一处


def test_rename_guards(monkeypatch):
    monkeypatch.setattr(
        cm, "fetch_all",
        lambda sql, params: [{"topic": "800G光模块", "status": "PROPOSED"}, {"topic": "光模块", "status": "ACTIVE"}],
    )
    _wire_session(monkeypatch)
    with pytest.raises(ValueError, match="仅 PROPOSED"):
        cm.rename_proposed_topic("光模块", "光通信")  # ACTIVE 不许改
    with pytest.raises(ValueError, match="已存在"):
        cm.rename_proposed_topic("800G光模块", "光模块")
    with pytest.raises(ValueError, match="canonical 撞"):
        cm.rename_proposed_topic("800G光模块", "光模块产业链")  # 归一后撞 ACTIVE 光模块


def test_unassign_board_deletes_only_llm_proposed(monkeypatch):
    cap = _wire_session(monkeypatch)
    out = cm.unassign_board("光通信模块")
    assert out["members_deleted"] == 3
    sql, params = cap[0]
    assert "DELETE FROM a_share_mappings" in sql
    assert "status = 'PROPOSED'" in sql and "generated_by = :generated_by" in sql  # 不动 ACTIVE/人工行
    assert params == {"node": "光通信模块", "generated_by": "LLM_CONCEPT_MERGER_v1"}


def test_anchor_excludes_archived_for_revival():
    # C-0f ④:ARCHIVED 不算「已归」——归档簇回 unassigned·重提议走 ON CONFLICT 复活旧行
    src = inspect.getsource(cm._assigned_board_nodes)
    assert "status != 'ARCHIVED'" in src


# ─────────────── 模板/零调度接线(源断言·REARCH 后仍成立) ───────────────
def test_prompt_template_registered_and_no_scheduler_wiring():
    llm_src = (_REPO_ROOT / "src/services/llm/llm_service.py").read_text(encoding="utf-8")
    assert '"concept_topic_merge"' in llm_src  # DeepSeek override + 模板仍就位(llm_service 未动)
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert "concept_topic_merge" not in jobs_src  # 抽审闸:首轮无 cron·自动轮归 C-0f
    parts = (_REPO_ROOT / "src/services/task_handler_parts").rglob("*.py")
    assert all("concept_topic_merge" not in p.read_text(encoding="utf-8") for p in parts)


# ─────────────── ②topic 名级 deny + 复活门(钉子二·四类) ───────────────
def test_topic_name_denied_layers():
    # ── 误杀命门(amend 治):先剥尾缀只判 stripped——board 层 .+板块$ 不进 topic 名域预判
    assert not cm.topic_name_denied("半导体板块")  # → 半导体 → keep
    assert not cm.topic_name_denied("消费板块")  # → 消费 → keep
    assert not cm.topic_name_denied("军工板块")  # → 军工 → keep
    assert not cm.topic_name_denied("半导体周期")  # 裸「周期」刻意不 contains(真链名防线)
    assert not cm.topic_name_denied("半导体设备")
    assert not cm.topic_name_denied("白酒")
    # ── 变体仍拦(剥尾缀 → denylist 单一真相)
    assert cm.topic_name_denied("周期股")  # exact 直中
    assert cm.topic_name_denied("京津冀板块")  # → 京津冀 → exact(地域仍拦)
    assert cm.topic_name_denied("周期股概念")  # → 周期股 → exact
    assert cm.topic_name_denied("趋势股板块")  # → 趋势股 → exact
    assert cm.topic_name_denied("周期股Ⅱ")  # topic 名域剥Ⅱ/Ⅲ(board 域 low_priority 不动)
    # ── stem 组(topic 名域专用·非 board 层):exact/pattern 够不着的命名变体
    assert cm.topic_name_denied("大盘权重")  # stem 权重
    assert cm.topic_name_denied("周期性板块")  # → 周期性 → stem 周期性(非 板块$)
    assert cm.topic_name_denied("趋势性")  # stem 趋势
    assert cm.topic_name_denied("北交所概念")  # 原名 exact(自带尾缀词剥尾会逃逸·回归钉)
    assert cm.topic_name_denied("")  # 空名不落


def test_junk_topic_name_cluster_not_proposed_no_rename_retry(monkeypatch):
    # 钉子二①:junk 名簇整体不落 PROPOSED;board 回退 unassigned 锚路径;同轮不回炉重命名
    replies = [_areply(_a("航天电子甲", "周期股", new=True), _a("卫星导航乙", "商业航天", new=True))]
    writes, prompts, llm_call = _wire(monkeypatch, boards=_space_boards(), replies=replies)
    out = cm.run_concept_topic_merge(llm_call)
    assert out["llm_calls"] == 1  # 同轮禁止回炉(二次命名=纵容变体绕 denylist)
    assert out["topics_proposed"] == 1  # 只有 legit 商业航天落
    assert out["unassigned_left"] == 1  # junk 簇回退 unassigned(下轮增量自然重聚)
    assert any("denylist" in str(r.get("reason")) for r in out["degrade_reasons"])
    topic_writes = [p for sql, p in writes if "mapping_topics" in sql]
    assert [p["topic"] for p in topic_writes] == ["商业航天"]  # 周期股零写


def test_junk_name_assign_to_existing_junk_topic_also_blocked(monkeypatch):
    # 归入既有分支同拦:库存 junk PROPOSED topic(incident 场景)不再被继续喂 board
    state = {"周期股": {"status": "PROPOSED", "boards": ["周期股"], "member_count": 54}, **_ACTIVE_STATE}
    replies = [_areply(_a("航天电子甲", "周期股"))]
    writes, _, llm_call = _wire(monkeypatch, boards=_space_boards(), topic_state=state, replies=replies)
    out = cm.run_concept_topic_merge(llm_call, batch_size=1, max_llm_calls=1)
    assert out["assigned_existing"] == 0 and out["members_seeded"] == 0
    assert [p for sql, p in writes if "a_share_mappings" in sql] == []  # 成员零播种


def test_revival_gate_denylist_name_never_resurrects(monkeypatch):
    # 钉子二②:复活门——ARCHIVED 行同名重提议,写口拒发 SQL(= 行保持 ARCHIVED·后门封死)
    cap: list = []
    monkeypatch.setattr(cm, "execute", lambda sql, params: cap.append((sql, params)))
    cm._write_proposed_topic(topic="周期股", description="d", sector_hints=[])
    cm._write_proposed_member(topic="周期股", node="周期股", ts_code="000001.SZ", stock_name="平安银行", evidence_refs={"kind": "concept_board", "board_name": "周期股"})
    # 钉子二③:变体同拦(pattern 命中/尾缀剥离命中·防 pattern 被收窄成 exact 静默破防)
    cm._write_proposed_topic(topic="周期性板块", description="d", sector_hints=[])
    cm._write_proposed_topic(topic="周期股Ⅱ", description="d", sector_hints=[])
    cm._write_proposed_topic(topic="趋势股板块", description="d", sector_hints=[])
    assert cap == []  # 全拒:SQL 不发 = ARCHIVED 行不动·PROPOSED 不新建


def test_revival_gate_legit_names_still_write(monkeypatch):
    # 钉子二④:legit 名正常落 PROPOSED(复活门只拦 denylist·不误杀)
    cap: list = []
    monkeypatch.setattr(cm, "execute", lambda sql, params: cap.append((sql, params)))
    cm._write_proposed_topic(topic="半导体设备", description="d", sector_hints=["semi"])
    cm._write_proposed_member(topic="白酒", node="白酒", ts_code="600519.SH", stock_name="贵州茅台", evidence_refs={"kind": "concept_board", "board_name": "白酒"})
    assert len(cap) == 2
    assert "ON CONFLICT (topic)" in cap[0][0] and cap[0][1]["topic"] == "半导体设备"
    assert "ON CONFLICT (id)" in cap[1][0] and cap[1][1]["topic"] == "白酒"


# ─────────────── catch-all .+板块$ 退役(裁定包 2026-07-09) ───────────────
@pytest.mark.parametrize("name", ["黑龙江板块", "内蒙古板块", "重庆板块", "西藏板块"])
def test_region_boards_explicit_exact(name):
    assert classify_board(name) == ("deny", "exact")  # 31 省显式 exact(dump 29 的确定超集)


@pytest.mark.parametrize("name", ["半导体板块", "新能源板块", "消费电子板块", "光模块板块"])
def test_legit_industry_board_with_bankuai_suffix_not_killed(name):
    # 误杀命门:catch-all 退役后 legit「X板块」形产业链名 keep(原 .+板块$ 会全杀)
    assert classify_board(name) == ("keep", None)


def test_catch_all_bankuai_pattern_retired():
    from src.config.concept_merger_config import HARD_DENY_PATTERNS

    assert all(p.pattern != r".+板块$" for p, _ in HARD_DENY_PATTERNS)  # 数据巧合 pattern 已退役
