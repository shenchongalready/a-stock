"""C-4 子一 · 主题自动生成:untagged news 聚类 → LLM 提议 kind='AUTO'(只读候选·待人工收养)。

同构 C-0c(LLM 提议 → 抽审 → 激活)但激活靠人工收养非自动:
- **钉子一·聚类门槛(确定性·LLM 前)**:untagged ≠ 缺主题(广告/杂谈是噪声)——进 LLM 的簇必须
  `cluster_size ≥ 5` 且**有共享锚**(同 concept board 或同 A-1 实体);散沙不提议。
  sector_hint 不单独成锚(hint-only 簇过不了「共享锚」门=死码路径,hint 只进 evidence/prompt 特征)。
- **钉子二·四态 slug 硬去重**:提议落库前查 themes 全表(SYSTEM/USER/AUTO/ARCHIVED 四态全覆盖·
  不筛 kind/status)——撞任一态即不提;**拒(→ARCHIVED)=终态·同 slug 永不再提议**(041 UNIQUE(slug)
  为 DB 层兜底·ON CONFLICT DO NOTHING 防竞态)。同「denylist 名永不复活」哲学。
- **钉子三·命名可溯**:evidence(news_ids/concepts/entities/proposed_at/cluster_size)**全部由簇
  确定性组装、LLM 无法伪造**——LLM 只给 name/slug/description/category;抽审对拍「名字↔证据」。
- **锚过 denylist**(concept_merger_config 单一真相):junk board(周期股/权重股…)不作共享锚,
  防 C-4 从 C-0c 已 deny 的噪声 board 重聚出 junk 主题。
- **抽审闸(已解除·修复车D MP-2)**:首轮抽审 PASS → 注册周级 job(jobs.py `theme_auto_propose`·
  周日 22:00);AUTO 仍对用户不可见(_active_themes SYSTEM-only·打标不含 AUTO)、收养归人工。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Callable

from src.config.domain_env import env_int
from src.config.concept_merger_config import classify_board
from src.infrastructure.postgres import execute, fetch_all

logger = logging.getLogger(__name__)

TASK_TYPE = "theme_auto_propose"          # TASK_PROVIDER_OVERRIDE 第 4 键(DeepSeek 专线·关思考)
UNTAGGED_WINDOW_DAYS = 14                 # 周级 job 窗口(覆盖重叠一周·防边界漏)
CLUSTER_MIN_SIZE = 5                      # 钉子一:起步门槛
CLUSTER_MIN_DISTINCT_CODES = 3            # 钉子一同层(Amend 2①):单/双公司事件不成主题·LLM 前拦
THEME_AUTO_MAX_CALLS = env_int("THEME_AUTO_MAX_CALLS", 300)  # call 护栏:周级上限(env 可配·run 即周·ST-5 经 domain_env 防呆)
ENTITY_MIN_CONFIDENCE = 0.82              # A-1 实体锚门槛(同 C-1b 口径·roundup 守卫同源)
_NEWS_SAMPLE_PER_CLUSTER = 10             # prompt 标题采样上限
_WORKERS = 4                              # 簇间独立·并发提议
_CONCEPT_SOURCES = ("eastmoney_slist", "ths_f10_fallback")  # C-0b 轮次行(同 concept_merger)
# Amend 2①:market-data 噪声源(行情播报≠「没主题的新兴题材」)——untagged 池排除;
# 清单同 query.py legacy 信号播报分支(热榜/行业·个股资金流/龙虎榜)。
# 公开常量(2026-07-09 裁定包):C-1b 共现排热榜源复用同一清单(EVIDENCE-COOCCUR-HOTLIST)。
MARKET_NOISE_SOURCES = ("dragon_tiger", "eastmoney_fund_flow", "industry_fund_flow", "ths_hot")
_NOISE_SOURCES = MARKET_NOISE_SOURCES  # 模块内部/存量引用别名
# Amend 2③:noise-suffix 名级拒(同 denylist 哲学·LLM 起了噪声框架名也拦在入库外);
# contains——「电力设备资金流入与公司事件」类中缀同拦;词组级不误杀(产业链名不含这些词组)。
# 二轮抽审扩:板块调整/涨价/扰动(AI硬件相关板块调整/化工材料涨价/钨矿资源供应扰动 漏网样本)。
_THEME_NAME_NOISE = re.compile(
    r"热榜|热股|资金流入|资金流出|资金关注|资金活跃|板块热度|板块活跃|应用端活跃|板块调整|涨价|扰动"
)

_SYSTEM_PROMPT = (
    "你是 A 股新闻主题提炼助手。输入是一簇「未被任何现有主题命中」的新闻(带共享概念板块/共享实体锚"
    "与标题样本),任务是为这一簇提炼一个新闻主题。规则:"
    "1) 主题名必须**直接反映**簇的共享概念/实体,**不得引入锚外概念**"
    "(磷化工簇不得命名钨矿·反内卷簇不得命名猪肉——名字里的每个概念都要能在锚里找到);"
    "2) 名字用简洁中文**底层主题名**,不带「概念/板块/产业链」尾缀,也不得带"
    "「热榜/资金流入/板块热度/资金活跃」这类行情播报框架词(要 国产芯片,不要 国产芯片热榜——"
    "行情热度是新闻框架不是稳定主题);"
    "3) slug 用小写英文/拼音短横线形式(如 solid-state-battery);"
    "4) category 从 [产业链, 政策, 公司事件, 宏观, 市场结构] 里选;"
    "5) 若簇内容杂乱、无法提炼出与锚一致的主题,返回 {\"skip\": true}(诚实弃权·别硬造)。"
    '只返回合法 JSON:{"name":"...","slug":"...","description":"一句话","category":"...","skip":false}'
)


class ThemeProposeBudgetStop(RuntimeError):
    """LLM 预算/降级信号 → 停轮(剩余簇留下轮·非普通簇级失败)。"""


# ---------------------------------------------------------------------------
# 确定性输入:untagged news + 概念锚
# ---------------------------------------------------------------------------


def _load_untagged_news(*, window_days: int = UNTAGGED_WINDOW_DAYS, limit: int = 2000) -> list[dict[str, Any]]:
    """未被任何 theme 命中的近窗新闻(LEFT JOIN news_theme_tags 无 tag)+ A-1 实体锚聚合。

    实体锚口径同 C-1b:confidence ≥ 0.82 且 roundup 守卫(综述票不作锚)。
    """
    return fetch_all(
        # tenant-ok: 全局新闻主题提议(共享 SYSTEM 域·无用户数据)。
        """
        SELECT a.id, a.title, a.sector_hint,
               string_agg(DISTINCT sl.ts_code, ',') AS ts_codes
        FROM news_articles a
        LEFT JOIN news_theme_tags nt ON nt.news_id = a.id
        LEFT JOIN news_stock_links sl
               ON sl.news_id = a.id
              AND sl.confidence >= :entity_min_confidence
              AND (sl.metadata->>'roundup') IS DISTINCT FROM 'true'
        WHERE nt.news_id IS NULL
          AND COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
          AND NOT (COALESCE(a.source, '') = ANY(:noise_sources))
          AND COALESCE(a.published_at, a.created_at) >= now() - (CAST(:window_days AS integer) * INTERVAL '1 day')
        GROUP BY a.id
        ORDER BY a.id DESC
        LIMIT :limit
        """,
        {
            "entity_min_confidence": ENTITY_MIN_CONFIDENCE,
            "window_days": int(window_days),
            "limit": int(limit),
            "noise_sources": list(_NOISE_SOURCES),
        },
    )


def _concept_boards_by_code() -> dict[str, list[str]]:
    """ts_code → [concept board 名](C-0b 归因表·同 concept_merger LATERAL 形)。

    board 名过 denylist(classify_board 单一真相):junk board 不作共享锚——防从
    C-0c 已 deny 的噪声 board(周期股/权重股…)重聚出 junk 主题。
    """
    rows = fetch_all(
        # tenant-ok: 全局概念归属表(锚特征·非用户数据)。
        """
        SELECT sca.ts_code, elem->>'name' AS board_name
        FROM stock_concept_attributions sca,
             LATERAL jsonb_array_elements(CAST(sca.concepts AS jsonb)) AS elem
        WHERE sca.source IN (:src_main, :src_fb)
        """,
        {"src_main": _CONCEPT_SOURCES[0], "src_fb": _CONCEPT_SOURCES[1]},
    )
    out: dict[str, list[str]] = {}
    for row in rows:
        ts_code = str(row.get("ts_code") or "").upper()
        board = str(row.get("board_name") or "").strip()
        if not ts_code or not board:
            continue
        if classify_board(board)[0] == "deny":
            continue
        bucket = out.setdefault(ts_code, [])
        if board not in bucket:
            bucket.append(board)
    return out


def _split_codes(value: object) -> list[str]:
    if not value:
        return []
    return [item.strip().upper() for item in str(value).split(",") if item and item.strip()]


def _cluster_untagged(
    news_rows: list[dict[str, Any]],
    boards_by_code: dict[str, list[str]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """钉子一·确定性聚簇:按共享锚(concept board / A-1 实体)分桶 → 过 size≥5 门。

    返回 (过门簇[确定性排序], gate 统计)。纯函数(输入已加载)。
    簇形:{anchors: [(kind, value)…], news_ids: [int…], size, distinct_codes, sector_hints: {hint: n}}。
    同 news 集的桶合并(锚并列);news 集为真子集的桶被支配丢弃(超集簇信息全含);
    Amend 2①:簇内 distinct ts_code < 3 拒(单/双公司事件不成主题·金力永磁业绩预增类)。
    """
    buckets: dict[tuple[str, str], set[int]] = {}
    hints_by_news: dict[int, str] = {}
    codes_by_news: dict[int, set[str]] = {}
    for news in news_rows:
        news_id = int(news["id"])
        hint = str(news.get("sector_hint") or "")
        if hint:
            hints_by_news[news_id] = hint
        codes = _split_codes(news.get("ts_codes"))
        codes_by_news[news_id] = set(codes)
        for code in codes:
            buckets.setdefault(("entity", code), set()).add(news_id)
            for board in boards_by_code.get(code, []):
                buckets.setdefault(("concept", board), set()).add(news_id)

    stats = {"anchors_total": len(buckets), "gated_out_size": 0, "gated_out_codes": 0, "dominated": 0}
    sized = {anchor: ids for anchor, ids in buckets.items() if len(ids) >= CLUSTER_MIN_SIZE}
    stats["gated_out_size"] = len(buckets) - len(sized)

    # 同 news 集合并(锚并列)
    by_ids: dict[frozenset[int], list[tuple[str, str]]] = {}
    for anchor, ids in sized.items():
        by_ids.setdefault(frozenset(ids), []).append(anchor)
    # 真子集支配丢弃(小簇是大簇的碎片·两簇都提议=重复主题)
    id_sets = sorted(by_ids, key=len, reverse=True)
    kept_sets: list[frozenset[int]] = []
    for ids in id_sets:
        if any(ids < other for other in kept_sets):
            stats["dominated"] += 1
            continue
        kept_sets.append(ids)

    clusters: list[dict[str, Any]] = []
    for ids in kept_sets:
        distinct_codes = len(set().union(*(codes_by_news.get(i, set()) for i in ids)))
        if distinct_codes < CLUSTER_MIN_DISTINCT_CODES:
            stats["gated_out_codes"] += 1  # Amend 2①:单/双公司事件簇(个股事件≠题材)
            continue
        anchors = sorted(by_ids[ids])
        hint_counts: dict[str, int] = {}
        for news_id in ids:
            hint = hints_by_news.get(news_id)
            if hint:
                hint_counts[hint] = hint_counts.get(hint, 0) + 1
        clusters.append(
            {
                "anchors": anchors,
                "news_ids": sorted(ids),
                "size": len(ids),
                "distinct_codes": distinct_codes,
                "sector_hints": hint_counts,
            }
        )
    clusters.sort(key=lambda c: (-c["size"], c["anchors"][0]))  # 确定性全排序(大簇先)
    return clusters, stats


# ---------------------------------------------------------------------------
# LLM 提议 + 落库(四态 slug 硬门)
# ---------------------------------------------------------------------------


def _propose_prompt(cluster: dict[str, Any], titles: list[str]) -> str:
    concepts = [v for k, v in cluster["anchors"] if k == "concept"]
    entities = [v for k, v in cluster["anchors"] if k == "entity"]
    payload = {
        "shared_concepts": concepts,
        "shared_entities": entities,
        "cluster_size": cluster["size"],
        "sector_hints": cluster["sector_hints"],
        "title_samples": titles[:_NEWS_SAMPLE_PER_CLUSTER],
    }
    # prompt v3(三轮抽审):锚显式 must-reflect——LLM 从新闻推名不紧扣锚(区块链簇→AI 名)
    # 抽象规则兜不住,把锚直接钉进指令比规则硬;剩余名↔锚残留由人工收养闸兜底(不追求 100% 自动)
    anchors_text = "、".join(concepts + entities) or "(无)"
    return (
        f"本簇锚定于:{anchors_text}。主题名必须直接体现这些锚概念/实体本身,"
        "不得从新闻标题引申出锚以外的概念(锚是区块链就不得命名 AI)。\n"
        "以下是簇数据,请按系统规则提炼主题(或诚实弃权),只返回 JSON:\n"
        + json.dumps(payload, ensure_ascii=False)
    )


_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _parse_proposal(content: str | None) -> dict[str, Any] | None:
    if not content:
        return None
    match = _JSON_OBJECT_RE.search(str(content))
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9一-鿿]+", "-", str(value or "").strip().lower()).strip("-")
    return slug


def _cluster_key(anchors: list[tuple[str, str]]) -> str:
    """Amend 1·确定性簇指纹:排序后锚集合哈希——簇本来就是锚定义的、锚是确定性的;
    LLM slug 漂移无从影响(去重主门回确定性)。"""
    payload = json.dumps(sorted([kind, value] for kind, value in anchors), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _existing_cluster_keys(keys: list[str]) -> set[str]:
    """钉子二·去重主门(ledger 版·LLM 调用前):查 theme_auto_processed_clusters 处理台账——
    **覆盖全处理态**(proposed/llm_skipped/noise_name/shape_invalid/no_evidence/slug_conflict),
    撞则 skip 不烧 LLM;拒/弃权=终态·同簇永不再提议(复活只走人工显式)。
    themes.evidence.cluster_key 留作溯源、ledger 是去重单一真相。"""
    if not keys:
        return set()
    rows = fetch_all(
        # tenant-ok: 全局处理台账——只读存在性检查。
        "SELECT cluster_key FROM theme_auto_processed_clusters WHERE cluster_key = ANY(:keys)",
        {"keys": list(keys)},
    )
    return {str(row["cluster_key"]) for row in rows if row.get("cluster_key")}


def _record_processed(cluster_key: str, outcome: str) -> None:
    """Amend 1:过门簇处理后入账(无论 outcome)——degrade 类(parse 失败/LLM error/budget 停/
    护栏截断)刻意不入账 = 下轮重试(同 C-0c 批留 unassigned 哲学)。"""
    execute(
        # tenant-ok: 全局处理台账(幂等指纹·非用户数据)。
        """
        INSERT INTO theme_auto_processed_clusters (cluster_key, outcome, processed_at)
        VALUES (:cluster_key, :outcome, now())
        ON CONFLICT (cluster_key) DO NOTHING
        """,
        {"cluster_key": cluster_key, "outcome": outcome},
    )


def _insert_auto_theme(*, slug: str, name: str, category: str | None, description: str | None, evidence: dict[str, Any]) -> bool:
    rowcount = execute(
        # tenant-ok: AUTO 提议行=全局候选(user_id/family_id NULL);kind='AUTO' 对用户不可见
        # (_active_themes/list_themes 的 SYSTEM/user 过滤天然排除),收养(→SYSTEM)归 admin 端点。
        """
        INSERT INTO themes (slug, name, category, description, kind, status, evidence)
        VALUES (:slug, :name, :category, :description, 'AUTO', 'ACTIVE', CAST(:evidence AS jsonb))
        ON CONFLICT (slug) DO NOTHING
        """,
        {
            "slug": slug,
            "name": name,
            "category": category,
            "description": description,
            "evidence": json.dumps(evidence, ensure_ascii=False),
        },
    )
    return bool(rowcount)


def _default_llm_call(llm_profile_id: int | None) -> Callable[[str], str] | None:
    """走 llm_service.chat(task_type=theme_auto_propose·DeepSeek 专线经 TASK_PROVIDER_OVERRIDE·
    system 覆盖模板·照 ir_record 形制);profile 缺 → None(诚实 skip)。"""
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
                llm_profile_id=llm_profile_id,
                max_tokens=1200,  # 回落 System profile 时的输出上限;DeepSeek 专线由 override extra 4096 覆盖
            )
        )
        if out.get("llm_degraded"):
            raise ThemeProposeBudgetStop(str(out.get("degraded_reason") or "llm budget exceeded"))
        return str(out.get("content") or "")

    return call


def _titles_by_news_id(news_rows: list[dict[str, Any]]) -> dict[int, str]:
    return {int(row["id"]): str(row.get("title") or "") for row in news_rows}


def run_theme_auto_propose(
    llm_call: Callable[[str], str] | None = None,
    *,
    llm_profile_id: int | None = None,
    max_calls: int = THEME_AUTO_MAX_CALLS,
    window_days: int = UNTAGGED_WINDOW_DAYS,
) -> dict[str, Any]:
    """C-4 子一入口(修复车D MP-2:首轮抽审 PASS → 周级 job `theme_auto_propose` 每周日 22:00 调本函数;收养仍归人工)。"""
    if llm_call is None:
        llm_call = _default_llm_call(llm_profile_id)
        if llm_call is None:
            return {"skipped": True, "reason": "no llm profile", "proposed": 0}  # 诚实 skip 不造假

    news_rows = _load_untagged_news(window_days=window_days)
    if not news_rows:
        return {"skipped": True, "reason": "近窗无 untagged news", "proposed": 0}
    boards_by_code = _concept_boards_by_code()
    clusters, gate_stats = _cluster_untagged(news_rows, boards_by_code)
    titles = _titles_by_news_id(news_rows)

    proposed = 0
    skipped_slug: list[str] = []
    llm_skipped: list[str] = []
    noise_rejected: list[dict[str, Any]] = []
    shape_rejected: list[str] = []
    no_evidence_rejected: list[str] = []
    degrade_reasons: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []

    # Amend 1·去重主门(确定性·LLM 调用前):过门簇先算 cluster_key 查四态——
    # 撞则 skip 不烧 LLM;同簇二轮在此被挡、slug 漂移无从发生(slug UNIQUE 降为 DB 兜底)
    for cluster in clusters:
        cluster["cluster_key"] = _cluster_key(cluster["anchors"])
    existing_keys = _existing_cluster_keys([c["cluster_key"] for c in clusters])
    skipped_cluster: list[str] = sorted(c["cluster_key"] for c in clusters if c["cluster_key"] in existing_keys)
    fresh = [c for c in clusters if c["cluster_key"] not in existing_keys]

    todo = fresh[: max(0, int(max_calls))]
    if len(fresh) > len(todo):
        degrade_reasons.append(
            {"stage": "call_guard", "reason": f"call 护栏({max_calls})截断·剩 {len(fresh) - len(todo)} 簇留下轮"}
        )

    def _propose(cluster: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        cluster_titles = [titles[i] for i in cluster["news_ids"] if i in titles]
        return cluster, _parse_proposal(llm_call(_propose_prompt(cluster, cluster_titles)))

    budget_stopped = False
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        futures = {pool.submit(_propose, cluster): cluster for cluster in todo}
        for future in as_completed(futures):
            cluster = futures[future]
            anchor_label = "/".join(v for _, v in cluster["anchors"][:3])
            try:
                cluster, parsed = future.result()
            except ThemeProposeBudgetStop as exc:
                if not budget_stopped:
                    budget_stopped = True
                    degrade_reasons.append({"stage": "budget", "reason": str(exc)[:200]})
                continue
            except Exception as exc:  # noqa: BLE001 - 簇级失败隔离(该簇留下轮)
                degrade_reasons.append({"stage": "propose", "cluster": anchor_label, "reason": str(exc)[:200]})
                continue
            if parsed is None:
                degrade_reasons.append({"stage": "parse", "cluster": anchor_label, "reason": "llm 输出不可解析"})
                continue  # degrade:不入账·下轮重试
            if parsed.get("skip"):
                llm_skipped.append(anchor_label)  # LLM 诚实弃权(簇杂乱·规则 5)
                _record_processed(cluster["cluster_key"], "llm_skipped")  # 弃权=终态·不重烧
                continue
            name = str(parsed.get("name") or "").strip()
            slug = _normalize_slug(str(parsed.get("slug") or ""))
            if not name or not slug:
                # 终态拒绝(缺 name/slug 不入库·已入 ledger 不重烧)·非 degrade(不变式:终态不算 degrade)
                shape_rejected.append(anchor_label)
                _record_processed(cluster["cluster_key"], "shape_invalid")
                continue
            if _THEME_NAME_NOISE.search(name):
                # Amend 2③:noise-suffix 名级拒——热榜/资金流框架名不是稳定主题,LLM 起了也拦在入库外;
                # 终态拒绝(同 llm_skipped/slug_conflict 平级)·非 degrade——degrade 只留瞬态(budget/LLM error/parse)
                noise_rejected.append({"cluster": anchor_label, "name": name[:40]})
                _record_processed(cluster["cluster_key"], "noise_name")
                continue
            concepts = [v for k, v in cluster["anchors"] if k == "concept"]
            entities = [v for k, v in cluster["anchors"] if k == "entity"]
            if not concepts and not entities:
                # 防御:过门簇必有锚——无据不入(evidence 空 = 名字不可溯,钉子三红线);
                # 终态拒绝(已入 ledger)·非 degrade(不变式:终态不算 degrade)
                no_evidence_rejected.append(anchor_label)
                _record_processed(cluster["cluster_key"], "no_evidence")
                continue
            # 钉子三:evidence 全部由簇确定性组装(LLM 无法伪造)·抽审对拍「名字↔证据」;
            # cluster_key 随 evidence 落库 = 下轮四态去重的确定性指纹
            evidence = {
                "news_ids": cluster["news_ids"],
                "concepts": concepts,
                "entities": entities,
                "proposed_at": datetime.now().isoformat(timespec="seconds"),
                "cluster_size": cluster["size"],
                "cluster_key": cluster["cluster_key"],
            }
            if not _insert_auto_theme(
                slug=slug, name=name, category=str(parsed.get("category") or "") or None,
                description=str(parsed.get("description") or "") or None, evidence=evidence,
            ):
                skipped_slug.append(slug)  # DB 兜底:UNIQUE(slug) ON CONFLICT DO NOTHING(主门在 ledger)
                _record_processed(cluster["cluster_key"], "slug_conflict")
                continue
            proposed += 1
            _record_processed(cluster["cluster_key"], "proposed")
            proposals.append({"slug": slug, "name": name, "category": parsed.get("category"),
                              "description": parsed.get("description"), "evidence": evidence})

    return {
        "skipped": False,
        "untagged_news": len(news_rows),
        "clusters_gated": len(clusters),
        "gate_stats": gate_stats,
        "llm_calls": len(todo),
        "proposed": proposed,
        "llm_skipped": llm_skipped,
        "noise_name_rejected": noise_rejected,  # 终态拒绝(行情框架名·已入 ledger)·非 degrade
        "shape_invalid_rejected": shape_rejected,  # 终态拒绝(缺 name/slug·已入 ledger)·非 degrade
        "no_evidence_rejected": no_evidence_rejected,  # 终态拒绝(防御:无锚无据·已入 ledger)·非 degrade
        "skipped_cluster_exists": skipped_cluster,  # Amend 1:确定性主门命中(LLM 前·零 call)
        "skipped_slug_conflict": sorted(skipped_slug),  # DB 兜底命中(UNIQUE(slug))
        "degraded": bool(degrade_reasons),
        "degrade_reasons": degrade_reasons,
        # 抽审包(首轮报架构师:名字↔证据对拍/乱名/漏簇三查;不 auto-live·收养走 admin 端点[子二])
        "review_package": {"proposals": proposals},
    }
