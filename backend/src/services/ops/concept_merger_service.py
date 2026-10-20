"""C-0c-REARCH 概念板块 → topic 归并(board-anchored 顺序累积·替代 2-pass 并行+合并)。

**根错订正(3rd gate FAIL)**:2-pass 锚在 LLM topic 名(易变)→ 不收敛(547 板块→467 topic 近 1:1)
+ 不幂等(重跑命名漂)。REARCH **锚「板块」(确定)·顺序累积**:

- **① 预归并簇(钉子四)**:denylist → Jaccard≥0.9/完全相同(≥5 票铁案防线)成板块簇·
  **同簇必同 topic**(确定性能定的不交 LLM·收窄改判漂移面)。
- **② 全排序键(钉子一·命门)**:簇 ORDER BY member_count DESC, bk_code ASC NULLS LAST,
  board_name ASC(bk_code 空[F10 行]补 board_name)——中断重跑续段**同轨**,批次切割不漂。
- **③ 顺序累积分配(串行·核心)**:按序分批;每批 prompt=「已有 topics(ACTIVE+已累积 PROPOSED·
  每个带前 3-5 代表板块摘要·钉子三)+ 本批簇」→ LLM 每簇分配给已有 topic 或提议新;
  新 topic 入 mapping_topics PROPOSED·簇成员落 a_share_mappings(node=簇板块名)·下批带长大 topic 集。
- **④ board 锚幂等(硬门)**:簇任一板块已有 LLM_PROPOSED 归属(node 有 generated_by=
  'LLM_CONCEPT_MERGER_v1' row)→ 跳过·只处理 unassigned。**同参重跑 topics 数 +0 = 收口硬门**。
- **⑤ 改判退货通道(钉子二·抽审出口·非整体清空)**:rename_proposed_topic(改展示名+canonical 键
  随展示名归一)+ unassign_board(删该 node 的 LLM_PROPOSED rows → 下轮增量自然重归)。
  顺序累积只生长不重构(首因效应留给抽审修正·v1 不自动改判)。
- **⑦ 护栏/DE-FAB**:call-count 硬停 ≤2000(串行·简单计数)+ 每批 budget;LLM 失败批级隔离、
  引用未知簇名/漏簇显式降级不伪造(修 fresh 轮 seed 未知簇名病)。
- **保留**:denylist/成分聚合/DeepSeek 专线(override·llm_service 不动·system prompt 走
  LLMChatRequest.system 覆盖)/针二 canonical(降级为新 topic 名 dedup 兜底·LLM 提近义新名 →
  归到既有 topic 而非重造)/覆盖率报表/抽审闸首轮(PROPOSED 不激活·首轮报架构师抽审)。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable

from sqlalchemy import text as sa_text

from src.config.concept_merger_config import (
    BATCH_CLUSTERS_PER_CALL,
    BOARD_URL_TEMPLATE,
    GENERATED_BY,
    HARD_DENY_EXACT,
    MAX_LLM_CALLS,
    PREMERGE_JACCARD,
    PREMERGE_MIN_MEMBERS,
    RELATION_STRENGTH_INIT,
    RELATION_TYPE,
    TASK_TYPE,
    TOPIC_CONTEXT_BOARDS_PER_TOPIC,
    TOPIC_CONTEXT_MAX_WITH_BOARDS,
    classify_board,
)
from src.config.settings import resolve_project_path
from src.infrastructure.postgres import execute, fetch_all, session_scope

logger = logging.getLogger(__name__)

_SOURCES = ("eastmoney_slist", "ths_f10_fallback")  # C-0b 轮次行(结构化 concepts)
_SAMPLE_MEMBERS_PER_CLUSTER = 8
_REVIEW_NOTE = (
    "种子覆盖 = C-0b 种子集(291 票)删失样本·全市场成分未知(partial)——"
    "覆盖少 ≠ 板块小,防系统性误杀「看似单薄」的真 topic;全市场 M 待 C-0b 扩后补真覆盖率。"
)
# REARCH:分配语义系统提示(经 LLMChatRequest.system 覆盖模板·llm_service 不动;显式提 JSON=JSON 模式要求)
_SYSTEM_PROMPT = (
    "你是 A 股产业链主题归并助手。输入是「已有 topics(带代表板块)」与「本批板块簇」,"
    "任务是把每个板块簇分配给已有 topic,或(确实没有合适归属时)提议一个新 topic。规则:"
    "1) 优先归入已有 topic——用代表板块判断(板块对板块·不是名字对名字);"
    "2) topic 分配按产业链归属:不同产业链不混并(如 汽车/新能源车 ≠ 机器人);"
    "新兴独立主题(如 低空经济)可自成 topic、不必并入相近大类(如 军工);"
    "3) 新 topic 命名用简洁产业链主题名(如 光模块/人形机器人),不带「概念/板块/产业链」尾缀;"
    "4) 新 topic 给一句话 description 与 sector_hints(只能用给定 12 个赛道 key);"
    "5) member_count 是种子删失样本计数,票数少不代表板块小;"
    "6) cluster 只能引用输入里的簇名,每个簇都必须给出分配,不得编造。"
    '只返回合法 JSON:{"assignments":[{"cluster":"簇名","topic":"已有名或新名",'
    '"is_new":true,"description":"...","sector_hints":["..."],"confidence":0.0}]}'
)


class ConceptMergeBudgetStop(RuntimeError):
    """预算/降级信号(chat 返回 llm_degraded)→ 停轮·显式降级(非普通批级失败)。"""


def normalize_topic_key(name: str) -> str:
    """针二·canonical key(REARCH 降级为新 topic 名 dedup 兜底):去空格+lower+去「概念/板块/产业链」尾缀。"""
    cleaned = re.sub(r"\s+", "", str(name or "")).lower()
    stripped = re.sub(r"(概念|板块|产业链)+$", "", cleaned)
    return stripped or cleaned


# topic 名域尾缀:normalize_topic_key 三尾缀 + 行业分级Ⅱ/Ⅲ——Ⅱ/Ⅲ只在 topic 名域剥
# (board 域 low_priority 语义不动);不 lower(exact 集含大小写敏感词 AB股/IPO受益/央视50_)。
_TOPIC_NAME_TAILS = re.compile(r"(概念|板块|产业链|[ⅡⅢ])+$")

# topic 名域补充 stem(**不进 board 层 HARD_DENY_PATTERNS**·风格词干拦 LLM 命名变体):
# 每条带不误杀证据(测试 + dump 全量对拍)。刻意不用裸「周期」contains——「半导体周期」类真链名会误杀。
_TOPIC_NAME_DENY_STEMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"权重"), "style_stem"),  # 大盘权重/权重蓝筹(dump legit 板块名无一含「权重」)
    (re.compile(r"趋势"), "style_stem"),  # 趋势性/大趋势(同上)
    (re.compile(r"周期性"), "style_stem"),  # 周期性(板块尾缀剥后)——三字整词·不碰「半导体周期」
)


def topic_name_denied(name: str) -> bool:
    """②topic 名级 deny(生成时过滤 + 复活门共用):**先剥 topic 名域尾缀、只判 stripped**——
    「半导体板块→半导体→keep」误杀消除(board 层 .+板块$ 不在 topic 名域预判);
    「京津冀板块→京津冀/周期股概念→周期股/周期股Ⅱ→周期股」变体仍拦(denylist 单一真相=
    classify_board 双层)+ 风格词干组拦 exact/pattern 够不着的命名变体(大盘权重/周期性板块)。"""
    cleaned = re.sub(r"\s+", "", str(name or ""))
    if not cleaned:
        return True
    # 原名只判 exact(零误杀面)——自带尾缀的 exact 词(北交所概念)剥尾会逃逸;
    # 原名 **pattern** 预判刻意不做(.+板块$ 会误杀「半导体板块」类 legit 名·amend 治)
    if cleaned in HARD_DENY_EXACT:
        return True
    stripped = _TOPIC_NAME_TAILS.sub("", cleaned) or cleaned
    if classify_board(stripped)[0] == "deny":
        return True
    return any(pattern.search(stripped) for pattern, _ in _TOPIC_NAME_DENY_STEMS)


# ---------------------------------------------------------------------------
# 输入聚合(C-0b 落库)+ 存量 topic(带代表板块·钉子三)
# ---------------------------------------------------------------------------


def _load_board_members() -> dict[str, dict[str, Any]]:
    """stock_concept_attributions → {板块名: {bk_code, members{ts_code:{stock_name,is_leader}}}}。"""
    rows = fetch_all(
        # tenant-ok: 全局概念归属表聚合(⑥ LATERAL 反查成分)。
        """
        SELECT elem->>'name' AS board_name,
               NULLIF(elem->>'bk_code', '') AS bk_code,
               sca.ts_code,
               sca.stock_name,
               COALESCE((elem->>'is_leader')::boolean, false) AS is_leader
        FROM stock_concept_attributions sca,
             LATERAL jsonb_array_elements(CAST(sca.concepts AS jsonb)) AS elem
        WHERE sca.source IN (:src_main, :src_fb)
        """,
        {"src_main": _SOURCES[0], "src_fb": _SOURCES[1]},
    )
    boards: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("board_name") or "").strip()
        ts_code = str(row.get("ts_code") or "").upper()
        if not name or not ts_code:
            continue
        entry = boards.setdefault(name, {"bk_code": None, "members": {}})
        if row.get("bk_code") and not entry["bk_code"]:
            entry["bk_code"] = str(row["bk_code"])  # slist 行优先供码;F10 行为空(以 name 为准)
        member = entry["members"].setdefault(ts_code, {"stock_name": row.get("stock_name"), "is_leader": False})
        member["is_leader"] = bool(member["is_leader"] or row.get("is_leader"))
        if not member.get("stock_name") and row.get("stock_name"):
            member["stock_name"] = row.get("stock_name")
    return boards


def _load_topic_state() -> dict[str, dict[str, Any]]:
    """存量 topic(ACTIVE+PROPOSED)→ {topic: {status, boards(代表·按成员数序), member_count}}(钉子三)。"""
    topic_rows = fetch_all(
        # tenant-ok: 全局 topic 表(REARCH:全量带进累积上下文·不重造)。
        "SELECT topic, status FROM mapping_topics",
        {},
    )
    node_rows = fetch_all(
        # tenant-ok: 全局图谱聚合(代表板块=各 topic 下成员最多的 node)。
        """
        SELECT topic, industry_chain_node AS node, count(*) AS members
        FROM a_share_mappings
        GROUP BY topic, industry_chain_node
        """,
        {},
    )
    state: dict[str, dict[str, Any]] = {
        str(r["topic"]): {"status": str(r.get("status") or ""), "boards": [], "member_count": 0}
        for r in topic_rows
        if r.get("topic")
    }
    nodes_by_topic: dict[str, list[tuple[int, str]]] = {}
    for row in node_rows:
        topic = str(row.get("topic") or "")
        node = str(row.get("node") or "").strip()
        if topic in state and node:
            nodes_by_topic.setdefault(topic, []).append((int(row.get("members") or 0), node))
    for topic, nodes in nodes_by_topic.items():
        nodes.sort(key=lambda x: (-x[0], x[1]))
        state[topic]["boards"] = [n for _, n in nodes[: int(TOPIC_CONTEXT_BOARDS_PER_TOPIC)]]
        state[topic]["member_count"] = sum(m for m, _ in nodes)
    return state


def _assigned_board_nodes() -> set[str]:
    """④ board 锚:已有 LLM_PROPOSED 归属的 node(板块/簇名)集合——重跑只处理 unassigned。"""
    rows = fetch_all(
        # tenant-ok: 全局图谱(本服务写方·幂等锚查询)。
        """
        SELECT DISTINCT industry_chain_node AS node
        FROM a_share_mappings
        WHERE generated_by = :generated_by
          AND status != 'ARCHIVED'
        """,
        # C-0f ④ 复活通道前提:ARCHIVED 不算「已归」——归档簇回到 unassigned,
        # 后续增量轮重提议 → 写路径 ON CONFLICT 复活旧行(ARCHIVED→PROPOSED·历史 stats 保留)
        {"generated_by": GENERATED_BY},
    )
    return {str(r["node"]).strip() for r in rows if r.get("node")}


def _valid_hint_keys() -> set[str]:
    data = json.loads(resolve_project_path("data/rss_track_sources.json").read_text(encoding="utf-8"))
    return {str(i.get("key")) for i in (data.get("industries") or []) if i.get("key")}


# ---------------------------------------------------------------------------
# denylist + 预归并簇(钉子四)+ 全排序键(钉子一)
# ---------------------------------------------------------------------------


def apply_denylist(boards: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str]], set[str]]:
    kept: dict[str, dict[str, Any]] = {}
    denied: list[tuple[str, str]] = []
    low_priority: set[str] = set()
    for name, info in boards.items():
        verdict, reason = classify_board(name)
        if verdict == "deny":
            denied.append((name, str(reason)))
            continue
        if verdict == "low_priority":
            low_priority.add(name)  # 行业Ⅱ/Ⅲ:不硬删·作低优先输入(可归并到行业)
        kept[name] = info
    return kept, denied, low_priority


def premerge_clusters(
    kept: dict[str, dict[str, Any]],
    low_priority: set[str] | None = None,
) -> list[dict[str, Any]]:
    """钉子四:成分集重叠(完全相同 or Jaccard≥0.9)预合并成板块簇·同簇必同 topic(簇为分配单位)。

    种子 291 票是删失样本 → 阈值放高只并铁案 + 两簇均 ≥PREMERGE_MIN_MEMBERS 票才可预归并。
    返回按全排序键(钉子一)排好的簇列表。
    """
    low_priority = low_priority or set()
    names = sorted(kept)
    parent = {n: n for n in names}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    member_sets = {n: frozenset(kept[n]["members"]) for n in names}
    for i, a in enumerate(names):
        if len(member_sets[a]) < PREMERGE_MIN_MEMBERS:
            continue
        for b in names[i + 1 :]:
            if len(member_sets[b]) < PREMERGE_MIN_MEMBERS:
                continue
            inter = len(member_sets[a] & member_sets[b])
            if not inter:
                continue
            if inter / len(member_sets[a] | member_sets[b]) >= PREMERGE_JACCARD:
                parent[find(b)] = find(a)
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    clusters: list[dict[str, Any]] = []
    for group in groups.values():
        canonical = sorted(group, key=lambda n: (-len(kept[n]["members"]), n))[0]  # 成分最多者为簇名·平局取字典序小者
        members: dict[str, dict[str, Any]] = {}
        bk_code = kept[canonical].get("bk_code")
        for n in sorted(group):
            for ts_code, info in kept[n]["members"].items():
                merged = members.setdefault(ts_code, {"stock_name": info.get("stock_name"), "is_leader": False})
                merged["is_leader"] = bool(merged["is_leader"] or info.get("is_leader"))
                if not merged.get("stock_name") and info.get("stock_name"):
                    merged["stock_name"] = info.get("stock_name")
            if not bk_code and kept[n].get("bk_code"):
                bk_code = kept[n].get("bk_code")
        clusters.append(
            {
                "name": canonical,
                "boards": sorted(group),
                "bk_code": bk_code,
                "members": members,
                "low_priority": all(n in low_priority for n in group),
            }
        )
    clusters.sort(key=_cluster_sort_key)
    return clusters


def _cluster_sort_key(cluster: dict[str, Any]) -> tuple:
    """钉子一·全排序键(命门):member_count DESC, bk_code ASC NULLS LAST(空补 board_name), board_name ASC。

    中断重跑续段必须同排序轨道,否则批次切割漂——写死、不靠默认序。
    """
    bk_code = cluster.get("bk_code")
    return (
        -len(cluster["members"]),
        bk_code is None,  # NULLS LAST
        str(bk_code) if bk_code else str(cluster["name"]),  # bk_code 空(F10 簇)补 board_name 兜底
        str(cluster["name"]),
    )


# ---------------------------------------------------------------------------
# prompt(钉子三:已有 topics 带代表板块摘要)+ 解析
# ---------------------------------------------------------------------------


def _topics_context_payload(topic_state: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """已有 topic 上下文:名 + 前 3-5 代表板块;超上限截断低票 topic 的摘要、保名字(钉子三)。"""
    ordered = sorted(topic_state.items(), key=lambda kv: (-int(kv[1].get("member_count") or 0), kv[0]))
    payload: list[dict[str, Any]] = []
    for i, (name, rep) in enumerate(ordered):
        if i < int(TOPIC_CONTEXT_MAX_WITH_BOARDS) and rep.get("boards"):
            payload.append({"topic": name, "boards": list(rep["boards"])[: int(TOPIC_CONTEXT_BOARDS_PER_TOPIC)]})
        else:
            payload.append({"topic": name})
    return payload


def _cluster_payload(cluster: dict[str, Any]) -> dict[str, Any]:
    sample = [
        str(info.get("stock_name") or ts_code)
        for ts_code, info in sorted(cluster["members"].items())[:_SAMPLE_MEMBERS_PER_CLUSTER]
    ]
    return {
        "cluster": cluster["name"],
        "boards": cluster["boards"],
        "member_count": len(cluster["members"]),  # 种子内计数(feature·非硬删依据)
        "sample_members": sample,
        "low_priority": bool(cluster.get("low_priority")),
    }


def _assign_prompt(batch: list[dict[str, Any]], topic_state: dict[str, dict[str, Any]], hint_keys: set[str]) -> str:
    return (
        "已有 topics(优先归入·带代表板块·不重造):\n"
        + json.dumps(_topics_context_payload(topic_state), ensure_ascii=False)
        + f"\n\n可用 sector_hints(仅限这 12 个 key): {json.dumps(sorted(hint_keys), ensure_ascii=False)}\n\n"
        + "本批板块簇(每簇必须分配·同簇同 topic):\n"
        + json.dumps([_cluster_payload(c) for c in batch], ensure_ascii=False)
        + '\n\n请输出合法 JSON(仅一个 JSON 对象·无 markdown 代码栅栏·无多余文字),结构:'
        + '{"assignments":[{"cluster":"簇名","topic":"已有名或新名","is_new":false,'
        + '"description":"新 topic 时给","sector_hints":["新 topic 时给"],"confidence":0.0}]}'
    )


def _parse_llm_object(content: str | None) -> dict[str, Any] | None:
    if not content:
        return None
    stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.S)
    try:
        parsed = json.loads(stripped)
    except (TypeError, ValueError):
        match = re.search(r"\{.*\}", stripped, flags=re.S)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
        except (TypeError, ValueError):
            return None
    return parsed if isinstance(parsed, dict) else None


def _parse_llm_assignments(content: str | None) -> list[dict[str, Any]] | None:
    """LLM 输出 → assignments 列表;解析失败返 None(调用方记降级·不伪造)。"""
    parsed = _parse_llm_object(content)
    if parsed is None:
        return None
    assignments = parsed.get("assignments")
    if not isinstance(assignments, list):
        return None
    return [
        a
        for a in assignments
        if isinstance(a, dict) and str(a.get("cluster") or "").strip() and str(a.get("topic") or "").strip()
    ]


def _default_llm_call(llm_profile_id: int | None) -> Callable[[str], str] | None:
    """真 LLM 通道(llm_service.chat·task_type=concept_topic_merge·DeepSeek 专线经 override);
    system 用 REARCH 分配语义覆盖模板(llm_service 不动);profile 缺 → None(诚实 skip)。"""
    from src.services.ops import config_service

    if not config_service.get_llm_runtime_profile(None, llm_profile_id):
        return None

    def call(prompt: str) -> str:
        from src.domain.schemas import LLMChatRequest
        from src.services.llm.llm_service import chat

        out = chat(
            LLMChatRequest(
                task_type=TASK_TYPE,
                system=_SYSTEM_PROMPT,
                prompt=prompt,
                temperature=0.0,
                # schema 上限 8192(回落 System profile 时);DeepSeek 专线由 override extra.max_tokens 覆盖
                max_tokens=8192,
                llm_profile_id=llm_profile_id,
            )
        )
        if out.get("llm_degraded"):
            raise ConceptMergeBudgetStop(str(out.get("degraded_reason") or "llm budget exceeded"))
        content = out.get("content")
        if not content:
            raise ValueError("empty llm content")
        return str(content)

    return call


def _budget_allowed() -> tuple[bool, str | None]:
    """护栏 suspenders:feature 日成本预算;查失败按不放行(护栏失效 ≠ 放行)。"""
    try:
        from src.infrastructure.llm_usage_meter import check_llm_budget

        verdict = check_llm_budget(feature=TASK_TYPE, user_id=None)
        return bool(verdict.get("allowed")), verdict.get("reason")
    except Exception as exc:  # noqa: BLE001
        return False, f"budget check failed: {exc}"


# ---------------------------------------------------------------------------
# PROPOSED 写入(不激活·ON CONFLICT DO NOTHING)
# ---------------------------------------------------------------------------


def _write_proposed_topic(*, topic: str, description: str | None, sector_hints: list[str]) -> None:
    # 复活门:denylist 名永不落库/复活——ON CONFLICT ARCHIVED→PROPOSED 是 board 级过滤兜不住的
    # 后门(junk topic 一旦归档、同名重提议会复活),写口收口才是 sequencing 铁律真要的效果
    if topic_name_denied(topic):
        logger.warning("denylist topic 名拒写/拒复活(topic 表): %s", topic)
        return
    execute(
        # tenant-ok: 全局 topic 表;PROPOSED 不激活·不覆盖已有行(含 ACTIVE)。
        """
        INSERT INTO mapping_topics (
            topic, description, global_drivers, sector_hints, status, generated_by, updated_at
        )
        VALUES (
            :topic, :description, CAST(:global_drivers AS jsonb), CAST(:sector_hints AS jsonb),
            'PROPOSED', :generated_by, now()
        )
        ON CONFLICT (topic) DO UPDATE SET
            status = 'PROPOSED',
            updated_at = now()
        WHERE mapping_topics.status = 'ARCHIVED'
        """,
        # C-0f ④ 复活:仅 ARCHIVED→PROPOSED(重提议复活旧行);ACTIVE/PROPOSED 既有行不动(原 DO NOTHING 语义)
        {
            "topic": topic,
            "description": description,
            "global_drivers": "[]",
            "sector_hints": json.dumps(sector_hints, ensure_ascii=False),
            "generated_by": GENERATED_BY,
        },
    )


def _write_proposed_member(
    *,
    topic: str,
    node: str,
    ts_code: str,
    stock_name: str | None,
    evidence_refs: dict[str, Any],
) -> None:
    # 复活门(成员侧):junk topic 的 ARCHIVED 成员同键重提议也不得复活(同 topic 表口径)
    if topic_name_denied(topic):
        logger.warning("denylist topic 名拒写/拒复活(成员表): %s:%s:%s", topic, node, ts_code)
        return
    execute(
        # tenant-ok: 全局图谱;⑥ 成员播种 PROPOSED·不覆盖已有行。
        """
        INSERT INTO a_share_mappings (
            id, topic, industry_chain_node, ts_code, stock_name,
            relation_type, relation_strength, evidence, evidence_source,
            generated_by, status, evidence_refs, updated_at
        )
        VALUES (
            :id, :topic, :node, :ts_code, :stock_name,
            :relation_type, :relation_strength, :evidence, :evidence_source,
            :generated_by, 'PROPOSED', CAST(:evidence_refs AS jsonb), now()
        )
        ON CONFLICT (id) DO UPDATE SET
            status = 'PROPOSED',
            evidence_refs = EXCLUDED.evidence_refs,
            updated_at = now()
        WHERE a_share_mappings.status = 'ARCHIVED'
        """,
        # C-0f ④ 复活通道:同自然键(topic:node:ts_code)重提议 → 复活旧行 ARCHIVED→PROPOSED、不新建;
        # 历史 validation_stats/relation_strength 不在 SET → 天然保留;ACTIVE/PROPOSED 既有行不动。
        {
            "id": f"{topic}:{node}:{ts_code}",
            "topic": topic,
            "node": node,
            "ts_code": ts_code,
            "stock_name": stock_name,
            "relation_type": RELATION_TYPE,
            "relation_strength": RELATION_STRENGTH_INIT,
            "evidence": f"概念板块成分:{evidence_refs.get('board_name')}(东财概念归属·C-0b)",
            "evidence_source": "concept_board",
            "generated_by": GENERATED_BY,
            "evidence_refs": json.dumps(evidence_refs, ensure_ascii=False),
        },
    )


def _seed_cluster_members(*, topic: str, cluster: dict[str, Any], confidence: Any) -> int:
    node = str(cluster["name"])
    bk_code = cluster.get("bk_code")
    board_url = BOARD_URL_TEMPLATE.format(bk_code=bk_code) if bk_code else None
    seeded = 0
    for ts_code, info in sorted(cluster["members"].items()):
        _write_proposed_member(
            topic=topic,
            node=node,
            ts_code=ts_code,
            stock_name=info.get("stock_name"),
            evidence_refs={
                "kind": "concept_board",
                "board_name": node,
                "board_code": bk_code,
                "board_url": board_url,  # bk_code 空(F10 行)→ null·以 name 为准
                "is_leader": bool(info.get("is_leader")),
                "source_boards": cluster["boards"],
                "llm_merge_score": confidence,
            },
        )
        seeded += 1
    return seeded


# ---------------------------------------------------------------------------
# ⑤ 改判退货通道(钉子二·抽审闸出口)
# ---------------------------------------------------------------------------


def rename_proposed_topic(old_topic: str, new_topic: str) -> dict[str, Any]:
    """改判出口(a):PROPOSED topic 改展示名(canonical 冲突键=展示名归一·随之更新)。

    仅 PROPOSED 可改(不动 ACTIVE);新名不得与任何既有 topic 同名或 canonical 相撞;
    成员行 topic 列 + id 前缀(topic:node:ts_code)级联同改(同事务)。
    """
    old = str(old_topic or "").strip()
    new = str(new_topic or "").strip()
    if not old or not new or old == new:
        raise ValueError("old/new topic 名必须非空且不同")
    rows = fetch_all("SELECT topic, status FROM mapping_topics", {})  # tenant-ok: 全局 topic 表
    by_name = {str(r["topic"]): str(r.get("status") or "") for r in rows}
    if by_name.get(old) != "PROPOSED":
        raise ValueError(f"仅 PROPOSED topic 可改名(不动 ACTIVE):{old} status={by_name.get(old)}")
    if new in by_name:
        raise ValueError(f"新名已存在:{new}")
    new_canonical = normalize_topic_key(new)
    for name in by_name:
        if name != old and normalize_topic_key(name) == new_canonical:
            raise ValueError(f"新名 canonical 撞已有 topic:{name}")
    with session_scope() as session:
        session.execute(
            # tenant-ok: 全局 topic 表(改判通道·仅 PROPOSED)。
            sa_text("UPDATE mapping_topics SET topic = :new_topic, updated_at = now() WHERE topic = :old_topic AND status = 'PROPOSED'"),
            {"new_topic": new, "old_topic": old},
        )
        members = session.execute(
            # tenant-ok: 全局图谱(成员 topic + id 前缀级联·仅本服务 PROPOSED 行)。
            # rename-FIX(A-3 同病·sql-param-reuse-typed-columns):同名参不得跨类型上下文复用——
            # :new_topic 若同时喂 VARCHAR 列与 || text 拼接、:old_topic 若同时喂 char_length(text)
            # 与 topic=(varchar),psycopg server 侧类型合一 → AmbiguousParameter。
            # id 拼接/长度各用独立参(:new_topic_id/:old_topic_len·同值)破类型合一。
            sa_text(
                """
                                -- 写口意图[a_share_mappings:PROPOSED-改名迁移]·topic+id 重拼·时钟:bump updated_at
                UPDATE a_share_mappings
                SET topic = :new_topic,
                    id = :new_topic_id || substring(id FROM char_length(:old_topic_len) + 1),
                    updated_at = now()
                WHERE topic = :old_topic AND status = 'PROPOSED' AND generated_by = :generated_by
                """
            ),
            {"new_topic": new, "new_topic_id": new, "old_topic": old, "old_topic_len": old, "generated_by": GENERATED_BY},
        )
    return {"renamed": old, "to": new, "members_updated": getattr(members, "rowcount", None)}


def unassign_board(node: str) -> dict[str, Any]:
    """改判出口(b):删该 node(板块/簇名)的 LLM_PROPOSED 成员行 → 回到 unassigned·下轮增量自然重归。"""
    cleaned = str(node or "").strip()
    if not cleaned:
        raise ValueError("node(板块/簇名)必须非空")
    with session_scope() as session:
        result = session.execute(
            # tenant-ok: 全局图谱(改判通道·仅本服务 PROPOSED 行·不动 ACTIVE/人工行)。
            sa_text(
                """
                DELETE FROM a_share_mappings
                WHERE industry_chain_node = :node AND status = 'PROPOSED' AND generated_by = :generated_by
                """
            ),
            {"node": cleaned, "generated_by": GENERATED_BY},
        )
    return {"node": cleaned, "members_deleted": getattr(result, "rowcount", None)}


# ---------------------------------------------------------------------------
# 主入口(顺序累积·串行)
# ---------------------------------------------------------------------------


def run_concept_topic_merge(
    llm_call: Callable[[str], str] | None = None,
    *,
    llm_profile_id: int | None = None,
    batch_size: int = BATCH_CLUSTERS_PER_CALL,
    max_llm_calls: int = MAX_LLM_CALLS,
) -> dict[str, Any]:
    if llm_call is None:
        llm_call = _default_llm_call(llm_profile_id)
        if llm_call is None:
            return {"skipped": True, "reason": "no llm profile", "topics_proposed": 0}  # 诚实 skip 不造假

    boards = _load_board_members()
    if not boards:
        return {"skipped": True, "reason": "stock_concept_attributions 无 C-0b 行(先跑 C-0b)", "topics_proposed": 0}

    kept, denied, low_priority = apply_denylist(boards)
    clusters = premerge_clusters(kept, low_priority)  # 已按全排序键(钉子一)
    assigned_nodes = _assigned_board_nodes()
    # ④ board 锚:簇任一板块已有 LLM_PROPOSED 归属 → 跳过(同参重跑 topics +0;canonical 换簇名也挡)
    pending = [c for c in clusters if not any(b in assigned_nodes for b in c["boards"])]
    assigned_skipped = len(clusters) - len(pending)

    topic_state = _load_topic_state()  # ACTIVE+PROPOSED·带代表板块(钉子三)·随本轮累积生长
    canonical_map = {normalize_topic_key(name): name for name in topic_state}
    hint_keys = _valid_hint_keys()

    degrade_reasons: list[dict[str, Any]] = []
    calls = 0  # 串行·简单计数(REARCH 去并行锁)
    topics_proposed = 0
    assigned_new = 0
    assigned_existing = 0
    members_seeded = 0
    unassigned_left = 0
    review_topics: dict[str, dict[str, Any]] = {}
    assignments_to_existing: list[dict[str, Any]] = []

    batches = [pending[i : i + max(1, int(batch_size))] for i in range(0, len(pending), max(1, int(batch_size)))]
    for batch_no, batch in enumerate(batches, start=1):
        stage = f"assign#{batch_no}"
        if calls >= max_llm_calls:
            degrade_reasons.append({"stage": stage, "reason": f"call-count 硬停({max_llm_calls})"})
            unassigned_left += sum(len(b) for b in batches[batch_no - 1 :])  # 本批+剩余批留 unassigned·下轮同轨续段
            break
        allowed, reason = _budget_allowed()
        if not allowed:
            degrade_reasons.append({"stage": stage, "reason": str(reason or "budget exceeded")})
            unassigned_left += sum(len(b) for b in batches[batch_no - 1 :])
            break
        calls += 1
        try:
            content = llm_call(_assign_prompt(batch, topic_state, hint_keys))
        except ConceptMergeBudgetStop as exc:
            degrade_reasons.append({"stage": stage, "reason": str(exc)[:300]})
            unassigned_left += sum(len(b) for b in batches[batch_no - 1 :])
            break
        except Exception as exc:  # noqa: BLE001 - 批级失败隔离(该批留 unassigned·下轮续)
            degrade_reasons.append({"stage": stage, "reason": f"llm error: {str(exc)[:300]}"})
            unassigned_left += len(batch)
            continue
        assignments = _parse_llm_assignments(content)
        if assignments is None:
            degrade_reasons.append({"stage": stage, "reason": "llm 输出不可解析(批留 unassigned)"})
            unassigned_left += len(batch)
            continue

        batch_by_name = {c["name"]: c for c in batch}
        covered: set[str] = set()
        for assignment in assignments:
            cluster_name = str(assignment.get("cluster") or "").strip()
            cluster = batch_by_name.get(cluster_name)
            if cluster is None or cluster_name in covered:
                # 未知簇名/重复分配 → 不伪造(修 fresh 轮 seed 未知簇名病)
                degrade_reasons.append({"stage": stage, "reason": f"LLM 引用未知/重复簇名(跳过): {cluster_name[:50]}"})
                continue
            covered.add(cluster_name)
            raw_topic = str(assignment.get("topic") or "").strip()
            confidence = assignment.get("confidence")
            # 钉子一·topic 名级 deny(去向钉死无「或」):junk 名(含尾缀变体)簇整体不落 PROPOSED——
            # 归入既有/新建两路都拦;board 回退既有 unassigned 锚路径(本轮不写 assignment →
            # 下轮增量以别的组合自然重聚);同轮内禁止回炉 LLM 重命名(二次命名=纵容变体绕 denylist)
            if topic_name_denied(raw_topic):
                unassigned_left += 1
                degrade_reasons.append(
                    {"stage": stage, "reason": f"topic 名命中 denylist(簇留 unassigned·不回炉): {raw_topic[:50]} ← {cluster_name[:50]}"}
                )
                continue
            canonical = normalize_topic_key(raw_topic)
            if raw_topic in topic_state:
                target = raw_topic  # 归入已有 topic(含本轮累积)
            elif canonical in canonical_map:
                target = canonical_map[canonical]  # 针二兜底:近义新名 → 归到既有 topic 而非重造
            else:
                hints = [str(h) for h in (assignment.get("sector_hints") or []) if str(h) in hint_keys]
                _write_proposed_topic(
                    topic=raw_topic,
                    description=str(assignment.get("description") or "") or None,
                    sector_hints=hints,
                )
                topic_state[raw_topic] = {"status": "PROPOSED", "boards": [], "member_count": 0}
                canonical_map[canonical] = raw_topic
                topics_proposed += 1
                review_topics[raw_topic] = {
                    "topic": raw_topic,
                    "description": assignment.get("description"),
                    "sector_hints": hints,
                    "confidence": confidence,
                    "nodes": [],
                    "seed_covered_total": 0,
                    "coverage_note": "全市场成分未知·C-0b partial",  # 防误杀单薄真 topic
                }
                target = raw_topic
            seeded = _seed_cluster_members(topic=target, cluster=cluster, confidence=confidence)
            members_seeded += seeded
            state = topic_state[target]
            if cluster["name"] not in state["boards"]:
                state["boards"] = (state["boards"] + [cluster["name"]])[: int(TOPIC_CONTEXT_BOARDS_PER_TOPIC)]
            state["member_count"] = int(state.get("member_count") or 0) + seeded
            if target in review_topics:
                assigned_new += 1
                review_topics[target]["nodes"].append(
                    {"node": cluster["name"], "source_boards": cluster["boards"], "bk_code": cluster.get("bk_code"), "seed_member_count": len(cluster["members"])}
                )
                review_topics[target]["seed_covered_total"] += len(cluster["members"])
            else:
                assigned_existing += 1
                assignments_to_existing.append({"cluster": cluster["name"], "topic": target, "seed_member_count": len(cluster["members"])})
        missing = [c["name"] for c in batch if c["name"] not in covered]
        if missing:
            unassigned_left += len(missing)
            degrade_reasons.append({"stage": stage, "reason": f"LLM 漏簇(留 unassigned·下轮续): {missing[:10]}"})

    return {
        "skipped": False,
        "boards_total": len(boards),
        "denied": len(denied),
        "denied_sample": denied[:20],
        "low_priority": len(low_priority),
        "kept": len(kept),
        "clusters": len(clusters),
        "premerged_boards": len(kept) - len(clusters),
        "assigned_skipped": assigned_skipped,  # ④ board 锚:已归簇跳过(重跑幂等)
        "batches": len(batches),
        "llm_calls": calls,
        "topics_proposed": topics_proposed,
        "assigned_new": assigned_new,
        "assigned_existing": assigned_existing,
        "members_seeded": members_seeded,
        "unassigned_left": unassigned_left,
        "degraded": bool(degrade_reasons),
        "degrade_reasons": degrade_reasons,
        # 抽审包(首轮冷启动报架构师:乱并/漏发现/误杀三查;附覆盖率防误杀)
        "review_package": {
            "note": _REVIEW_NOTE,
            "topics": list(review_topics.values()),
            "assignments_to_existing": assignments_to_existing,
        },
    }
