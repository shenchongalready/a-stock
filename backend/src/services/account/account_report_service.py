from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, fetch_one, session_scope
from src.services.public_error_service import project_premarket_degrade_reasons
from src.services.report.report_service import REPORT_STATUSES
from src.services.report.report_structure_service import normalize_stock_report_sections


_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_CANONICAL_REPORT_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def list_user_reports(
    user_id: int,
    *,
    report_type: str | None = None,
    account_id: int | None = None,
    status: str | None = None,
    ts_code: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    where = ["user_id = :user_id"]
    params: dict[str, Any] = {"user_id": user_id, "limit": limit}
    if report_type:
        where.append("report_type = :report_type")
        params["report_type"] = report_type
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = account_id
    if status:
        where.append("status = :status")
        params["status"] = status
    else:
        # 钉子1(RETRACTED surfacing 硬门):默认列表排退役报告;显式 status='RETRACTED' 查询=知情·放行
        where.append("status <> 'RETRACTED'")
    normalized_ts_code = _normalize_ts_code(ts_code)
    if normalized_ts_code:
        where.append("UPPER(subject_ts_code) = :ts_code")
        params["ts_code"] = normalized_ts_code
    return fetch_all(
        f"""
        SELECT id, legacy_report_id, user_id, account_id, report_type,
               title, object_path AS file_path, status, generated_at, created_at,
               subject_ts_code
        FROM report_documents
        WHERE {' AND '.join(where)}
        ORDER BY generated_at DESC, id DESC
        LIMIT :limit
        """,
        params,
    )


def list_user_reports_with_first_detail(
    user_id: int,
    *,
    report_type: str | None = None,
    account_id: int | None = None,
    status: str | None = None,
    ts_code: str | None = None,
    limit: int = 50,
    include_first_detail: bool = False,
) -> list[dict[str, Any]]:
    """List reports and optionally attach one owner-scoped first-row detail.

    The default path returns the original list object unchanged.  The opt-in
    path copies only the list and its first row before attaching detail, so the
    list result and row supplied by ``list_user_reports`` are never mutated.
    """
    rows = list_user_reports(
        user_id,
        report_type=report_type,
        account_id=account_id,
        status=status,
        ts_code=ts_code,
        limit=limit,
    )
    if not include_first_detail or not rows:
        return rows

    first_id = int(rows[0]["id"])
    detail = get_user_report(user_id, first_id)
    if detail is None:
        return rows

    bundled = list(rows)
    bundled[0] = {**rows[0], "initial_detail": detail}
    return bundled


def latest_premarket_report(user_id: int, *, account_id: int | None = None) -> dict[str, Any] | None:
    """Return the newest eligible user/system premarket report.

    A report generated for the current Shanghai calendar day remains the
    unconditional user preference.  Otherwise both candidates are compared by
    their normalized generation instant; the user candidate wins ties and the
    all-missing case.  The query shape remains bounded to user list + detail +
    system candidate.
    """
    shanghai_today = _shanghai_today()
    rows = list_user_reports(user_id, report_type="premarket", account_id=account_id, limit=1)
    user_record: dict[str, Any] | None = None
    if rows:
        detail = get_user_report(user_id, int(rows[0]["id"]))
        detail_is_eligible = (
            detail is not None
            and str(detail.get("status") or "").upper() != "RETRACTED"
            and (account_id is None or detail.get("account_id") == account_id)
        )
        if detail_is_eligible and detail is not None:
            user_record = {**detail, "scope": "user"}
            generated = _as_shanghai_datetime(user_record.get("generated_at"))
            if generated is not None and generated.date() == shanghai_today:
                return _with_premarket_freshness(user_record, today=shanghai_today)
    system_row = fetch_one(
        # tenant-ok: user_id IS NULL=系统公共报告(调度产·无属主),任何登录用户可读;
        # RETRACTED 滤(撤回报告不可继续被消费·与 list 默认口径一致)。
        # ⑥ 回炉(2026-07-16·真库证 report_documents 系统行=0 恒空):系统报告只落 reports 表
        # (report_service 写侧刻意仅 user 写 documents·见彼处注释)——fallback 直查 reports。
        """
        SELECT id, family_id, user_id, account_id, portfolio_id, report_type,
               title, content_markdown, file_path, status,
               generated_at, created_at, updated_at, subject_ts_code,
               sections, citations, confidence::double precision AS confidence,
               model, audit_id, external_audit_id, missing_sections
        FROM reports
        WHERE user_id IS NULL AND report_type = 'premarket' AND status <> 'RETRACTED'
        ORDER BY generated_at DESC, id DESC
        LIMIT 1
        """,
        {},
    )
    system_record: dict[str, Any] | None = None
    if system_row is not None:
        system_record = {**_structure_report_detail(system_row), "scope": "system"}

    selected = _newest_premarket_candidate(user_record, system_record)
    if selected is None:
        return None
    return _with_premarket_freshness(selected, today=shanghai_today)


def _shanghai_today() -> date:
    """Current natural date in the explicit A-share business timezone."""
    return datetime.now(_SHANGHAI_TZ).date()


def _as_shanghai_datetime(value: Any) -> datetime | None:
    """Normalize a timestamp while preserving legacy naive Shanghai wall time."""
    parsed: datetime
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return None
    elif isinstance(value, str):
        raw = value.strip()
        if not raw or len(raw) <= 10:
            return None
        try:
            parsed = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw)
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None

    try:
        if parsed.tzinfo is not None and parsed.utcoffset() is not None:
            return parsed.astimezone(_SHANGHAI_TZ)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed.replace(tzinfo=_SHANGHAI_TZ)


