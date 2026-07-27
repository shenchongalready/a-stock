"""A-1 新闻-股票实体关联 · 名称通道核心(词典/多模式匹配/重叠消解/歧义分流/roundup/消歧预算)。

spec = A-1 定稿(①-⑨ 裁定·原 PRODUCT-PLAN-2026H2-BACKEND.md §二 A-1,2026-07-08 文档收敛后
见归档 docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md 或 git 历史;任务终态在 BACKEND-MASTER §四):
- 词典 = stock_metadata 的 name + aliases[] 全部条目(④);AC=pyahocorasick、缺则纯 Python 自动回退。
- ① 最长匹配优先:同一位置区间重叠命中取最长者、吞掉被覆盖短命中。
- ② 停用词只挡非简称修饰 token(孤立"中国"/"科技"/"ST");真实简称但常用词(太阳能/人民网/东方)
  → 歧义通道(0.55+ambiguous_unresolved 待 LLM 消歧)、不绝对排除;词典必收「ST摩登」原形。
- ⑨ confidence:唯一名命中 0.85;LLM 消歧确认 0.82;超预算未消歧 0.55+ambiguous_unresolved。
- ⑤ 单文命中 > K(=8) → 全部链接降一档 + metadata.roundup=true(综述降噪)。
- ⑥ metadata 带 {hit_field, hit_count}。
- ③ 回填 upsert 冲突键 (news_id,ts_code[,relation_type恒mentioned]);已存在更高 confidence 严禁覆盖。
- ⑦ LLM 消歧 500/日;预算内先回扫近 3 天 ambiguous_unresolved 存量、再消化新量。
写入热路径**不调 LLM**(歧义先落 0.55 待每日任务升级)。无迁移(news_stock_links 现列齐)。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import text

from src.config.llm_protocol_config import thinking_disabled_extra

logger = logging.getLogger(__name__)

try:  # AC 首选;环境缺包自动回退纯 Python(当前 venv 未装 → 回退是真实主路径)
    import ahocorasick  # type: ignore

    _HAS_AC = True
except ImportError:  # pragma: no cover - 环境相关
    ahocorasick = None  # type: ignore
    _HAS_AC = False


# ── ② 停用词:只挡"非简称的孤立修饰 token"(这些词永不该单独成链接) ──
STOP_MODIFIER_TOKENS = {
    "中国", "科技", "银行", "集团", "控股", "股份", "证券", "保险", "能源", "汽车",
    "医药", "电子", "国际", "发展", "实业", "环保", "智能", "数字", "金融", "地产",
    "ST", "*ST", "A股", "B股", "新股", "次新",
}

# ── ② 真实简称但为常用词 → 进歧义通道(不排除·spec 例三 + 常见泛名) ──
AMBIGUOUS_COMMON_NAMES = {
    "太阳能",  # 000591
    "人民网",  # 603000
    "东方",    # 600811
    "长城", "南方", "西部", "中原", "海洋", "国安", "凤凰", "长江",
}

# ── A-1-FIX 平台名 gate(准确率命门):上市公司同名资讯平台,平台语境 → 抑制不链 ──
# 真库 gate 抓到:「进入同花顺热榜」1176 行误链 300033——平台当股票。非平台语境仍正常链(同花顺发财报)。
PLATFORM_ENTITY_NAMES = {
    "同花顺",   # 300033
    "东方财富",  # 300059
    "大智慧",   # 601519
    "通达信", "雪球", "指南针", "财联社",
}
_PLATFORM_SUFFIXES = ("热榜", "榜单", "榜", "网", "平台", "APP", "App", "app", "软件", "客户端", "资讯", "财经", "行情", "数据中心")
_PLATFORM_PREFIXES = ("进入", "登上", "上榜", "冲上", "荣登", "登顶")
# 文章 source 即该平台 feed(如 ths_hot)→ 平台名大概率是渠道署名、非标的
PLATFORM_SOURCE_HINTS = {
    "同花顺": ("ths", "10jqka", "同花顺"),
    "东方财富": ("eastmoney", "东方财富"),
    "大智慧": ("大智慧",),
    "通达信": ("tdx", "通达信"),
    "雪球": ("xueqiu", "雪球"),
    "指南针": ("指南针",),
    "财联社": ("cls", "财联社"),
}


def _is_platform_context(text_value: str, start: int, end: int, name: str, source: str | None) -> bool:
    """平台语境三判:(a) 命中后紧跟平台后缀;(b) 文章 source 即该平台 feed;(c) 前置「进入/登上…」。"""
    after = text_value[end : end + 4]
    if any(after.startswith(sfx) for sfx in _PLATFORM_SUFFIXES):
        return True
    before = text_value[max(0, start - 4) : start]
    if any(before.endswith(pfx) for pfx in _PLATFORM_PREFIXES):
        return True
    src = str(source or "").lower()
    if src and any(hint.lower() in src for hint in PLATFORM_SOURCE_HINTS.get(name, ())):
        return True
    return False

CONF_UNIQUE_NAME = 0.85   # ⑨ 唯一名(简称/别名)命中
CONF_LLM_CONFIRMED = 0.82  # ⑨ LLM 消歧确认(< 唯一名)
CONF_AMBIGUOUS = 0.55      # ⑨ 歧义未消(超预算/待消化)
ROUNDUP_K = 8              # ⑤ 单文命中标的数阈值
DISAMBIG_DAILY_BUDGET = 500  # ⑦ LLM 消歧每日预算
DISAMBIG_BACKFILL_DAYS = 3   # ⑦ 回补近 N 天存量

# ⑤ 降一档表(全通道·0.55 已是底)
_ROUNDUP_DOWNGRADE = {0.98: 0.85, 0.95: 0.85, 0.85: 0.72, 0.82: 0.72, 0.72: 0.55, 0.55: 0.55}


# ---------------------------------------------------------------------------
# 词典(④ name + aliases[] 全纳)
# ---------------------------------------------------------------------------


def build_name_dictionary(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """[{ts_code,name,aliases}] → {名称: {codes:[ts_code..], ambiguous:bool}}。

    入典:name + aliases[] 每条;挡:空/len<2/纯数字/停用修饰词(裸"ST"/"*ST"也挡、
    「ST摩登」原形必收);AMBIGUOUS_COMMON_NAMES 或一名多股 → ambiguous=True。
    """
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        ts_code = str(row.get("ts_code") or "").strip().upper()
        if not ts_code:
            continue
        names: list[str] = []
        if row.get("name"):
            names.append(str(row["name"]).strip())
        aliases = row.get("aliases")
        if isinstance(aliases, str):
            try:
                aliases = json.loads(aliases)
            except (TypeError, ValueError):
                aliases = []
        for alias in aliases if isinstance(aliases, list) else []:
            token = str(alias or "").strip()
            if token:
                names.append(token)
        for name in names:
            if len(name) < 2 or name.isdigit() or name in STOP_MODIFIER_TOKENS:
                continue
            entry = out.setdefault(name, {"codes": [], "ambiguous": name in AMBIGUOUS_COMMON_NAMES})
            if ts_code not in entry["codes"]:
                entry["codes"].append(ts_code)
            if len(entry["codes"]) > 1:
                entry["ambiguous"] = True  # 一名多股 → 歧义
    return out


# ---------------------------------------------------------------------------
# 匹配器(AC 首选 · 纯 Python 回退)+ ① 重叠消解
# ---------------------------------------------------------------------------


class NameMatcher:
    """多模式串匹配:pyahocorasick 可用则 AC,否则纯 Python str.find 全位置扫描(正确性等价)。"""

    def __init__(self, names: list[str]):
        self._names = [n for n in names if n]
        self._automaton = None
        if _HAS_AC and self._names:
            automaton = ahocorasick.Automaton()
            for name in self._names:
                automaton.add_word(name, name)
            automaton.make_automaton()
            self._automaton = automaton

    @property
    def backend(self) -> str:
        return "ahocorasick" if self._automaton is not None else "python"

    def find_all(self, text_value: str) -> list[tuple[int, int, str]]:
        """全部命中 → [(start, end_exclusive, name)](未消解重叠)。"""
        if not text_value or not self._names:
            return []
        hits: list[tuple[int, int, str]] = []
        if self._automaton is not None:
            for end_idx, name in self._automaton.iter(text_value):
                start = end_idx - len(name) + 1
                hits.append((start, end_idx + 1, name))
        else:
            for name in self._names:
                pos = text_value.find(name)
                while pos != -1:
                    hits.append((pos, pos + len(name), name))
                    pos = text_value.find(name, pos + 1)
        return hits


def resolve_overlaps(hits: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """① 最长匹配优先:长度降序(等长按 start 升序)贪心选不重叠区间、吞掉被覆盖短命中。"""
    chosen: list[tuple[int, int, str]] = []
    for start, end, name in sorted(hits, key=lambda h: (-(h[1] - h[0]), h[0])):
        if all(end <= s or start >= e for s, e, _ in chosen):
            chosen.append((start, end, name))
    return sorted(chosen, key=lambda h: h[0])


# ---------------------------------------------------------------------------
# 名称通道抽取(⑤⑥⑨)
# ---------------------------------------------------------------------------

_FIELD_PRIORITY = ("title", "summary", "content")


def extract_name_links(
    row: dict[str, Any],
    matcher: NameMatcher,
    dictionary: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """名称通道:title/summary/content 逐字段匹配+重叠消解 → 链接候选。

    唯一名 → text_name 0.85;歧义(常用词简称/一名多股)→ text_name 0.55 +
    metadata.ambiguous_unresolved(待每日 LLM 消歧升 0.82·热路径不调 LLM)。
    ⑥ metadata={hit_field: 首个命中字段(title>summary>content), hit_count: 全字段总次数}。
    """
    source = row.get("source")
    per_name: dict[str, dict[str, Any]] = {}
    for field in _FIELD_PRIORITY:
        text_value = str(row.get(field) or "")
        if not text_value:
            continue
        for start, end, name in resolve_overlaps(matcher.find_all(text_value)):
            if name in PLATFORM_ENTITY_NAMES and _is_platform_context(text_value, start, end, name, source):
                continue  # A-1-FIX:平台语境(热榜/feed 署名/进入…)→ 抑制不链;非平台语境(发财报)正常
            stat = per_name.setdefault(name, {"hit_field": field, "hit_count": 0})
            stat["hit_count"] += 1

    links: list[dict[str, Any]] = []
    for name, stat in per_name.items():
        entry = dictionary.get(name)
        if not entry or not entry["codes"]:
            continue
        ambiguous = bool(entry["ambiguous"]) or len(entry["codes"]) > 1
        metadata: dict[str, Any] = {"hit_field": stat["hit_field"], "hit_count": stat["hit_count"]}
        if ambiguous:
            metadata["ambiguous_unresolved"] = True
            metadata["candidates"] = list(entry["codes"])
        for ts_code in (entry["codes"] if ambiguous else entry["codes"][:1]):
            links.append(
                {
                    "ts_code": ts_code,
                    "match_method": "text_name",
                    "confidence": CONF_AMBIGUOUS if ambiguous else CONF_UNIQUE_NAME,
                    "matched_text": name,
                    "metadata": dict(metadata),
                }
            )
    return sorted(links, key=lambda l: l["ts_code"])


def apply_roundup(links: list[dict[str, Any]], *, k: int = ROUNDUP_K) -> list[dict[str, Any]]:
    """⑤ 综述降噪:单文命中标的数 > K → 全部链接降一档 + metadata.roundup=true(原地返回新 list)。"""
    if len({l["ts_code"] for l in links}) <= k:
        return links
    out = []
    for link in links:
        meta = dict(link.get("metadata") or {})
        meta["roundup"] = True
        out.append(
            {
                **link,
                "confidence": _ROUNDUP_DOWNGRADE.get(round(float(link["confidence"]), 2), CONF_AMBIGUOUS),
                "metadata": meta,
            }
        )
    return out


# ---------------------------------------------------------------------------
# ③ 幂等 upsert(回填/增量·不降级)
# ---------------------------------------------------------------------------


def upsert_links_no_downgrade(
    session: Any,
    *,
    news_id: int,
    links: list[dict[str, Any]],
    source: str | None = None,
    stock_names: dict[str, str] | None = None,
) -> int:
    """名称通道回填 upsert:冲突键 (news_id, ts_code, relation_type='mentioned' 恒定 ≡ spec (news_id,ts_code));
    **已存在更高(或等)confidence 时不覆盖**(WHERE 现有 < EXCLUDED·禁 0.95 被刷成 0.85 倒退)。"""
    written = 0
    for link in links:
        session.execute(
            text(
                """
                INSERT INTO news_stock_links (
                    news_id, ts_code, stock_name, relation_type, match_method,
                    confidence, matched_text, source, metadata
                )
                VALUES (
                    :news_id, :ts_code, :stock_name, 'mentioned', :match_method,
                    :confidence, :matched_text, :source, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (news_id, ts_code, relation_type) DO UPDATE SET
                    stock_name = COALESCE(EXCLUDED.stock_name, news_stock_links.stock_name),
                    match_method = EXCLUDED.match_method,
                    confidence = EXCLUDED.confidence,
                    matched_text = EXCLUDED.matched_text,
                    -- K45-F4:channels 恒记不变式跨写口——原 metadata = EXCLUDED.metadata 整覆盖丢旧
                    -- channels;改并集(仿 targeted 写口:旧 channels 或以旧 match_method bootstrap ∪ 新)
                    metadata = COALESCE(EXCLUDED.metadata, '{}'::jsonb)
                               || jsonb_build_object(
                                    'channels',
                                    (
                                        SELECT jsonb_agg(DISTINCT channel)
                                        FROM jsonb_array_elements_text(
                                            COALESCE(news_stock_links.metadata->'channels',
                                                     to_jsonb(ARRAY[news_stock_links.match_method]))
                                            || COALESCE(EXCLUDED.metadata->'channels',
                                                        to_jsonb(ARRAY[EXCLUDED.match_method]))
                                        ) AS t(channel)
                                    )
                                  )
                WHERE news_stock_links.confidence < EXCLUDED.confidence
                """
            ),
            {
                "news_id": news_id,
                "ts_code": link["ts_code"],
                "stock_name": (stock_names or {}).get(link["ts_code"]),
                "match_method": link["match_method"],
                "confidence": link["confidence"],
                "matched_text": link.get("matched_text"),
                "source": source,
                # K45-F4:新插行 channels 以本通道 bootstrap(channels 覆盖率承重·P-16 0.0285% 病灶)
                "metadata": json.dumps(
                    {"channels": [link["match_method"]], **(link.get("metadata") or {})},
                    ensure_ascii=False,
                    default=str,
                ),
            },
        )
        written += 1
    return written


# ---------------------------------------------------------------------------
# ⑦ LLM 消歧:预算计划(纯函数)+ 执行(注入 llm_call)
# ---------------------------------------------------------------------------


def plan_disambiguation_batch(
    *,
    backlog: list[dict[str, Any]],
    fresh: list[dict[str, Any]],
    budget_remaining: int,
) -> list[dict[str, Any]]:
    """⑦ 预算内**先回扫近 3 天存量(backlog)、再消化新量(fresh)**,截断到 budget_remaining。"""
    if budget_remaining <= 0:
        return []
    return (list(backlog) + list(fresh))[: int(budget_remaining)]


def disambiguate_one(
    article: dict[str, Any],
    *,
    matched_text: str,
    candidates: list[str],
    llm_call: Callable[[str], str],
) -> dict[str, Any]:
    """单条消歧:LLM 从 candidates 选 ts_code 或 none。

    确认 → {resolved: ts_code, confidence: 0.82(⑨·< 唯一名)};非标的/无法判定 → {resolved: None}。
    llm_call 注入(prod=LLMClient 包装·metering 记 llm_usage_records;测试=fake)。
    """
    prompt = json.dumps(
        {
            "news": {"title": article.get("title"), "summary": article.get("summary")},
            "matched_text": matched_text,
            "candidates": candidates,
            "instruction": '这段新闻里的 matched_text 指哪只股票?只答 JSON: {"ts_code": "<candidates 之一>"} 或 {"ts_code": null}',
        },
        ensure_ascii=False,
    )
    try:
        raw = llm_call(prompt)
        parsed = json.loads(str(raw).strip().removeprefix("```json").removesuffix("```").strip())
        resolved = parsed.get("ts_code")
    except Exception as exc:  # noqa: BLE001 - LLM 失败 → 保持未消歧(不造假)
        logger.warning("entity disambiguation llm failed: %s", exc)
        return {"resolved": None, "error": str(exc)[:200]}
    if resolved and str(resolved).upper() in {c.upper() for c in candidates}:
        return {"resolved": str(resolved).upper(), "confidence": CONF_LLM_CONFIRMED}
    return {"resolved": None}


def run_entity_disambiguation(
    *,
    llm_call: Callable[[str], str],
    fetch_pending: Callable[[int], list[dict[str, Any]]],
    count_today_used: Callable[[], int],
    apply_resolution: Callable[[dict[str, Any], dict[str, Any]], None],
    daily_budget: int = DISAMBIG_DAILY_BUDGET,
) -> dict[str, Any]:
    """每日消歧任务:预算=daily_budget-今日已用;backlog(近 3 天存量)优先。

    fetch_pending(backfill_days) → 待消歧行(含 article 字段+matched_text+candidates,
    **按 published_at 升序=存量在前**);apply_resolution(row, outcome) 落库(确认升 0.82/
    否定删链接);全部依赖注入 → DB-free 可测,真库行为归 Codex gate。
    """
    used = int(count_today_used() or 0)
    remaining = max(0, int(daily_budget) - used)
    if remaining <= 0:
        return {"processed": 0, "resolved": 0, "budget_exhausted": True, "used_today": used}
    pending = fetch_pending(DISAMBIG_BACKFILL_DAYS) or []
    batch = pending[:remaining]
    resolved_n = 0
    for row in batch:
        outcome = disambiguate_one(
            row,
            matched_text=str(row.get("matched_text") or ""),
            candidates=[str(c) for c in (row.get("candidates") or [])],
            llm_call=llm_call,
        )
        apply_resolution(row, outcome)
        if outcome.get("resolved"):
            resolved_n += 1
    return {
        "processed": len(batch),
        "resolved": resolved_n,
        "budget_exhausted": len(pending) > remaining,
        "used_today": used,
        "pending_left": max(0, len(pending) - len(batch)),
    }


# ---------------------------------------------------------------------------
# 词典/匹配器 进程级缓存(回填批量循环不重建)
# ---------------------------------------------------------------------------

_CACHE: dict[str, Any] = {"dictionary": None, "matcher": None, "built_at": None}


def get_name_matcher(session: Any) -> tuple[NameMatcher, dict[str, dict[str, Any]]]:
    """惰性构建 name 词典+匹配器(进程级缓存·词典日频变化 reset 即可)。"""
    if _CACHE["matcher"] is None:
        rows = (
            session.execute(
                text("SELECT ts_code, name, aliases FROM stock_metadata WHERE ts_code IS NOT NULL")
            )
            .mappings()
            .all()
        )
        dictionary = build_name_dictionary([dict(r) for r in rows])
        _CACHE["dictionary"] = dictionary
        _CACHE["matcher"] = NameMatcher(list(dictionary.keys()))
        _CACHE["built_at"] = datetime.now().isoformat(timespec="seconds")
        logger.info(
            "news entity name dictionary built: %d names backend=%s",
            len(dictionary),
            _CACHE["matcher"].backend,
        )
    return _CACHE["matcher"], _CACHE["dictionary"]


def reset_name_matcher_cache() -> None:
    _CACHE.update({"dictionary": None, "matcher": None, "built_at": None})


# ---------------------------------------------------------------------------
# 消歧任务真库组装(handler 入口·纯逻辑在 run_entity_disambiguation·真库行为归 Codex gate)
# ---------------------------------------------------------------------------


def _fetch_pending_ambiguous(session: Any, backfill_days: int) -> list[dict[str, Any]]:
    """待消歧链接:ambiguous_unresolved=true、近 N 天、当日未尝试;published_at 升序=⑦ 存量(backlog)在前。"""
    rows = (
        session.execute(
            text(
                """
                SELECT l.id AS link_id, l.news_id, l.ts_code, l.matched_text, l.metadata,
                       a.title, a.summary
                FROM news_stock_links l
                JOIN news_articles a ON a.id = l.news_id
                WHERE l.metadata->>'ambiguous_unresolved' = 'true'
                  AND COALESCE(l.metadata->>'last_attempt_at', '') < :today_start
                  AND a.published_at >= now() - make_interval(days => :days)
                ORDER BY a.published_at ASC
                LIMIT 2000
                """
            ),
            {"days": int(backfill_days), "today_start": datetime.now().date().isoformat()},
        )
        .mappings()
        .all()
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        meta = r.get("metadata") or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except (TypeError, ValueError):
                meta = {}
        out.append({**dict(r), "candidates": meta.get("candidates") or [r["ts_code"]]})
    return out


def _count_disambiguated_today(session: Any) -> int:
    """今日已烧预算 = 今日已裁定(disambiguated_at)+ 今日已尝试未果(last_attempt_at)。"""
    today = datetime.now().date().isoformat()
    return int(
        session.execute(
            text(
                """
                SELECT count(*) FROM news_stock_links
                WHERE metadata->>'disambiguated_at' >= :today OR metadata->>'last_attempt_at' >= :today
                """
            ),
            {"today": today},
        ).scalar()
        or 0
    )


def _apply_resolution(session: Any, row: dict[str, Any], outcome: dict[str, Any]) -> None:
    """确认 → 0.82/match_method='llm'/去 ambiguous;LLM 判非 → 留 0.55+llm_rejected(可审计·下游滤);
    错误 → 仅记 last_attempt_at(当日不重烧)。全部不删行=预算计数精确+可追溯。"""
    now_iso = datetime.now().isoformat(timespec="seconds")
    resolved = outcome.get("resolved")
    if resolved and str(resolved) == str(row.get("ts_code")):
        session.execute(
            text(
                """
                UPDATE news_stock_links
                SET confidence = :conf, match_method = 'llm',
                    metadata = (COALESCE(metadata, '{}'::jsonb) - 'ambiguous_unresolved')
                               || jsonb_build_object('disambiguated_at', CAST(:now AS text), 'llm_resolved', true)
                WHERE id = :link_id
                """
            ),
            {"conf": CONF_LLM_CONFIRMED, "now": now_iso, "link_id": row["link_id"]},
        )
    elif outcome.get("error"):
        session.execute(
            text(
                """
                UPDATE news_stock_links
                SET metadata = COALESCE(metadata, '{}'::jsonb)
                               || jsonb_build_object('last_attempt_at', CAST(:now AS text))
                WHERE id = :link_id
                """
            ),
            {"now": now_iso, "link_id": row["link_id"]},
        )
    else:  # LLM 明确判非本股(或选了同名的另一只) → 本行标 rejected、不升不删
        session.execute(
            text(
                """
                UPDATE news_stock_links
                SET metadata = (COALESCE(metadata, '{}'::jsonb) - 'ambiguous_unresolved')
                               || jsonb_build_object('disambiguated_at', CAST(:now AS text), 'llm_rejected', true)
                WHERE id = :link_id
                """
            ),
            {"now": now_iso, "link_id": row["link_id"]},
        )


def run_entity_disambiguation_db(
    *,
    daily_budget: int = DISAMBIG_DAILY_BUDGET,
    llm_profile_id: int | None = None,
) -> dict[str, Any]:
    """每日消歧任务入口(真库):LLM profile 缺 → 诚实 skip 不造假;预算/回补语义在 run_entity_disambiguation。"""
    from src.infrastructure.llm_client import LLMClient
    from src.infrastructure.postgres import session_scope
    from src.services.ops import config_service

    runtime_profile = config_service.get_llm_runtime_profile(None, llm_profile_id)
    if not runtime_profile:
        return {"skipped": True, "reason": "no llm profile", "processed": 0}

    client = LLMClient(
        base_url=runtime_profile["base_url"],
        api_key=runtime_profile["api_key"],
        model=runtime_profile["model"],
        timeout=int(runtime_profile["timeout_seconds"]),
        max_retries=int(runtime_profile["max_retries"]),
    )

    def llm_call(prompt: str) -> str:
        # BUG-002 修:chat 返 LLMResponse 对象——直接 return 会让下游 json.loads(str(raw))
        # 解析 repr 必失败 → 每条歧义恒走 except「保持未消歧」= 消歧任务静默全败;取 .content。
        return client.chat(
            [
                {"role": "system", "content": "你判断 A 股新闻中的名称指哪只股票。只返回 JSON。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=100,
            extra=thinking_disabled_extra(runtime_profile.get("model")),
            metering_context={"feature": "news_entity_disambiguation", "task_type": "news.entity_disambiguation"},
        ).content

    with session_scope() as session:
        return run_entity_disambiguation(
            llm_call=llm_call,
            fetch_pending=lambda days: _fetch_pending_ambiguous(session, days),
            count_today_used=lambda: _count_disambiguated_today(session),
            apply_resolution=lambda row, outcome: _apply_resolution(session, row, outcome),
            daily_budget=daily_budget,
        )
