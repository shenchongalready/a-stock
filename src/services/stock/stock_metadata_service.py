from __future__ import annotations

import json
import logging
from typing import Any

from src.services.shared.ts_code import code_to_ts_code
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_val
from src.infrastructure.sql_identifiers import require_columns

logger = logging.getLogger(__name__)


PUBLIC_COLUMN_NAMES = (
    "ts_code",
    "symbol",
    "name",
    "area",
    "industry",
    "market",
    "list_date",
    "status",
    "sw_industry_l1",
    "sw_industry_l2",
    "sw_industry_l3",
    "aliases",
    "concepts",
    "concept_count",
    "leadership",
    "popularity_tag",
    "is_leader",
    "leader_concepts",
    "source",
    "fetched_at",
    "metadata",
    "created_at",
    "updated_at",
)
PUBLIC_COLUMNS = ", ".join(require_columns("stock_metadata", PUBLIC_COLUMN_NAMES, allowed=PUBLIC_COLUMN_NAMES))


def _dict(row: Any) -> dict[str, Any]:
    return dict(row._mapping if hasattr(row, "_mapping") else row)


def normalize_ts_code(ts_code: str) -> str:
    # ST-2 R1(案 B 裁定):规范 PK 解析器收裸码补后缀——裸 000001 不再静默查空
    return code_to_ts_code(ts_code)


def _json_loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(str(value))
    except Exception:
        return default


def _clean_text(value: Any) -> str | None:
    text_value = str(value or "").strip()
    return text_value or None