def _newest_premarket_candidate(
    user_record: dict[str, Any] | None,
    system_record: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Select by generated instant with deterministic user-side tie breaks."""
    if user_record is None:
        return system_record
    if system_record is None:
        return user_record

    user_generated = _as_shanghai_datetime(user_record.get("generated_at"))
    system_generated = _as_shanghai_datetime(system_record.get("generated_at"))
    if user_generated is None:
        return system_record if system_generated is not None else user_record
    if system_generated is None:
        return user_record
    return user_record if user_generated >= system_generated else system_record


def _premarket_report_date(record: dict[str, Any]) -> date | None:
    report_dates = record.get("report_dates")
    raw_report_date = report_dates.get("report_date") if isinstance(report_dates, dict) else None
    if isinstance(raw_report_date, str) and _CANONICAL_REPORT_DATE.fullmatch(raw_report_date):
        try:
            parsed_report_date = date.fromisoformat(raw_report_date)
        except ValueError:
            parsed_report_date = None
    else:
        parsed_report_date = None
    if parsed_report_date is not None:
        return parsed_report_date

    generated = _as_shanghai_datetime(record.get("generated_at"))
    return generated.date() if generated is not None else None


def _with_premarket_freshness(record: dict[str, Any], *, today: date) -> dict[str, Any]:
    report_date = _premarket_report_date(record)
    if report_date is None or report_date > today:
        freshness = {
            "status": "unknown",
            "report_date": report_date.isoformat() if report_date is not None else None,
            "stale_days": None,
        }
    elif report_date == today:
        freshness = {"status": "fresh", "report_date": report_date.isoformat(), "stale_days": 0}
    else:
        freshness = {
            "status": "stale",
            "report_date": report_date.isoformat(),
            "stale_days": (today - report_date).days,
        }
    return {**record, "freshness": freshness}


def get_user_report(user_id: int, report_id: int) -> dict[str, Any] | None:
    row = fetch_one(
        """
        SELECT id, legacy_report_id, user_id, account_id, report_type,
               title, content_markdown, object_path AS file_path, status,
               generated_at, created_at, updated_at, subject_ts_code,
               sections, citations, confidence::double precision AS confidence,
               model, audit_id, external_audit_id, missing_sections,
               retracted_at, retracted_reason
        FROM report_documents
        WHERE id = :report_id AND user_id = :user_id
        """,
        {"report_id": report_id, "user_id": user_id},
    )
    if row is None:
        return None
    if str(row.get("status") or "").upper() == "RETRACTED":
        # 钉子1(tombstone·2026-07-10 裁定):RETRACTED 详情不返回污染正文——元数据+状态+
        # 退役时间/原因(迁移 093 两列·案 1),治理痕迹可见(退役≠不存在)
        return _retracted_tombstone(row)
    return _structure_report_detail(row)


def _retracted_tombstone(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "legacy_report_id": row.get("legacy_report_id"),
        "user_id": row.get("user_id"),
        "account_id": row.get("account_id"),
        "report_type": row.get("report_type"),
        "title": row.get("title"),
        "status": "RETRACTED",
        "generated_at": row.get("generated_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "subject_ts_code": row.get("subject_ts_code"),
        "retracted_at": row.get("retracted_at"),
        "retracted_reason": row.get("retracted_reason"),
        # 正文域显式置空(不泄露污染内容·shape 与详情兼容)
        "content_markdown": None,
        "file_path": None,
        "sections": [],
        "citations": [],
        "missing_sections": [],
        "confidence": None,
        "model": None,
        "audit_id": row.get("audit_id"),
        "external_audit_id": row.get("external_audit_id"),
    }


def mark_user_report_status(user_id: int, report_id: int, status: str) -> dict[str, Any] | None:
    if status not in REPORT_STATUSES:
        raise ValueError(f"unsupported report status: {status}")
    is_retracted = status == "RETRACTED"
    with session_scope() as session:
        row = session.execute(
            text(
                """
                UPDATE report_documents
                SET status = :status,
                    retracted_at = CASE WHEN :is_retracted THEN now() ELSE retracted_at END,
                    updated_at = now()
                WHERE id = :report_id AND user_id = :user_id
                RETURNING id, legacy_report_id, user_id, account_id, report_type,
                          title, content_markdown, object_path AS file_path, status,
                          generated_at, created_at, updated_at, subject_ts_code,
                          sections, citations, confidence::double precision AS confidence,
                          model, audit_id, external_audit_id, missing_sections,
                          retracted_at, retracted_reason
                """
            ),
            {
                "status": status,
                "is_retracted": is_retracted,
                "report_id": report_id,
                "user_id": user_id,
            },
        ).mappings().one_or_none()
        if row is not None and row.get("legacy_report_id") is not None:
            linked_report_id = session.execute(
                text(
                    """
                    UPDATE reports
                    SET status = :status,
                        retracted_at = CASE
                            WHEN :is_retracted THEN :retracted_at
                            ELSE retracted_at
                        END,
                        retracted_reason = CASE
                            WHEN :is_retracted THEN :retracted_reason
                            ELSE retracted_reason
                        END,
                        updated_at = now()
                    WHERE id = :legacy_report_id AND user_id = :user_id
                    RETURNING id
                    """
                ),
                {
                    "status": status,
                    "is_retracted": is_retracted,
                    "retracted_at": row.get("retracted_at"),
                    "retracted_reason": row.get("retracted_reason"),
                    "legacy_report_id": int(row["legacy_report_id"]),
                    "user_id": user_id,
                },
            ).scalar_one_or_none()
            if linked_report_id is None:
                raise RuntimeError(
                    "linked report is missing for owned report document "
                    f"document_id={report_id} legacy_report_id={row['legacy_report_id']}"
                )
    if row is None:
        return None
    row = dict(row)
    if str(row.get("status") or "").upper() == "RETRACTED":
        return _retracted_tombstone(row)  # 设为 RETRACTED 的返回同 tombstone(不带正文·与详情一致)
    return _structure_report_detail(row)


def _structure_report_detail(row: dict[str, Any]) -> dict[str, Any]:
    record = dict(row)
    sections = _json_value(record.get("sections"), [])
    citations = _json_value(record.get("citations"), [])
    missing_sections = _json_value(record.get("missing_sections"), [])
    # K-5:sector_digests 投影到契约顶层——必须在 normalize **前**抽(normalize 按
    # STOCK_REPORT_SECTION_TEMPLATES 重排·非模板 section 会被吞);无该 section 不加键
    # (premarket 端点层 setdefault 空数组·其他 report_type 响应不背此键)。
    # H3-1(观测性维·2026-07-14):degraded/degrade_reasons 随投影同出 sector_digests_meta——
    # 修前写侧(premarket_workflow)已存降级信号,读侧只投 digests=降级面到不了用户(诚实红线)。
    digests, digests_meta = _sector_digests_from_sections(sections)
    if digests is not None:
        record["sector_digests"] = digests
        record["sector_digests_meta"] = digests_meta
    # PREMARKET-DATE-SEMANTICS ⑤(2026-07-16·additive):三时间口径投影(写侧 sections 随存;
    # 存量报告无该 section=不加键·前端 optional·可显「行情截至昨收」徽标)
    report_dates = _report_dates_from_sections(sections)
    if report_dates is not None:
        record["report_dates"] = report_dates
    record["sections"] = normalize_stock_report_sections(
        sections,
        missing_sections=missing_sections,
        unavailable_reason="structured report fields were not recorded for this legacy report",
    )
    record["citations"] = citations if isinstance(citations, list) else []
    record["missing_sections"] = missing_sections if isinstance(missing_sections, list) else []
    record["subject_ts_code"] = record.get("subject_ts_code")
    return record


def _sector_digests_from_sections(sections: Any) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    """原始 sections list 中取 key='sector_digests' 条目的 (digests, meta)(K-5·契约形状由写侧
    cites 硬校验保证);无该 section → (None, None)(非 premarket 报告不背此键)。
    meta = {degraded, degrade_reasons}(H3-1·写侧 premarket_workflow 已随存·读侧一并投影)。"""
    if not isinstance(sections, list):
        return None, None
    for item in sections:
        if isinstance(item, dict) and str(item.get("key") or "") == "sector_digests":
            digests = item.get("digests")
            digests_list = digests if isinstance(digests, list) else []
            reasons = project_premarket_degrade_reasons(item.get("degrade_reasons"))
            # SECTOR-DIGEST-COVERAGE(契约 K-5·2026-07-15):双覆盖率+llm_omitted 随投影;
            # 存量报告(重构前·无三键)按现状描述缺省——structural/evidence covered=len(digests)
            # (旧形=有观点才存,结构上确实只有这些条)·llm_omitted=0(未记录的哨兵计数)。
            structural = item.get("structural_coverage")
            evidence = item.get("evidence_backed_coverage")
            legacy_covered = len(digests_list)
            meta = {
                "degraded": bool(item.get("degraded")),
                "degrade_reasons": reasons,
                "structural_coverage": structural if isinstance(structural, dict) else {"covered": legacy_covered, "total": 12},
                "evidence_backed_coverage": evidence if isinstance(evidence, dict) else {"covered": legacy_covered, "total": 12},
                "llm_omitted": int(item.get("llm_omitted") or 0),
            }
            return digests_list, meta
    return None, None


def _report_dates_from_sections(sections: Any) -> dict[str, Any] | None:
    """sections 中取 key='report_dates' 的三时间口径(report_date/market_data_as_of/
    news_cutoff_at);无该 section → None(存量报告不背此键)。"""
    if not isinstance(sections, list):
        return None
    for item in sections:
        if isinstance(item, dict) and str(item.get("key") or "") == "report_dates":
            return {
                "report_date": item.get("report_date"),
                "market_data_as_of": item.get("market_data_as_of"),
                "news_cutoff_at": item.get("news_cutoff_at"),
            }
    return None


def _json_value(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value


def _normalize_ts_code(value: str | None) -> str | None:
    text = str(value or "").strip().upper()
    return text or None
