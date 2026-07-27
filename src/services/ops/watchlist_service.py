from __future__ import annotations

import logging
from typing import Any

from src.services.shared.ts_code import code_to_ts_code
from src.infrastructure.postgres import execute, fetch_all, fetch_one
from src.services.stock.stock_metadata_service import get_stock_name

logger = logging.getLogger(__name__)


_UNSET = object()


def _normalize_ts_code(ts_code: str) -> str:
    value = (ts_code or "").strip().upper()
    if not value:
        raise ValueError("ts_code is required")
    return code_to_ts_code(value)  # ST-2 R2(案 B):用户 API 裸码补后缀


# 修复车A BZ-8:source 用户入口白名单(CONTRACT-FINAL K-1 六枚举中,TARGETED=A-3 定向入池、
# POSITION_SYNC=B-4 池外持仓建行均为系统专属语义——用户自报即伪造)→ upsert 拒 ValueError
# (路由转 400)、batch 逐项 skip reason='invalid_source'。系统写入不走本模块两 helper(闭集:
# 池外建行在 watchlist_stage_service._create_bypass_holding_row 直插),白名单不误伤。
USER_SOURCE_WHITELIST = frozenset({"SCREENER", "EVENT", "THEME", "MANUAL"})


def _normalize_user_source(source: Any) -> str:
    value = str(source or "MANUAL").strip().upper()  # 缺省=MANUAL(契约 WatchlistUpsertRequest 默认)
    if value not in USER_SOURCE_WHITELIST:
        raise ValueError(f"source must be one of {sorted(USER_SOURCE_WHITELIST)}")
    return value


def _stock_name(ts_code: str) -> str | None:
    return get_stock_name(ts_code)


def list_watchlist(
    *,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    group_id: int | None = None,
    stage: str | None = None,
    source: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
    active_only: bool = True,
    include_all_users: bool = False,
) -> list[dict[str, Any]]:
    if portfolio_id is not None:
        raise ValueError("legacy portfolio_id watchlist scope is retired; use account_id")
    if user_id is None and not include_all_users:
        raise ValueError("user_id is required unless include_all_users=True")
    where: list[str] = []
    params: dict[str, Any] = {}
    if family_id is not None:
        where.append("w.family_id = :family_id")
        params["family_id"] = int(family_id)
    if user_id is not None:
        where.append("w.user_id = :user_id")
        params["user_id"] = int(user_id)
    if account_id is not None:
        where.append("w.account_id = :account_id")
        params["account_id"] = int(account_id)
    if group_id is not None:
        where.append("w.group_id = :group_id")
        params["group_id"] = int(group_id)
    if stage is not None and str(stage).strip():
        where.append("w.stage = :stage")
        params["stage"] = str(stage).strip().upper()
    if source is not None and str(source).strip():
        where.append("w.source = :source")
        params["source"] = str(source).strip().upper()
    if active_only:
        where.append("w.status = 'ACTIVE'")
    # NAME-SYNC:空名行读侧 re-resolve——LEFT JOIN stock_metadata 单查免 N+1(对齐 alert_rule
    # queue.py list_action_queue_grouped 同形);NULLIF 把 '' 空串归 NULL 参与回退,末位 ts_code
    # 兜底恒非空。别名列覆盖 w.* 里的同名列(SQLAlchemy mappings 重复列名末列胜,2.0.50 实测);
    # WHERE/ORDER BY 全限定 w. 前缀(stock_metadata 亦有 status/ts_code,裸列名歧义)。
    # tenant-ok: helper requires user_id unless caller explicitly passes include_all_users=True.
    sql = (
        "SELECT w.*, COALESCE(NULLIF(w.stock_name, ''), m.name, w.ts_code) AS stock_name"
        " FROM watchlist w LEFT JOIN stock_metadata m ON m.ts_code = w.ts_code"
    )
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY w.updated_at DESC, w.id DESC"
    # K-1:limit/offset 仅裁剪(响应仍 list、不包 {items,total}·AO-3)
    if limit is not None:
        sql += " LIMIT :limit"
        params["limit"] = max(1, int(limit))
    if offset is not None and int(offset) > 0:
        sql += " OFFSET :offset"
        params["offset"] = int(offset)
    return fetch_all(sql, params)


def list_watchlist_ts_codes(
    *,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
) -> list[str]:
    return [
        row["ts_code"]
        for row in list_watchlist(
            family_id=family_id,
            user_id=user_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
            active_only=True,
        )
    ]


