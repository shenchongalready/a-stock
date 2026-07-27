"""概念板块归属服务（同花顺 F10 + 东财行业三维归属）。

注：原计划用百度股市通的接口，但其端点对未登录用户已经被风控；
   退回到稳定的同花顺 F10 概念页（HTML 抓取，GBK 编码）+ 东财行业接口。

输出三维归属：
  - industry：所属行业（来自本地 stock_basic.industry，如「白酒」）
  - concepts：所属概念板块（同花顺 F10 概念归属，如「白酒概念/沪股通/MSCI 中国」）
  - leadership：是否板块龙头（基于 ths_hot 的 popularity_tag 综合判断；缺数据回 None）
"""
from __future__ import annotations

import gzip
import json
import logging
import re
from datetime import datetime
from typing import Any

from sqlalchemy import text

from src.services.shared.ts_code import code_to_ts_code
from src.infrastructure.http_client import get_shared_http_client
from src.infrastructure.postgres import session_scope
from src.services.stock.stock_metadata_service import get_stock_metadata, resolve_stock_metadata
from src.utils.coercion import parse_json as _parse_json

logger = logging.getLogger(__name__)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 BaiduConcept/1.0"

THS_F10_URL = "https://basic.10jqka.com.cn/{code}/concept.html"


def _http_get_text(url: str, *, encoding: str = "gbk", referer: str | None = None) -> str:
    headers = {
        "User-Agent": UA,
        "Accept-Encoding": "gzip",
    }
    if referer:
        headers["Referer"] = referer
    raw = get_shared_http_client().get_bytes(url, headers=headers, timeout=12, retries=1)
    if raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    return raw.decode(encoding, errors="replace")


def _strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _infer_ts_code(code: str) -> str:
    # ST-2 案 B:委托 shared——旧无 BJ 变体开始补 BJ(4/8/920)、盲 9→SH 修;喂 _resolve 前的
    # 预推断·库回填仍兜底
    return code_to_ts_code(code)


def _resolve_ts_code(ts_code: str) -> str:
    inferred = _infer_ts_code(ts_code)
    if not inferred:
        return inferred
    row = resolve_stock_metadata(inferred) or resolve_stock_metadata(inferred.split(".")[0])
    return str(row.get("ts_code") or inferred) if row else inferred


def _parse_ths_concepts(html: str) -> list[dict[str, Any]]:
    """解析同花顺 F10 concept 页，找到「所属概念」表。

    页面结构（截至 2026-05）：
      <table class="m_table m_hl">
        <tr> ... 概念名称 / 概念解析 / 起始时间 ... </tr>
      </table>
    """
    items: list[dict[str, Any]] = []
    # 简单兜底：匹配类似  涉及概念 = "..."  的脚本变量
    m = re.search(r'涉及题材[^"\']*["\']([^"\']+)["\']', html)
    if m:
        for name in re.split(r"[,，、]", m.group(1)):
            name = name.strip()
            if name:
                items.append({"name": name, "reason": None, "start_date": None})
        if items:
            return items

    # 新版 F10 页面：概念表行使用 gnName，第三列是龙头股，第四列是概念解析。
    row_pattern = re.compile(
        r"<tr[^>]*>\s*"
        r"<td[^>]*>\s*\d+\s*</td>\s*"
        r"<td[^>]*class=\"[^\"]*gnName[^\"]*\"[^>]*>(?P<name>.*?)</td>\s*"
        r"<td[^>]*>(?P<leaders>.*?)</td>\s*"
        r"<td[^>]*class=\"[^\"]*wider[^\"]*\"[^>]*>(?P<reason>.*?)</td>\s*"
        r"</tr>"
        r"(?P<extend>\s*<tr[^>]*class=\"[^\"]*extend_content[^\"]*\"[^>]*>.*?</tr>)?",
        re.S,
    )
    seen: set[str] = set()
    for match in row_pattern.finditer(html):
        name = _strip_html(match.group("name"))
        if not name or name in seen or len(name) > 40:
            continue
        leader_rows = []
        for code, leader_name in re.findall(
            r"<a[^>]*class=['\"][^'\"]*gnltg[^'\"]*['\"][^>]*code=\"(\d+)\"[^>]*>(.*?)</a>",
            match.group("leaders"),
            re.S,
        ):
            clean_name = _strip_html(leader_name)
            if clean_name:
                leader_rows.append({"code": code, "name": clean_name})
        reason = _strip_html(match.group("reason"))
        extend = match.group("extend") or ""
        extend_reason = _strip_html(extend)
        if extend_reason and len(extend_reason) > len(reason):
            reason = extend_reason
        items.append(
            {
                "name": name,
                "reason": reason or None,
                "start_date": None,
                "leaders": leader_rows,
            }
        )
        seen.add(name)
    if items:
        return items

    # 旧版主表解析：m_table 行
    table_m = re.search(r'(<table[^>]*class="[^"]*m_table[^"]*"[^>]*>.*?</table>)', html, re.S)
    if not table_m:
        return items
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table_m.group(1), re.S)
    for row in rows:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 2:
            continue
        name = _strip_html(cells[0])
        reason = _strip_html(cells[1]) if len(cells) > 1 else None
        start = _strip_html(cells[2]) if len(cells) > 2 else None
        if name and len(name) <= 30 and "概念" in (name + (reason or "")):
            items.append({"name": name, "reason": reason, "start_date": start})
    return items


