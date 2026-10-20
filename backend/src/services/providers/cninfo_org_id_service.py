"""巨潮 orgId 持久化(ORGID-PERSIST·2026-07-15·台账「orgId 批量源探针」段证据)。

批量源:GET https://www.cninfo.com.cn/new/data/szse_stock.json——**统一表**(修正原
「沪深两张」假设:/sse_stock.json、/bjse_stock.json 均 404)·~588KB·rows≈6213
(A股/B股/CDR)·ROW_KEYS=category/code/orgId/pinyin/zwjc·实测覆盖本地 L 态 5540/5540 含 BJ。

铁律三条(探针证据):
- ★判变用响应内容 sha256(CDN ETag 会漂但内容 hash 恒同·hash 同则跳过写);
- ★orgId=不透明标识——响应里的证券代码/名称**不反写本地**(430047 公告已返新代码 920047
  实证·代码恒以本地 canonical ts_code 为准);zwjc 与本地 name 差异仅 log 审计不阻断
  (现 3 例均简称时点差);
- 六位 code JOIN 本地 canonical ts_code·只碰 status='L' 的 SH/SZ/BJ·批量 UPDATE
  (无 UNIQUE 假设·cninfo 表为 orgId 权威源·已有值同覆盖)。
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from src.infrastructure.cache import cache_key, get_json as cache_get_json, set_json as cache_set_json
from src.infrastructure.http_client import get_shared_http_client
from src.infrastructure.postgres import execute, fetch_all, fetch_one

logger = logging.getLogger(__name__)

SZSE_STOCK_JSON_URL = "https://www.cninfo.com.cn/new/data/szse_stock.json"
_LAST_HASH_KEY = cache_key("cninfo_org_id", "last_content_hash")
_LAST_HASH_TTL_SECONDS = 7 * 24 * 3600  # Redis 丢 → 多刷一次(幂等 UPDATE)无害


def _fetch_szse_stock_raw() -> bytes:
    return get_shared_http_client().get_bytes(
        SZSE_STOCK_JSON_URL,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice",
            "Accept": "application/json,*/*",
        },
        timeout=20,
        retries=1,
    )


def _local_listed_symbol_map() -> dict[str, dict[str, Any]]:
    """本地 canonical:{六位 symbol: {ts_code, name}}(只 L 态 SH/SZ/BJ·JOIN 靶)。"""
    rows = fetch_all(
        """
        SELECT ts_code, symbol, name FROM stock_metadata
        WHERE status = 'L'
          AND (ts_code LIKE '%.SH' OR ts_code LIKE '%.SZ' OR ts_code LIKE '%.BJ')
        """,
        {},
    )
    return {str(r["symbol"]): {"ts_code": str(r["ts_code"]), "name": r.get("name")} for r in rows if r.get("symbol")}


def refresh_org_ids_from_bulk(*, force: bool = False) -> dict[str, Any]:
    """单次拉批量表 → hash 判变 → 六位 code JOIN canonical → 批量 UPDATE org_id。
    返回诚实统计;上游/解析失败上抛(调用方 sync_stock_basic 侧 best-effort 包)。"""
    raw = _fetch_szse_stock_raw()
    content_hash = hashlib.sha256(raw).hexdigest()
    if not force:
        last = cache_get_json(_LAST_HASH_KEY)
        if last.hit and last.value == content_hash:
            return {"skipped": True, "reason": "content_hash_unchanged", "content_hash": content_hash}

    payload = json.loads(raw.decode("utf-8", errors="replace"))
    rows = payload if isinstance(payload, list) else (payload.get("stockList") or [])
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("cninfo szse_stock.json unexpected shape (no stockList rows)")

    local = _local_listed_symbol_map()
    pairs: list[dict[str, str]] = []
    name_diffs = 0
    for row in rows:
        code = str(row.get("code") or "").strip()
        org_id = str(row.get("orgId") or "").strip()
        if not code or not org_id:
            continue
        target = local.get(code)
        if target is None:
            continue  # 本地无此码(B 股/CDR/非 L 态)——不建行,orgId 只挂已有 canonical 行
        zwjc = str(row.get("zwjc") or "").strip()
        if zwjc and target.get("name") and zwjc != str(target["name"]):
            name_diffs += 1  # ★审计不阻断、不反写(简称时点差为主)
            logger.info("cninfo zwjc differs from local name ts_code=%s local=%s cninfo=%s", target["ts_code"], target["name"], zwjc)
        pairs.append({"ts_code": target["ts_code"], "org_id": org_id})

    updated = 0
    if pairs:
        # 单语句 jsonb 批量 UPDATE(rowcount 准确·只碰 L 态·orgId 权威源覆盖写·
        # 不写 code/name=不透明红线)
        updated = execute(
            """
            UPDATE stock_metadata m
            SET org_id = v.org_id
            FROM jsonb_to_recordset(CAST(:pairs AS jsonb)) AS v(ts_code text, org_id text)
            WHERE m.ts_code = v.ts_code AND m.status = 'L'
            """,
            {"pairs": json.dumps(pairs, ensure_ascii=False)},
        )
    cache_set_json(_LAST_HASH_KEY, content_hash, ttl_seconds=_LAST_HASH_TTL_SECONDS)
    return {
        "skipped": False,
        "source_rows": len(rows),
        "matched": len(pairs),
        "updated": updated,
        "name_diffs_logged": name_diffs,
        "content_hash": content_hash,
    }


def get_stock_org_id(ts_code: str) -> str | None:
    row = fetch_one(
        "SELECT org_id FROM stock_metadata WHERE ts_code = :ts_code LIMIT 1",
        {"ts_code": str(ts_code or "").strip().upper()},
    )
    value = str(row.get("org_id") or "").strip() if row else ""
    return value or None


def write_through_org_id(ts_code: str, org_id: str) -> None:
    """在线 resolver 发现的 orgId 回库(新股/未回填补点)。best-effort:失败 log 不上抛
    (resolver 主链是公告拉取·回库只是加速下次)。只写 org_id——不透明红线,不碰 code/name。"""
    try:
        execute(
            "UPDATE stock_metadata SET org_id = :org_id WHERE ts_code = :ts_code",
            {"ts_code": str(ts_code or "").strip().upper(), "org_id": str(org_id)},
        )
    except Exception:  # noqa: BLE001
        logger.warning("org_id write-through failed ts_code=%s", ts_code, exc_info=True)