def upsert_watchlist_item(
    *,
    ts_code: str,
    stock_name: str | None = None,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    note: str | None = None,
    source: str = "MANUAL",
    group_id: int | None | object = _UNSET,
) -> dict[str, Any]:
    if portfolio_id is not None:
        raise ValueError("legacy portfolio_id watchlist scope is retired; use account_id")
    code = _normalize_ts_code(ts_code)
    source = _normalize_user_source(source)  # BZ-8:两分支前置校验,系统专属值直接 400
    name = stock_name or _stock_name(code)
    if group_id is not _UNSET:
        _assert_watchlist_group_for_user(user_id=user_id, account_id=account_id, group_id=group_id)

    # 修复车A BZ-1:existing 只匹配 ACTIVE 行(K-2:复活=再入池新 CANDIDATE 行、旧行保留)——
    # ARCHIVED/REMOVED 旧行不原地复活(原地复活出 status='ACTIVE'+stage='ARCHIVED' 状态机死行:
    # advance 永 no-op、不进 VERIFY 组、不参与 EVENT_HIT 扇出),取代上批原地重置 stage 的修法;
    # ORDER BY 钉序:同码历史多行(旧 ARCHIVED/REMOVED + 新 ACTIVE)时 LIMIT 1 不选旧行。
    existing = fetch_one(
        """
        SELECT * FROM watchlist
        WHERE COALESCE(user_id, -1) = COALESCE(:user_id, -1)
          AND COALESCE(account_id, -1) = COALESCE(:account_id, -1)
          AND ts_code = :ts_code
          AND status = 'ACTIVE'
        ORDER BY id DESC
        LIMIT 1
        """,
        {"user_id": user_id, "account_id": account_id, "ts_code": code},
    )
    if existing:
        # 修复车A BZ-2:UPDATE 不写 source(契约「source 终身不改写」·CONTRACT-FINAL K-1),
        # payload.source 仅 INSERT 生效;行已 ACTIVE、stage 服务端专有(K-2)→ 只动元数据。
        params = {
            "family_id": family_id,
            "user_id": user_id,
            "account_id": account_id,
            "stock_name": name,
            "note": note,
            "id": existing["id"],
        }
        group_set = ""
        if group_id is not _UNSET:
            group_set = "group_id = :group_id,"
            params["group_id"] = group_id
        execute(
            f"""
            UPDATE watchlist
            SET family_id = COALESCE(:family_id, family_id),
                user_id = COALESCE(:user_id, user_id),
                account_id = COALESCE(:account_id, account_id),
                stock_name = COALESCE(:stock_name, stock_name),
                note = COALESCE(:note, note),
                {group_set}
                updated_at = now()
            WHERE id = :id
            """,
            params,
        )
    else:
        row_group_id = None if group_id is _UNSET else group_id
        execute(
            """
            INSERT INTO watchlist (
                family_id, user_id, account_id, portfolio_id, ts_code, stock_name,
                group_id, source, note, status
            ) VALUES (
                :family_id, :user_id, :account_id, NULL, :ts_code, :stock_name,
                :group_id, :source, :note, 'ACTIVE'
            )
            """,
            {
                "family_id": family_id,
                "user_id": user_id,
                "account_id": account_id,
                "ts_code": code,
                "stock_name": name,
                "group_id": row_group_id,
                "source": source,
                "note": note,
            },
        )
    # 回读同限 ACTIVE + 钉序(BZ-1:防新插后回读选中同码旧 ARCHIVED/REMOVED 行)
    row = fetch_one(
        """
        SELECT * FROM watchlist
        WHERE COALESCE(user_id, -1) = COALESCE(:user_id, -1)
          AND COALESCE(account_id, -1) = COALESCE(:account_id, -1)
          AND ts_code = :ts_code
          AND status = 'ACTIVE'
        ORDER BY id DESC
        LIMIT 1
        """,
        {"user_id": user_id, "account_id": account_id, "ts_code": code},
    )
    return row or {"ts_code": code, "stock_name": name}