def normalize_metadata_rows(stock_rows: list[dict[str, Any]], concept_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    concepts_by_code = {str(row["ts_code"]).upper(): row for row in concept_rows if row.get("ts_code")}
    output: list[dict[str, Any]] = []
    seen: set[str] = set()

    for stock in stock_rows:
        ts_code = str(stock.get("ts_code") or "").upper()
        if not ts_code:
            continue
        seen.add(ts_code)
        concept = concepts_by_code.get(ts_code, {})
        concepts = _json_loads(concept.get("concepts"), [])
        leadership = _json_loads(concept.get("leadership"), {})
        aliases = _json_loads(stock.get("aliases"), [])
        leader_concepts = leadership.get("leader_concepts") if isinstance(leadership, dict) else []

        output.append(
            {
                "ts_code": ts_code,
                "symbol": _clean_text(stock.get("symbol")),
                "name": _clean_text(concept.get("stock_name")) or _clean_text(stock.get("name")) or ts_code,
                "area": _clean_text(stock.get("area")),
                "industry": (
                    _clean_text(concept.get("industry"))
                    or _clean_text(stock.get("sw_industry_l1"))
                    or _clean_text(stock.get("industry"))
                ),
                "market": _clean_text(stock.get("market")),
                "list_date": stock.get("list_date"),
                "status": _clean_text(stock.get("status")),
                "sw_industry_l1": _clean_text(stock.get("sw_industry_l1")),
                "sw_industry_l2": _clean_text(stock.get("sw_industry_l2")),
                "sw_industry_l3": _clean_text(stock.get("sw_industry_l3")),
                "aliases": aliases if isinstance(aliases, list) else [],
                "concepts": concepts if isinstance(concepts, list) else [],
                "concept_count": len(concepts) if isinstance(concepts, list) else 0,
                "leadership": leadership if isinstance(leadership, dict) else {},
                "popularity_tag": leadership.get("popularity_tag") if isinstance(leadership, dict) else None,
                "is_leader": bool(leadership.get("is_leader")) if isinstance(leadership, dict) else False,
                "leader_concepts": leader_concepts if isinstance(leader_concepts, list) else [],
                "source": _clean_text(concept.get("source")) or "stock_basic",
                "fetched_at": concept.get("fetched_at"),
                "metadata": {"source": "stock_metadata_service", "concept_source_present": bool(concept)},
            }
        )

    for ts_code, concept in concepts_by_code.items():
        if ts_code in seen:
            continue
        concepts = _json_loads(concept.get("concepts"), [])
        leadership = _json_loads(concept.get("leadership"), {})
        leader_concepts = leadership.get("leader_concepts") if isinstance(leadership, dict) else []
        output.append(
            {
                "ts_code": ts_code,
                "symbol": ts_code.split(".", 1)[0],
                "name": _clean_text(concept.get("stock_name")) or ts_code,
                "area": None,
                "industry": _clean_text(concept.get("industry")),
                "market": None,
                "list_date": None,
                "status": None,
                "sw_industry_l1": None,
                "sw_industry_l2": None,
                "sw_industry_l3": None,
                "aliases": [],
                "concepts": concepts if isinstance(concepts, list) else [],
                "concept_count": len(concepts) if isinstance(concepts, list) else 0,
                "leadership": leadership if isinstance(leadership, dict) else {},
                "popularity_tag": leadership.get("popularity_tag") if isinstance(leadership, dict) else None,
                "is_leader": bool(leadership.get("is_leader")) if isinstance(leadership, dict) else False,
                "leader_concepts": leader_concepts if isinstance(leader_concepts, list) else [],
                "source": _clean_text(concept.get("source")) or "ths_F10_concept",
                "fetched_at": concept.get("fetched_at"),
                "metadata": {"source": "stock_metadata_service", "concept_only": True},
            }
        )
    return output


# DM-4 P0: stock_metadata 的富化列(sw_industry_l*/concepts/leadership/...)从无写入方、永空。
# 按架构师裁定"消费端改读真实源表":概念/龙头读 stock_concept_attributions,申万三级读
# industry_membership(level 1/2/3 当前在册)。基础列仍取 stock_metadata。
# 注:aliases 暂保留 m.aliases(global_entities 非 ts_code 主键,映射另排),其余 7 富化列已接真源。
# tie-break(裁定包 2026-07-09):同 (ts_code, level) 多条在册(out_date IS NULL·uq 含 source/in_date
# 允许并存)时,裸 LEFT JOIN 取行任意 → LATERAL 确定性排序:显式源优先级 → 同源 in_date 最新 →
# 平取主键序;dup_n(窗口计数)>1 由读方 log 计数(不静默)。
_MEMBERSHIP_SOURCE_PRIORITY_SQL = "CASE im.source WHEN 'tushare:index_member_all' THEN 0 ELSE 9 END"


def _membership_lateral(level: int) -> str:
    return f"""LEFT JOIN LATERAL (
        SELECT im.industry_name, COUNT(*) OVER () AS dup_n
        FROM industry_membership im
        WHERE im.ts_code = m.ts_code AND im.level = {int(level)} AND im.out_date IS NULL
        ORDER BY {_MEMBERSHIP_SOURCE_PRIORITY_SQL}, im.in_date DESC NULLS LAST, im.id
        LIMIT 1
    ) im{int(level)} ON TRUE"""


_ENRICHED_METADATA_SELECT = f"""
    SELECT m.ts_code, m.symbol, m.name, m.area, m.industry, m.market, m.list_date, m.status,
           im1.industry_name AS sw_industry_l1,
           im2.industry_name AS sw_industry_l2,
           im3.industry_name AS sw_industry_l3,
           im1.dup_n AS _im1_dup, im2.dup_n AS _im2_dup, im3.dup_n AS _im3_dup,
           m.aliases,
           sca.concepts,
           COALESCE(jsonb_array_length(sca.concepts), 0) AS concept_count,
           sca.leadership,
           sca.leadership->>'popularity_tag' AS popularity_tag,
           COALESCE((sca.leadership->>'is_leader')::boolean, false) AS is_leader,
           sca.leadership->'leader_concepts' AS leader_concepts,
           m.source, m.fetched_at, m.metadata, m.created_at, m.updated_at
    FROM stock_metadata m
    LEFT JOIN stock_concept_attributions sca ON sca.ts_code = m.ts_code
    {_membership_lateral(1)}
    {_membership_lateral(2)}
    {_membership_lateral(3)}
"""


def _pop_membership_tie_counters(record: dict[str, Any]) -> dict[str, Any]:
    """内部 dup 计数列出 dict(不进响应 shape);tie 发生 → log.warning 计数(不静默·裁定包)。"""
    ties = {level: record.pop(f"_im{level}_dup", None) for level in (1, 2, 3)}
    dup_levels = {level: n for level, n in ties.items() if n is not None and int(n) > 1}
    if dup_levels:
        logger.warning(
            "industry_membership tie(同级多条在册·已按 source优先级/in_date/主键序确定取行) ts_code=%s levels=%s",
            record.get("ts_code"), dup_levels,
        )
    return record


def get_stock_metadata(ts_code: str) -> dict[str, Any] | None:
    code = normalize_ts_code(ts_code)
    if not code:
        return None
    row = fetch_one(f"{_ENRICHED_METADATA_SELECT} WHERE m.ts_code = :ts_code LIMIT 1", {"ts_code": code})
    return _pop_membership_tie_counters(_dict(row)) if row else None


def get_stock_metadata_map(ts_codes: list[str]) -> dict[str, dict[str, Any]]:
    """批量版 get_stock_metadata:一次 SELECT 取多 code 的 enriched metadata(消 per-code N+1;PM-3b 4-A)。

    `DISTINCT ON (ts_code)` 复刻单查 `LIMIT 1` 的 per-key 语义——去 industry_membership 多级
    LEFT JOIN 的潜在 fan-out(每 code 取 1 行)。返回 {输入 code: 同 get_stock_metadata 的 dict};
    缺失 code 不入 map → 调用方 `(map.get(code) or {})` 逐字等价于原 `(get_stock_metadata(code) or {})`。
    """
    norm_to_inputs: dict[str, list[str]] = {}
    for raw in ts_codes:
        code = normalize_ts_code(raw)
        if code:
            norm_to_inputs.setdefault(code, []).append(raw)
    if not norm_to_inputs:
        return {}
    # sca(stock_concept_attributions)PK=ts_code → 不 fan-out;industry_membership 无 (ts_code,level)
    # WHERE out_date IS NULL 唯一约束 → im1/im2/im3 可能 fan-out。加确定性 tiebreaker 让批量稳定取行;
    # 仅当同级有多条 out_date IS NULL 的预存脏数据时才触发,且彼时单查 LIMIT 1 本就任意(非本改引入)。
    rows = fetch_all(
        f"""
        SELECT DISTINCT ON (ts_code) sub.*
        FROM (
            {_ENRICHED_METADATA_SELECT}
            WHERE m.ts_code = ANY(:codes)
        ) sub
        ORDER BY ts_code, sw_industry_l1 NULLS LAST, sw_industry_l2 NULLS LAST, sw_industry_l3 NULLS LAST
        """,
        {"codes": list(norm_to_inputs)},
    )
    by_code = {str(d["ts_code"]): d for d in (_pop_membership_tie_counters(_dict(row)) for row in rows) if d.get("ts_code")}
    result: dict[str, dict[str, Any]] = {}
    for code, inputs in norm_to_inputs.items():
        meta = by_code.get(code)
        if meta is not None:
            for inp in inputs:
                result[inp] = meta
    return result


def resolve_stock_metadata(value: str) -> dict[str, Any] | None:
    keyword = normalize_ts_code(value)
    if not keyword:
        return None
    row = fetch_one(
        f"""
        SELECT {PUBLIC_COLUMNS}
        FROM stock_metadata
        WHERE ts_code = :keyword OR UPPER(symbol) = :keyword
        ORDER BY CASE WHEN ts_code = :keyword THEN 0 ELSE 1 END
        LIMIT 1
        """,
        {"keyword": keyword},
    )
    return _dict(row) if row else None


def get_stock_name(ts_code: str) -> str | None:
    row = get_stock_metadata(ts_code)
    return str(row["name"]) if row and row.get("name") else None


def search_stock_metadata(q: str = "", *, limit: int = 20) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 100))
    keyword = str(q or "").strip().upper()
    params: dict[str, Any] = {"limit": safe_limit}
    if not keyword:
        sql = f"""
            SELECT {PUBLIC_COLUMNS}
            FROM stock_metadata
            WHERE status = 'L' OR status IS NULL
            ORDER BY ts_code
            LIMIT :limit
        """
    else:
        params.update({"like": f"%{keyword}%", "prefix": f"{keyword}%"})
        sql = f"""
            SELECT {PUBLIC_COLUMNS}
            FROM stock_metadata
            WHERE (status = 'L' OR status IS NULL)
              AND (
                    UPPER(ts_code) LIKE :like
                 OR UPPER(symbol) LIKE :like
                 OR UPPER(name) LIKE :like
                 OR UPPER(COALESCE(industry, '')) LIKE :like
                 OR UPPER(COALESCE(aliases::text, '')) LIKE :like
              )
            ORDER BY
              CASE
                WHEN UPPER(ts_code) LIKE :prefix THEN 0
                WHEN UPPER(symbol) LIKE :prefix THEN 1
                WHEN UPPER(name) LIKE :prefix THEN 2
                ELSE 3
              END,
              ts_code
            LIMIT :limit
        """
    rows = fetch_all(sql, params)
    return [_dict(row) for row in rows]