def _industry_from_local(ts_code: str) -> dict[str, Any] | None:
    return get_stock_metadata(ts_code.upper())


def fetch_concept_attribution(ts_code: str) -> dict[str, Any]:
    """三维概念归属：industry / concepts / leadership。

    输入：ts_code（如 600519.SH）
    输出：
      - ts_code, name
      - industry: 行业（中文）
      - concepts: [{name, reason, start_date}, ...]
      - leadership: { popularity_tag: str|None, is_leader: bool }
      - source, fetched_at
    """
    code = _resolve_ts_code(ts_code)
    short_code = code.split(".")[0]
    cached = _load_concept_cache(code)

    # 1. 本地 stock_basic 拿行业
    local = _industry_from_local(code) or {}
    industry = local.get("industry")
    name = local.get("name")

    # 2. 同花顺 F10 拿概念
    concepts: list[dict[str, Any]] = []
    try:
        html = _http_get_text(
            THS_F10_URL.format(code=short_code),
            encoding="gbk",
            referer="https://stockpage.10jqka.com.cn/",
        )
        concepts = _parse_ths_concepts(html)
    except Exception as exc:  # noqa: BLE001
        logger.warning("ths concept fetch failed for %s: %s", code, exc)
        if cached and cached.get("concepts"):
            concepts = cached.get("concepts") or []

    # 3. 龙头识别：复用 ths_hot 的 popularity_tag
    leader_concepts = [
        c.get("name")
        for c in concepts
        if any((leader.get("code") == short_code) for leader in (c.get("leaders") or []))
    ]
    leadership: dict[str, Any] = {
        "popularity_tag": f"概念龙头：{' / '.join(leader_concepts[:3])}" if leader_concepts else None,
        "is_leader": bool(leader_concepts),
        "leader_concepts": leader_concepts,
    }
    try:
        from src.services.providers.ths_hot_service import fetch_hot_stocks

        hot = fetch_hot_stocks(hot_type="hour", list_type="normal", limit=100)
        for h in hot:
            if h.get("ts_code") == code:
                leadership["popularity_tag"] = h.get("popularity_tag") or leadership["popularity_tag"]
                pop = (h.get("popularity_tag") or "").lower()
                leadership["is_leader"] = bool(
                    leadership["is_leader"] or (pop and ("龙头" in pop or "leader" in pop))
                )
                if not concepts and h.get("concept_tags"):
                    concepts = [
                        {"name": tag, "reason": "来自同花顺热榜概念标签", "start_date": None, "leaders": []}
                        for tag in h.get("concept_tags") or []
                    ]
                break
    except Exception as exc:  # noqa: BLE001
        logger.debug("leadership lookup failed for %s: %s", code, exc)

    if not concepts and cached and cached.get("concepts"):
        concepts = cached.get("concepts") or []
    if (not leadership.get("popularity_tag") and not leadership.get("is_leader")) and cached:
        leadership = cached.get("leadership") or leadership

    result = {
        "ts_code": code,
        "name": name,
        "industry": industry,
        "concepts": concepts,
        "leadership": leadership,
        "source": "ths_F10_concept + local_stock_basic + ths_hot",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }
    _save_concept_cache(result)
    return result


def _load_concept_cache(ts_code: str) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.execute(
            text(
                """
            SELECT *
            FROM stock_concept_attributions
            WHERE ts_code = :ts_code
            LIMIT 1
            """,
            ),
            {"ts_code": ts_code.upper()},
        ).mappings().one_or_none()
    if not row:
        return None
    row = dict(row)
    return {
        "ts_code": row.get("ts_code"),
        "name": row.get("stock_name"),
        "industry": row.get("industry"),
        "concepts": _parse_json(row.get("concepts"), []),
        "leadership": _parse_json(row.get("leadership"), {}),
        "source": row.get("source"),
        "fetched_at": row.get("fetched_at"),
    }


def _save_concept_cache(data: dict[str, Any]) -> None:
    with session_scope() as session:
        session.execute(
            text(
                """
            INSERT INTO stock_concept_attributions (
                ts_code, stock_name, industry, concepts, leadership, source, fetched_at, updated_at
            )
            VALUES (
                :ts_code, :stock_name, :industry, CAST(:concepts AS jsonb),
                CAST(:leadership AS jsonb), :source, CAST(:fetched_at AS timestamptz), now()
            )
            ON CONFLICT (ts_code) DO UPDATE SET
                stock_name = EXCLUDED.stock_name,
                industry = EXCLUDED.industry,
                concepts = EXCLUDED.concepts,
                leadership = EXCLUDED.leadership,
                source = EXCLUDED.source,
                fetched_at = EXCLUDED.fetched_at,
                updated_at = now()
            """,
            ),
            {
                "ts_code": data.get("ts_code"),
                "stock_name": data.get("name"),
                "industry": data.get("industry"),
                "concepts": json.dumps(data.get("concepts") or [], ensure_ascii=False, default=str),
                "leadership": json.dumps(data.get("leadership") or {}, ensure_ascii=False, default=str),
                "source": data.get("source"),
                "fetched_at": data.get("fetched_at") or datetime.now().isoformat(timespec="seconds"),
            },
        )
