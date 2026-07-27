from __future__ import annotations

import re
from typing import Any

from sqlalchemy.exc import IntegrityError

from src.services.shared.ts_code import code_to_ts_code
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_one_returning
from src.infrastructure.sql_identifiers import require_column
from src.services.account.account_workspace_service import assert_account_owned
from src.services.stock.stock_metadata_service import get_stock_name


THEME_KINDS = {"SYSTEM", "USER"}
THEME_STATUSES = {"ACTIVE", "ARCHIVED", "REMOVED"}
WATCHLIST_GROUP_KINDS = {"OBSERVE", "HEAVY_CANDIDATE", "CLOSED_TRACK", "CUSTOM"}
WATCHLIST_GROUP_STATUSES = {"ACTIVE", "ARCHIVED", "REMOVED"}
THEME_PATCH_COLUMNS = {"name", "name_en", "category", "parent_id", "description", "sort_order", "status"}
WATCHLIST_GROUP_PATCH_COLUMNS = {"name", "description", "kind", "theme_id", "sort_order", "status"}
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def list_themes(
    user_id: int,
    *,
    include_system: bool = True,
    status: str = "ACTIVE",
    parent_id: int | None = None,
) -> list[dict[str, Any]]:
    where = ["status = :status"]
    params: dict[str, Any] = {"status": _status(status, THEME_STATUSES, "theme")}
    if include_system:
        where.append("(kind = 'SYSTEM' OR user_id = :user_id)")
    else:
        where.append("user_id = :user_id")
    params["user_id"] = int(user_id)
    if parent_id is not None:
        where.append("parent_id = :parent_id")
        params["parent_id"] = int(parent_id)
    themes = fetch_all(
        f"""
        SELECT *
        FROM themes
        WHERE {' AND '.join(where)}
        ORDER BY sort_order ASC, id ASC
        """,
        params,
    )
    # ㉒ member_count(全成员) + avg_pct_chg(成员最新 pct_chg 均值),一次批量、防 per-主题 N+1。
    stats = _theme_member_stats([int(theme["id"]) for theme in themes])
    for theme in themes:
        stat = stats.get(int(theme["id"]))
        theme["member_count"] = int(stat["member_count"]) if stat else 0  # 缺行情成员照计入 count(不虚报少)
        avg = stat.get("avg_pct_chg") if stat else None
        theme["avg_pct_chg"] = round(float(avg), 2) if avg is not None else None  # 无成员/全无行情 → None
    return themes


def _theme_member_stats(theme_ids: list[int]) -> dict[int, dict[str, Any]]:
    """一次批量:每主题 member_count(全成员) + avg_pct_chg(成员最新 pct_chg 均值)。

    LEFT JOIN LATERAL 取各成员最新一日 pct_chg;COUNT(*) 计**全成员**、AVG 自动跳 NULL(**剔无行情成员**、但 count 照实);
    无成员的主题不在结果里(上层置 count=0/avg=None)。ts_code=ANY 单查,禁 per-主题 N+1。
    """
    ids = [int(t) for t in theme_ids]
    if not ids:
        return {}
    rows = fetch_all(
        # tenant-ok: theme_ids 由 list_themes 已按 user_id/SYSTEM 可见性过滤后传入,此聚合只在这些主题上算成员统计。
        """
        SELECT tm.theme_id,
               COUNT(*) AS member_count,
               AVG(q.pct_chg) AS avg_pct_chg
        FROM theme_members tm
        LEFT JOIN LATERAL (
            SELECT d.pct_chg
            FROM ts_daily_quotes d
            WHERE d.ts_code = tm.ts_code
            ORDER BY d.trade_date DESC
            LIMIT 1
        ) q ON TRUE
        WHERE tm.theme_id = ANY(:theme_ids)
        GROUP BY tm.theme_id
        """,
        {"theme_ids": ids},
    )
    return {int(row["theme_id"]): row for row in rows}