def remove_watchlist_item(
    ts_code: str,
    *,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
) -> dict[str, Any]:
    if portfolio_id is not None:
        raise ValueError("legacy portfolio_id watchlist scope is retired; use account_id")
    code = _normalize_ts_code(ts_code)
    # 修复车A BZ-7:只软删 ACTIVE 行——「归档≠删除」(TECHNICAL:159),历史 ARCHIVED 行不被一并刷成 REMOVED
    where = ["ts_code = :ts_code", "status = 'ACTIVE'"]
    params: dict[str, Any] = {"ts_code": code}
    if user_id is not None:
        where.append("user_id = :user_id")
        params["user_id"] = int(user_id)
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = int(account_id)
    execute(
        # tenant-ok: legacy helper supports scoped callers; user-facing routes pass user_id/account_id.
        f"""
        UPDATE watchlist
        SET status = 'REMOVED', updated_at = now()
        WHERE {' AND '.join(where)}
        """,
        params,
    )
    return {"ts_code": code, "removed": True}


def archive_watchlist_item(
    ts_code: str,
    *,
    user_id: int | None = None,
    account_id: int | None = None,
    row_id: int | None = None,
) -> dict[str, Any]:
    """B-1 归档口径(承重决策·裁定 D-1):stage→'ARCHIVED' **必须同时**把 status 置非 'ACTIVE'
    (置 'ARCHIVED'),释放 uq_watchlist_owner_code(status='ACTIVE' 偏唯一)、允许同股重新入池;
    否则归档股永久占 uq。单条 UPDATE 原子完成,禁两步分改。端点挂接归 B-2。
    row_id(B-2 PATCH by-id):锁定单行,防同 user 跨 account 同股行被一并归档。"""
    code = _normalize_ts_code(ts_code)
    where = ["ts_code = :ts_code"]
    params: dict[str, Any] = {"ts_code": code}
    if user_id is not None:
        where.append("user_id = :user_id")
        params["user_id"] = int(user_id)
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = int(account_id)
    if row_id is not None:
        where.append("id = :row_id")
        params["row_id"] = int(row_id)
    execute(
        # tenant-ok: scoped helper; user-facing routes (B-2) pass user_id/account_id.
        f"""
        UPDATE watchlist
        SET stage = 'ARCHIVED', status = 'ARCHIVED', stage_changed_at = now(), updated_at = now()
        WHERE {' AND '.join(where)}
        """,
        params,
    )
    return {"ts_code": code, "archived": True}


def _pool_active_ts_codes(*, user_id: int | None, account_id: int | None) -> set[str]:
    """该 owner 的 ACTIVE 池 ts_code 集(uq 活行·幂等判重用)。"""
    where = ["status = 'ACTIVE'"]
    params: dict[str, Any] = {}
    if user_id is not None:
        where.append("user_id = :user_id")
        params["user_id"] = int(user_id)
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = int(account_id)
    # tenant-ok: batch 入池 helper,路由必传 user_id。
    rows = fetch_all(f"SELECT ts_code FROM watchlist WHERE {' AND '.join(where)}", params)
    return {str(r["ts_code"]).upper() for r in rows if r.get("ts_code")}


def _held_ts_codes(user_id: int | None) -> set[str]:
    """该 user 当前持仓 ts_code 集(user 级·任一账户持有即算,已持仓不需再入候选池)。"""
    if user_id is None:
        return set()
    rows = fetch_all(
        # tenant-ok: user_id scoped。
        "SELECT DISTINCT ts_code FROM account_positions WHERE user_id = :user_id AND status = 'ACTIVE' AND quantity > 0",
        {"user_id": int(user_id)},
    )
    return {str(r["ts_code"]).upper() for r in rows if r.get("ts_code")}