def list_stock_metadata_by_industry(industry: str, *, limit: int = 50) -> list[dict[str, Any]]:
    value = str(industry or "").strip()
    if not value:
        return []
    safe_limit = max(1, min(int(limit), 500))
    rows = fetch_all(
        f"""
        SELECT {PUBLIC_COLUMNS}
        FROM stock_metadata
        WHERE industry = :industry
          AND (status = 'L' OR status IS NULL)
        ORDER BY ts_code
        LIMIT :limit
        """,
        {"industry": value, "limit": safe_limit},
    )
    return [_dict(row) for row in rows]


def count_stock_metadata() -> int:
    return int(fetch_val("SELECT COUNT(*) FROM stock_metadata") or 0)


def upsert_stock_basic_metadata(rows: list[dict[str, Any]], *, source: str = "tushare.stock_basic") -> int:
    if not rows:
        return 0
    payload = []
    for row in rows:
        ts_code = normalize_ts_code(str(row.get("ts_code") or ""))
        if not ts_code:
            continue
        name = row.get("name") or ts_code
        # A-1-ALIASES:fullname(公司全称)入 aliases 供实体词典全称召回;去空去重、同 name 不冗余。
        # 曾用名(namechange API)= backlog 不 v1;cnspell 拼音缩写误匹配风险高、不入。
        aliases: list[str] = []
        fullname = str(row.get("fullname") or "").strip()
        if fullname and fullname != name and fullname not in aliases:
            aliases.append(fullname)
        payload.append(
            {
                "ts_code": ts_code,
                "symbol": row.get("symbol"),
                "name": name,
                "area": row.get("area"),
                "industry": row.get("industry"),
                "market": row.get("market"),
                "list_date": row.get("list_date"),
                "status": row.get("status") or row.get("list_status"),
                "source": source,
                "aliases": json.dumps(aliases, ensure_ascii=False),
                "metadata": json.dumps({"raw_stock_basic": row}, ensure_ascii=False, default=str),
            }
        )
    if not payload:
        return 0
    execute(
        """
        INSERT INTO stock_metadata (
            ts_code, symbol, name, area, industry, market, list_date,
            status, source, fetched_at, aliases, metadata
        )
        VALUES (
            :ts_code, :symbol, :name, :area, :industry, :market, :list_date,
            :status, :source, now(), CAST(:aliases AS jsonb), CAST(:metadata AS jsonb)
        )
        ON CONFLICT (ts_code) DO UPDATE SET
            symbol = EXCLUDED.symbol,
            name = EXCLUDED.name,
            area = EXCLUDED.area,
            industry = EXCLUDED.industry,
            market = EXCLUDED.market,
            list_date = EXCLUDED.list_date,
            status = EXCLUDED.status,
            source = EXCLUDED.source,
            fetched_at = EXCLUDED.fetched_at,
            -- aliases 并集去重(不清人工补的别名·EXCLUDED 空也不清旧值)
            aliases = (
                SELECT COALESCE(jsonb_agg(DISTINCT value), '[]'::jsonb)
                FROM jsonb_array_elements(stock_metadata.aliases || EXCLUDED.aliases) AS t(value)
            ),
            metadata = stock_metadata.metadata || EXCLUDED.metadata,
            updated_at = now()
        """,
        payload,
    )
    return len(payload)