def create_theme(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    kind = _upper(payload.get("kind") or "USER")
    if kind != "USER":
        raise ValueError("SYSTEM themes are read-only")
    parent_id = payload.get("parent_id")
    if parent_id is not None:
        _visible_theme(user_id, int(parent_id))
    slug = _theme_slug(payload.get("slug") or payload.get("name"))
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    existing = fetch_one(
        # tenant-ok: theme slug is globally unique across SYSTEM/USER themes by design.
        """
        SELECT id
        FROM themes
        WHERE slug = :slug
        LIMIT 1
        """,
        {"slug": slug},
    )
    if existing is not None:
        raise ValueError("theme slug already exists")
    try:
        row = fetch_one_returning(
            """
            INSERT INTO themes (
                family_id, user_id, slug, name, name_en, category, parent_id,
                kind, description, sort_order, status
            )
            VALUES (
                :family_id, :user_id, :slug, :name, :name_en, :category, :parent_id,
                'USER', :description, :sort_order, :status
            )
            RETURNING *
            """,
            {
                "family_id": int(payload.get("family_id") or user_id),
                "user_id": int(user_id),
                "slug": slug,
                "name": name,
                "name_en": payload.get("name_en"),
                "category": payload.get("category"),
                "parent_id": parent_id,
                "description": payload.get("description"),
                "sort_order": int(payload.get("sort_order") or 100),
                "status": _status(payload.get("status") or "ACTIVE", THEME_STATUSES, "theme"),
            },
        )
    except IntegrityError as exc:
        raise ValueError("theme slug already exists") from exc
    return row or {}


def get_theme(user_id: int, theme_id: int) -> dict[str, Any]:
    return _visible_theme(user_id, theme_id)


def update_theme(user_id: int, theme_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    current = _owned_user_theme(user_id, theme_id)
    updates = {key: value for key, value in patch.items() if key in THEME_PATCH_COLUMNS}
    if not updates:
        return current
    if "parent_id" in updates and updates["parent_id"] is not None:
        if int(updates["parent_id"]) == int(theme_id):
            raise ValueError("parent_id cannot point to self")
        _visible_theme(user_id, int(updates["parent_id"]))
        _assert_theme_parent_would_not_cycle(user_id, theme_id, int(updates["parent_id"]))
    if "status" in updates:
        updates["status"] = _status(updates["status"], THEME_STATUSES, "theme")
    safe_keys = [require_column("themes", key) for key in updates]
    assignments = ", ".join(f"{key} = :{key}" for key in safe_keys)
    row = fetch_one_returning(
        f"""
        UPDATE themes
        SET {assignments}, updated_at = now()
        WHERE id = :theme_id
          AND user_id = :user_id
          AND kind = 'USER'
        RETURNING *
        """,
        {"theme_id": int(theme_id), "user_id": int(user_id), **updates},
    )
    if row is None:
        raise LookupError("theme not found")
    return row


def delete_theme(user_id: int, theme_id: int) -> dict[str, Any]:
    _owned_user_theme(user_id, theme_id)
    row = fetch_one_returning(
        """
        UPDATE themes
        SET status = 'REMOVED', updated_at = now()
        WHERE id = :theme_id
          AND user_id = :user_id
          AND kind = 'USER'
        RETURNING *
        """,
        {"theme_id": int(theme_id), "user_id": int(user_id)},
    )
    return row or {}


def list_theme_members(user_id: int, theme_id: int) -> list[dict[str, Any]]:
    _visible_theme(user_id, theme_id)
    return fetch_all(
        # tenant-ok: _visible_theme verifies SYSTEM visibility or user ownership before member lookup.
        """
        SELECT *
        FROM theme_members
        WHERE theme_id = :theme_id
        ORDER BY weight DESC NULLS LAST, ts_code ASC
        """,
        {"theme_id": int(theme_id)},
    )


def add_theme_member(user_id: int, theme_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    _owned_user_theme(user_id, theme_id)
    ts_code = _normalize_ts_code(payload.get("ts_code"))
    row = fetch_one_returning(
        # tenant-ok: _owned_user_theme verifies parent theme user_id before member upsert.
        """
        INSERT INTO theme_members (
            theme_id, ts_code, stock_name, weight, source, note
        )
        VALUES (
            :theme_id, :ts_code, :stock_name, :weight, :source, :note
        )
        ON CONFLICT (theme_id, ts_code) DO UPDATE SET
            stock_name = COALESCE(EXCLUDED.stock_name, theme_members.stock_name),
            weight = EXCLUDED.weight,
            source = EXCLUDED.source,
            note = EXCLUDED.note,
            updated_at = now()
        RETURNING *
        """,
        {
            "theme_id": int(theme_id),
            "ts_code": ts_code,
            "stock_name": payload.get("stock_name") or get_stock_name(ts_code),
            "weight": payload.get("weight"),
            "source": payload.get("source") or "MANUAL",
            "note": payload.get("note"),
        },
    )
    return row or {}


def remove_theme_member(user_id: int, theme_id: int, ts_code: str) -> dict[str, Any]:
    _owned_user_theme(user_id, theme_id)
    code = _normalize_ts_code(ts_code)
    count = execute(
        # tenant-ok: _owned_user_theme verifies parent theme user_id before member delete.
        """
        DELETE FROM theme_members
        WHERE theme_id = :theme_id
          AND ts_code = :ts_code
        """,
        {"theme_id": int(theme_id), "ts_code": code},
    )
    return {"theme_id": int(theme_id), "ts_code": code, "removed": count > 0}


def list_watchlist_groups(
    user_id: int,
    *,
    account_id: int | None = None,
    status: str = "ACTIVE",
) -> list[dict[str, Any]]:
    where = ["user_id = :user_id", "status = :status"]
    params: dict[str, Any] = {"user_id": int(user_id), "status": _status(status, WATCHLIST_GROUP_STATUSES, "watchlist group")}
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = int(account_id)
    return fetch_all(
        f"""
        SELECT *
        FROM watchlist_groups
        WHERE {' AND '.join(where)}
        ORDER BY sort_order ASC, id ASC
        """,
        params,
    )


def create_watchlist_group(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    theme_id = payload.get("theme_id")
    if theme_id is not None:
        _visible_theme(user_id, int(theme_id))
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    account_id = payload.get("account_id")
    if account_id is not None:
        assert_account_owned(user_id=int(user_id), account_id=int(account_id))
    row = fetch_one_returning(
        """
        INSERT INTO watchlist_groups (
            family_id, user_id, account_id, portfolio_id, name, description, kind,
            theme_id, sort_order, status
        )
        VALUES (
            :family_id, :user_id, :account_id, NULL, :name, :description, :kind,
            :theme_id, :sort_order, :status
        )
        RETURNING *
        """,
        {
            "family_id": int(payload.get("family_id") or user_id),
            "user_id": int(user_id),
            "account_id": account_id,
            "name": name,
            "description": (str(payload["description"]).strip() or None) if payload.get("description") is not None else None,
            "kind": _status(payload.get("kind") or "CUSTOM", WATCHLIST_GROUP_KINDS, "watchlist group kind"),
            "theme_id": theme_id,
            "sort_order": int(payload.get("sort_order") or 100),
            "status": _status(payload.get("status") or "ACTIVE", WATCHLIST_GROUP_STATUSES, "watchlist group"),
        },
    )
    return row or {}


def get_watchlist_group(user_id: int, group_id: int) -> dict[str, Any]:
    return _owned_watchlist_group(user_id, group_id)


def update_watchlist_group(user_id: int, group_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    current = _owned_watchlist_group(user_id, group_id)
    updates = {key: value for key, value in patch.items() if key in WATCHLIST_GROUP_PATCH_COLUMNS}
    if not updates:
        return current
    if "theme_id" in updates and updates["theme_id"] is not None:
        _visible_theme(user_id, int(updates["theme_id"]))
    if "kind" in updates:
        updates["kind"] = _status(updates["kind"], WATCHLIST_GROUP_KINDS, "watchlist group kind")
    if "status" in updates:
        updates["status"] = _status(updates["status"], WATCHLIST_GROUP_STATUSES, "watchlist group")
    safe_keys = [require_column("watchlist_groups", key) for key in updates]
    assignments = ", ".join(f"{key} = :{key}" for key in safe_keys)
    row = fetch_one_returning(
        f"""
        UPDATE watchlist_groups
        SET {assignments}, updated_at = now()
        WHERE id = :group_id
          AND user_id = :user_id
        RETURNING *
        """,
        {"group_id": int(group_id), "user_id": int(user_id), **updates},
    )
    if row is None:
        raise LookupError("watchlist group not found")
    return row


def delete_watchlist_group(user_id: int, group_id: int) -> dict[str, Any]:
    _owned_watchlist_group(user_id, group_id)
    row = fetch_one_returning(
        """
        UPDATE watchlist_groups
        SET status = 'REMOVED', updated_at = now()
        WHERE id = :group_id
          AND user_id = :user_id
        RETURNING *
        """,
        {"group_id": int(group_id), "user_id": int(user_id)},
    )
    return row or {}


def _visible_theme(user_id: int, theme_id: int) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT *
        FROM themes
        WHERE id = :theme_id
          AND status = 'ACTIVE'
          AND (kind = 'SYSTEM' OR user_id = :user_id)
        LIMIT 1
        """,
        {"theme_id": int(theme_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError("theme not found")
    return row


def _owned_user_theme(user_id: int, theme_id: int) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT *
        FROM themes
        WHERE id = :theme_id
          AND user_id = :user_id
          AND kind = 'USER'
          AND status <> 'REMOVED'
        LIMIT 1
        """,
        {"theme_id": int(theme_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError("theme not found")
    return row


def _assert_theme_parent_would_not_cycle(user_id: int, theme_id: int, parent_id: int) -> None:
    current_parent_id: int | None = int(parent_id)
    for _step in range(64):
        if current_parent_id is None:
            return
        if int(current_parent_id) == int(theme_id):
            raise ValueError("parent_id would create a cycle")
        row = fetch_one(
            """
            SELECT id, parent_id
            FROM themes
            WHERE id = :theme_id
              AND status <> 'REMOVED'
              AND (kind = 'SYSTEM' OR user_id = :user_id)
            LIMIT 1
            """,
            {"theme_id": int(current_parent_id), "user_id": int(user_id)},
        )
        if row is None:
            return
        current_parent_id = int(row["parent_id"]) if row.get("parent_id") is not None else None
    raise ValueError("parent_id chain is too deep")


def _owned_watchlist_group(user_id: int, group_id: int) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT *
        FROM watchlist_groups
        WHERE id = :group_id
          AND user_id = :user_id
          AND status <> 'REMOVED'
        LIMIT 1
        """,
        {"group_id": int(group_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError("watchlist group not found")
    return row


def _theme_slug(value: Any) -> str:
    raw = str(value or "").strip().lower()
    slug = _SLUG_RE.sub("-", raw).strip("-_")
    if not slug:
        raise ValueError("slug is required")
    return slug[:120]


def _normalize_ts_code(value: Any) -> str:
    code = str(value or "").strip().upper()
    if not code:
        raise ValueError("ts_code is required")
    return code_to_ts_code(code)  # ST-2 R4(案 B):用户 API 裸码补后缀·upsert 键统一


def _upper(value: Any) -> str:
    return str(value or "").strip().upper()


def _status(value: Any, allowed: set[str], label: str) -> str:
    normalized = _upper(value)
    if normalized not in allowed:
        raise ValueError(f"unsupported {label}: {value}")
    return normalized


# ---------------------------------------------------------------------------
# C-4 子二 · AUTO 主题收养闸(admin 域·route 层挂 Depends(admin_user))
# ---------------------------------------------------------------------------


def adopt_auto_theme(theme_id: int, *, name: str | None = None, category: str | None = None) -> dict[str, Any]:
    """收养:AUTO → SYSTEM(可选改名/category)。

    - 收养后自动进 run_news_theme_tagging 打标(_active_themes 取 kind='SYSTEM' AND
      status='ACTIVE'·SET status='ACTIVE' 使「人工收养被拒行」=钉子二的显式复活唯一通道);
    - evidence 留痕不清(③裁定·收养决策依据·清了不可溯);
    - 仅 kind='AUTO' 可收养(SYSTEM 只读铁律/USER 私有·均拒)。
    """
    row = _auto_theme_or_raise(theme_id)
    updated = fetch_one_returning(
        # tenant-ok: admin 收养口(route 层 admin_user gate)·AUTO 行 user_id NULL 全局候选。
        """
        UPDATE themes
        SET kind = 'SYSTEM',
            status = 'ACTIVE',
            name = COALESCE(:name, name),
            category = COALESCE(:category, category),
            updated_at = now()
        WHERE id = :theme_id AND kind = 'AUTO'
        RETURNING *
        """,
        {
            "theme_id": int(row["id"]),
            "name": (str(name).strip() if name and str(name).strip() else None),
            "category": (str(category).strip() if category and str(category).strip() else None),
        },
    )
    if updated is None:
        raise LookupError("theme not found")  # 并发下行已变(kind 非 AUTO)·按不存在处理
    return updated


def reject_auto_theme(theme_id: int) -> dict[str, Any]:
    """拒:AUTO → ARCHIVED(kind 保持 AUTO=拒态)。

    其 cluster_key/slug 已在处理台账/themes——拒=终态·同簇/同名永不重提议(钉子二);
    复活只走人工显式(adopt 对 ARCHIVED AUTO 行仍可用=显式复活唯一通道)。
    """
    row = _auto_theme_or_raise(theme_id)
    updated = fetch_one_returning(
        # tenant-ok: admin 收养口(route 层 admin_user gate)。
        """
        UPDATE themes
        SET status = 'ARCHIVED',
            updated_at = now()
        WHERE id = :theme_id AND kind = 'AUTO'
        RETURNING *
        """,
        {"theme_id": int(row["id"])},
    )
    if updated is None:
        raise LookupError("theme not found")
    return updated


def _auto_theme_or_raise(theme_id: int) -> dict[str, Any]:
    row = fetch_one(
        # tenant-ok: admin 收养口按 id 直查(不筛 kind——非 AUTO 要给「不可收养」而非 404)。
        "SELECT * FROM themes WHERE id = :theme_id LIMIT 1",
        {"theme_id": int(theme_id)},
    )
    if row is None:
        raise LookupError("theme not found")
    if str(row.get("kind")) != "AUTO":
        raise ValueError("only AUTO themes can be adopted/rejected")
    return row
