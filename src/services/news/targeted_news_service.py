"""A-3 定向新闻(spec §二 A-3 定稿+洞一二三·B 型·无迁移·接线为主)。

- 洞一(承重):目标集=候选池(watchlist ACTIVE 且 stage!='ARCHIVED') ∪ 持仓(ACTIVE quantity>0)
  的 **全体用户并集 distinct ts_code**——全局拉一次、news_stock_links 全体共享;严禁 per-user 各拉一遍。
- provider 现成:EastmoneyStockNewsProvider(per-ts_code)·A-3 只接线;节流走东财 Part B _em_throttle
  (≥1s·provider 已接·生命线)。
- 入库:per-ts_code=确定关联 → match_method='targeted_fetch'·confidence=0.92(高于 A-1 text_name 0.85、
  低于源自标 related_ts_codes 0.95);复用 news_dedup(save_news_item·同文跨源不重)。
- 洞二(链接冲突):同 (news_id, ts_code) 已有链接 → 新档更高才升级覆盖(0.85→0.92 合法)、更低跳过;
  metadata.channels 累积两通道痕迹。一行 upsert。
- 失败隔离:单票拉失败跳过继续;N>200 分批。调度=盘后全量 task + B-2 入池钩子单票(洞三)。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from src.infrastructure.postgres import execute, fetch_all

logger = logging.getLogger(__name__)

TARGETED_MATCH_METHOD = "targeted_fetch"
TARGETED_CONFIDENCE = 0.92  # 裁定:直接按 ts_code 拉=高信;0.85(text_name) < 0.92 < 0.95(related_ts_codes)
TARGETED_BATCH_SIZE = 200


def targeted_universe() -> list[str]:
    """洞一:候选池 ∪ 持仓 全体用户并集 distinct ts_code(全局一份·严禁 per-user 各拉)。"""
    rows = fetch_all(
        # tenant-ok: 洞一 by design——目标集是全体用户并集、全局拉一次、链接全体共享。
        """
        SELECT DISTINCT ts_code FROM (
            SELECT ts_code FROM watchlist WHERE status = 'ACTIVE' AND stage != 'ARCHIVED'
            UNION
            SELECT ts_code FROM account_positions WHERE status = 'ACTIVE' AND quantity > 0
        ) t
        WHERE ts_code IS NOT NULL
        ORDER BY ts_code
        """,
        {},
    )
    return [str(r["ts_code"]).upper() for r in rows if r.get("ts_code")]


def upsert_targeted_link(*, news_id: int, ts_code: str, stock_name: str | None = None) -> None:
    """A-3-FIX-2 通用合并规则(设计裁定·追溯替代洞二):provenance 与 confidence 正交——
    旧「WHERE conf< 才更新」会让定向 provider 自标 related_ts_codes 0.95 的行恒吞 0.92 upsert、
    targeted_fetch 通道痕迹永落不出。改无 WHERE 恒执行:confidence 取最高(GREATEST)、
    canonical match_method 跟随最高档(CASE)、channels 无条件记全 provenance(去重并集·即使没升级)。"""
    execute(
        # tenant-ok: news_stock_links 全局共享(非 user-scoped 表)。
        """
        INSERT INTO news_stock_links (
            news_id, ts_code, stock_name, relation_type, match_method,
            confidence, matched_text, source, metadata
        )
        VALUES (
            :news_id, :ts_code, :stock_name, 'mentioned', :match_method,
            :confidence, :matched_text, 'eastmoney_stock', CAST(:metadata AS jsonb)
        )
        ON CONFLICT (news_id, ts_code, relation_type) DO UPDATE SET
            confidence = GREATEST(news_stock_links.confidence, EXCLUDED.confidence),
            match_method = CASE WHEN EXCLUDED.confidence > news_stock_links.confidence
                                THEN EXCLUDED.match_method ELSE news_stock_links.match_method END,
            -- channels = 去重并集:(旧 channels 或 bootstrap 自旧 match_method) ∪ 新通道
            metadata = COALESCE(news_stock_links.metadata, '{}'::jsonb)
                       || jsonb_build_object(
                            'channels',
                            (
                                SELECT jsonb_agg(DISTINCT channel)
                                FROM jsonb_array_elements_text(
                                    COALESCE(news_stock_links.metadata->'channels',
                                             to_jsonb(ARRAY[news_stock_links.match_method]))
                                    || to_jsonb(ARRAY[EXCLUDED.match_method])
                                ) AS t(channel)
                            )
                          )
        """,
        {
            "news_id": int(news_id),
            "ts_code": str(ts_code).upper(),
            # A-3-FIX:matched_text 独立参数(值仍=ts_code·语义不变)——同一 :ts_code 喂 VARCHAR+TEXT
            # 两异型列会让 psycopg 服务端类型推断 AmbiguousParameter(单测 mock 不做推断·假绿);不靠 CAST 绕。
            "matched_text": str(ts_code).upper(),
            "stock_name": stock_name,
            "match_method": TARGETED_MATCH_METHOD,
            "confidence": TARGETED_CONFIDENCE,
            "metadata": json.dumps({"channels": [TARGETED_MATCH_METHOD]}, ensure_ascii=False),
        },
    )


def sync_targeted_news(
    ts_codes: list[str] | None = None,
    *,
    limit_per_code: int = 20,
    batch_size: int = TARGETED_BATCH_SIZE,
) -> dict[str, Any]:
    """定向拉入库:ts_codes 缺省=洞一目标集;单票失败跳过继续(失败隔离);N>batch_size 分批。"""
    from src.services.news.providers import EastmoneyStockNewsProvider
    from src.services.news.store import save_news_item

    codes = [str(c).upper() for c in (ts_codes if ts_codes is not None else targeted_universe()) if c]
    provider = EastmoneyStockNewsProvider()
    fetched, inserted, linked, failed = 0, 0, 0, 0
    for start in range(0, len(codes), max(1, int(batch_size))):
        for code in codes[start : start + max(1, int(batch_size))]:
            try:
                items = provider.fetch(limit=limit_per_code, ts_codes=[code])  # per-ts_code=确定关联·内走 _em_throttle
                fetched += len(items)
                for item in items:
                    saved = save_news_item(item)  # 复用 news_dedup(url_hash/相似度·跨源同文不重)
                    news_row = saved.get("news") or {}
                    news_id = news_row.get("id")
                    if news_id is None:
                        continue
                    if saved.get("inserted"):
                        inserted += 1
                    upsert_targeted_link(news_id=int(news_id), ts_code=code, stock_name=news_row.get("stock_name"))
                    linked += 1
            except Exception:  # noqa: BLE001 - 单票失败跳过继续、不中断整轮
                failed += 1
                logger.warning("targeted news fetch failed ts_code=%s", code, exc_info=True)
    return {"codes": len(codes), "fetched": fetched, "inserted": inserted, "linked": linked, "failed": failed}