def batch_add_watchlist_items(
    *,
    user_id: int | None,
    account_id: int | None = None,
    family_id: int | None = None,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """K-1 批量入池 → {created:n, skipped:[{ts_code,reason}]}。幂等:已在池(uq active 行)/已持仓 → skip 带 reason。
    INSERT 不显式写 stage(靠 server_default 'CANDIDATE'·单一回填口径,遵 B-1)。"""
    in_pool = _pool_active_ts_codes(user_id=user_id, account_id=account_id)
    holding = _held_ts_codes(user_id)
    created = 0
    created_codes: list[str] = []
    skipped: list[dict[str, str]] = []
    for item in items or []:
        try:
            code = _normalize_ts_code(str(item.get("ts_code") or ""))
        except ValueError:
            skipped.append({"ts_code": str(item.get("ts_code") or ""), "reason": "invalid_ts_code"})
            continue
        try:
            item_source = _normalize_user_source(item.get("source"))  # BZ-8:白名单外(含系统专属)逐项 skip
        except ValueError:
            skipped.append({"ts_code": code, "reason": "invalid_source"})
            continue
        if code in in_pool:
            skipped.append({"ts_code": code, "reason": "already_in_pool"})
            continue
        if code in holding:
            skipped.append({"ts_code": code, "reason": "already_holding"})
            continue
        # 修复车A BZ-4:ON CONFLICT DO NOTHING = 并发窗口 DB 兜底幂等(迁移 094 uq 重建
        # NULLS NOT DISTINCT 后对 account_id IS NULL 主路径真生效);冲突行计 skip 不计 created
        inserted = execute(
            """
            INSERT INTO watchlist (
                family_id, user_id, account_id, portfolio_id, ts_code, stock_name,
                source, source_ref_id, note, status
            ) VALUES (
                :family_id, :user_id, :account_id, NULL, :ts_code, :stock_name,
                :source, :source_ref_id, :note, 'ACTIVE'
            )
            ON CONFLICT DO NOTHING
            """,
            {
                "family_id": family_id,
                "user_id": user_id,
                "account_id": account_id,
                "ts_code": code,
                "stock_name": _stock_name(code),
                "source": item_source,
                "source_ref_id": item.get("source_ref_id"),
                "note": item.get("note"),
            },
        )
        if not inserted:
            skipped.append({"ts_code": code, "reason": "already_in_pool"})
            continue
        in_pool.add(code)  # batch 内重复 → 第二次 already_in_pool
        created += 1
        created_codes.append(code)
    # A-3 洞三:入池成功 → 对新票单票定向拉(同一东财节流队列·幂等靠 dedup+洞二 upsert);
    # best-effort 不打挂入池;>3 票不同步拉(节流 ≥1s/票会拖挂 API·留盘后全量兜底)。
    if created_codes and len(created_codes) <= 3:
        try:
            from src.services.news.targeted_news_service import sync_targeted_news

            sync_targeted_news(ts_codes=created_codes, limit_per_code=10)
        except Exception:  # noqa: BLE001
            logger.warning("targeted news hook failed codes=%s", created_codes, exc_info=True)
    return {"created": created, "created_codes": created_codes, "skipped": skipped}


def patch_watchlist_item(
    row_id: int,
    *,
    user_id: int,
    stage: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """K-1 PATCH:归档(stage='ARCHIVED'·复用 archive_watchlist_item 原子释放 uq)+ 改 note。
    其余 stage 值拒(流转服务端专有·K-2)→ ValueError(路由转 400 {"detail":...})。"""
    row = fetch_one(
        # tenant-ok: by id + user_id 验属主。
        "SELECT * FROM watchlist WHERE id = :id AND user_id = :user_id LIMIT 1",
        {"id": int(row_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError("watchlist item not found")
    if stage is not None and str(stage).strip().upper() != "ARCHIVED":
        raise ValueError("only stage='ARCHIVED' is allowed here; stage transitions are server-driven (K-2)")
    if note is not None:
        execute(
            # tenant-ok: id 行已按 user_id 验属主。
            "UPDATE watchlist SET note = :note, updated_at = now() WHERE id = :id",
            {"note": note, "id": int(row_id)},
        )
    if stage is not None:
        archive_watchlist_item(
            str(row["ts_code"]),
            user_id=int(user_id),
            account_id=row.get("account_id"),
            row_id=int(row_id),  # 锁单行,防同 user 跨 account 同股行被一并归档
        )
    updated = fetch_one(
        # tenant-ok: by id + user_id 验属主。
        "SELECT * FROM watchlist WHERE id = :id AND user_id = :user_id LIMIT 1",
        {"id": int(row_id), "user_id": int(user_id)},
    )
    return updated or dict(row)


def _assert_watchlist_group_for_user(
    *,
    user_id: int | None,
    account_id: int | None,
    group_id: int | None | object,
) -> None:
    if group_id is None:
        return
    if group_id is _UNSET:
        return
    if user_id is None:
        raise ValueError("user_id is required for watchlist group")
    row = fetch_one(
        """
        SELECT *
        FROM watchlist_groups
        WHERE id = :group_id
          AND user_id = :user_id
          AND status = 'ACTIVE'
        LIMIT 1
        """,
        {"group_id": int(group_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError("watchlist group not found")
    row_account_id = row.get("account_id")
    if row_account_id is not None and account_id is not None and int(row_account_id) != int(account_id):
        raise LookupError("watchlist group not found")
    if row_account_id is not None and account_id is None:
        raise LookupError("watchlist group not found")
