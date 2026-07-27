from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from src.services.shared.ts_code import code_to_ts_code
from src.config.settings import project_relative_path, resolve_project_path, settings
from src.infrastructure.http_client import get_shared_http_client
from src.services.providers.cninfo_org_id_service import get_stock_org_id, write_through_org_id
from src.services.stock.stock_metadata_service import resolve_stock_metadata
from src.services.providers.pdf_processing_service import (
    invalidate_pdf_resource_cache,
    load_pdf_resource_singleflight,
)
from src.utils.bounded_io import download_to_file, is_pdf_file


URL = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
STATIC_URL = "http://static.cninfo.com.cn"


def normalize_cninfo_pdf_url(url: str | None) -> str | None:
    value = (url or "").strip()
    if not value:
        return None
    if value.startswith("//"):
        return "http:" + value
    if value.startswith("http://") or value.startswith("https://"):
        return value
    return f"{STATIC_URL}/{value.lstrip('/')}"


def download_cninfo_pdf(
    url: str,
    *,
    announcement_id: str | None = None,
    dest_dir: str | Path = "reports/announcements",
    _candidate_state: dict[str, Any] | None = None,
) -> str:
    pdf_url = normalize_cninfo_pdf_url(url)
    if not pdf_url:
        raise ValueError("cninfo pdf url is empty")
    dest = Path(dest_dir)
    if not dest.is_absolute():
        dest = resolve_project_path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    filename = "".join(ch for ch in str(announcement_id or Path(pdf_url).stem) if ch.isalnum() or ch in "-_")
    filename = filename or "cninfo_announcement"
    file_path = dest / f"{filename}.pdf"
    resource_identity = f"{announcement_id or pdf_url}|{file_path.resolve()}"
    created_by_call = False
    if _candidate_state is not None:
        _candidate_state.update(
            {
                "created": False,
                "cached": False,
                "path": project_relative_path(file_path),
                "resource_identity": resource_identity,
                "pdf_url": pdf_url,
            }
        )

    def download() -> dict[str, str]:
        nonlocal created_by_call
        if not (file_path.exists() and file_path.stat().st_size > 1024 and is_pdf_file(file_path)):
            download_to_file(
                get_shared_http_client(),
                pdf_url,
                file_path,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Referer": "http://www.cninfo.com.cn/new/disclosure",
                    "Accept": "application/pdf,*/*",
                    "Accept-Encoding": "identity",
                },
                timeout=30,
                max_bytes=int(settings.pdf_download_max_bytes),
                expected_magic=b"%PDF",
            )
            created_by_call = True
            if _candidate_state is not None:
                _candidate_state.update({"created": True, "cached": False})
        return {"path": project_relative_path(file_path)}

    result = load_pdf_resource_singleflight("cninfo", resource_identity, "download", download)
    saved_path = str((result or {}).get("path") or "")
    if not saved_path or not is_pdf_file(resolve_project_path(saved_path)):
        invalidate_pdf_resource_cache("cninfo", resource_identity, "download")
        result = load_pdf_resource_singleflight("cninfo", resource_identity, "download", download)
        saved_path = str((result or {}).get("path") or "")
    if not saved_path or not is_pdf_file(resolve_project_path(saved_path)):
        raise RuntimeError("cninfo PDF download did not publish a valid PDF")
    if _candidate_state is not None:
        _candidate_state.update(
            {
                "created": created_by_call,
                "cached": not created_by_call,
                "path": saved_path,
                "resource_identity": resource_identity,
                "pdf_url": pdf_url,
            }
        )
    return saved_path


def _market_from_ts_code(ts_code: str | None) -> str | None:
    if not ts_code:
        return None
    code = ts_code.upper()
    if code.endswith(".SZ"):
        return "sz"
    if code.endswith(".SH"):
        return "sh"
    if code.endswith(".BJ"):
        return "bj"
    return None


def _code_from_ts_code(ts_code: str | None) -> str | None:
    return ts_code.split(".")[0] if ts_code and "." in ts_code else ts_code


def _infer_ts_code(code: str | None) -> str | None:
    raw = (code or "").strip().upper()
    if not raw:
        return None
    return code_to_ts_code(raw)  # ST-2 案 B:委托 shared(修盲 9→SH 误吞 920·补 5 基金段)


def _resolve_ts_code(ts_code: str | None) -> str | None:
    inferred = _infer_ts_code(ts_code)
    if not inferred:
        return None
    row = resolve_stock_metadata(inferred) or resolve_stock_metadata(inferred.split(".")[0])
    return str(row.get("ts_code") or inferred) if row else inferred


def _suffix_from_org_id(org_id: str | None, sec_code: str | None = None) -> str | None:
    org = (org_id or "").lower()
    if "gssz" in org or "sz" in org:
        return "SZ"
    if "gssh" in org or "sh" in org:
        return "SH"
    if "gsbj" in org or "bj" in org:
        return "BJ"
    code = str(sec_code or "")
    if code.startswith(("60", "68", "90")):
        return "SH"
    if code.startswith(("4", "8")):
        return "BJ"
    if code:
        return "SZ"
    return None


def _ts_code_from_row(row: dict[str, Any]) -> str | None:
    sec_code = row.get("secCode") or row.get("securityCode")
    suffix = _suffix_from_org_id(row.get("orgId"), sec_code)
    return f"{sec_code}.{suffix}" if sec_code and suffix else None


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    if isinstance(value, int | float):
        try:
            number = float(value)
            if number > 10_000_000_000:
                number = number / 1000
            return datetime.fromtimestamp(number)
        except (TypeError, ValueError, OSError):
            return None
    value = str(value)[:10]
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return None


def _post_cninfo(payload: dict[str, Any]) -> dict[str, Any]:
    body = urlencode(payload).encode("utf-8")
    response = get_shared_http_client().request(
        "POST",
        URL,
        data=body,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "http://www.cninfo.com.cn/new/disclosure",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Accept": "application/json,text/plain,*/*",
            "X-Requested-With": "XMLHttpRequest",
        },
        timeout=20,
    )
    raw = response.text("utf-8", errors="replace")
    return json.loads(raw)


@lru_cache(maxsize=6000)
def resolve_cninfo_stock(ts_code: str) -> dict[str, Any] | None:
    """Resolve CNINFO stock selector fields.

    CNINFO's `stock` query parameter works best as `secCode,orgId`.
    ORGID-PERSIST(2026-07-15):`stock_metadata.org_id` 优先(批量表每日回填)——
    缺失(新股/未回填)才走原逐股在线 resolver(公告搜),拿到后 write-through 回库
    (下次直读)。The old `secCode,sh/sz` form often returns incomplete data.
    """
    resolved = _resolve_ts_code(ts_code)
    code = _code_from_ts_code(resolved)
    if not code:
        return None

    try:
        persisted_org_id = get_stock_org_id(resolved)
    except Exception:  # noqa: BLE001 - 库读失败退回在线径(resolver 主链不因此断)
        persisted_org_id = None
    if persisted_org_id:
        return {
            "ts_code": resolved,
            "sec_code": code,
            "org_id": persisted_org_id,
            "stock_param": f"{code},{persisted_org_id}",
        }

    end = date.today()
    begin = end - timedelta(days=365)
    payload = _base_payload(
        limit=20,
        begin=begin,
        end=end,
        ts_code=resolved,
    )
    payload["searchkey"] = code
    payload["stock"] = ""
    try:
        data = _post_cninfo(payload)
    except Exception:
        return {
            "ts_code": resolved,
            "sec_code": code,
            "org_id": None,
            "stock_param": f"{code},{_market_from_ts_code(resolved) or ''}".rstrip(","),
        }

    for row in data.get("announcements") or []:
        if str(row.get("secCode") or "") == code and row.get("orgId"):
            # write-through 回库(best-effort·加速下次直读);★只写 org_id——不透明红线:
            # 响应里的证券代码/名称不反写(430047 公告已返新代码 920047 实证·恒以本地 ts_code 为准)
            write_through_org_id(resolved, str(row.get("orgId")))
            return {
                "ts_code": _ts_code_from_row(row) or resolved,
                "sec_code": code,
                "org_id": row.get("orgId"),
                "stock_param": f"{code},{row.get('orgId')}",
                "stock_name": row.get("secName"),
            }
    return {
        "ts_code": resolved,
        "sec_code": code,
        "org_id": None,
        "stock_param": f"{code},{_market_from_ts_code(resolved) or ''}".rstrip(","),
    }


def _base_payload(*, limit: int, begin: date, end: date, ts_code: str | None = None) -> dict[str, Any]:
    return {
        "pageNum": "1",
        "pageSize": str(max(1, min(limit, 50))),
        "column": "szse" if (ts_code or "").upper().endswith(".SZ") else "sse" if (ts_code or "").upper().endswith(".SH") else "",
        "tabName": "fulltext",
        "plate": "",
        "stock": "",
        "searchkey": "",
        "secid": "",
        "category": "",
        "trade": "",
        "seDate": f"{begin.isoformat()}~{end.isoformat()}",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }


def fetch_cninfo_announcements(
    *,
    ts_code: str | None = None,
    limit: int = 20,
    days: int = 3,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Fetch recent CNINFO announcements.

    When ts_code is omitted this pulls all-market recent announcements.
    """
    resolved_ts_code = _resolve_ts_code(ts_code)
    end = end_date or date.today()
    begin = start_date or (end - timedelta(days=max(days, 1)))
    payload = _base_payload(limit=limit, begin=begin, end=end, ts_code=resolved_ts_code)
    selector: dict[str, Any] | None = None
    if resolved_ts_code:
        selector = resolve_cninfo_stock(resolved_ts_code)
        if selector and selector.get("stock_param"):
            payload["stock"] = selector["stock_param"]

    data = _post_cninfo(payload)
    rows = data.get("announcements") or []
    items: list[dict[str, Any]] = []
    for row in rows[:limit]:
        adjunct = row.get("adjunctUrl")
        sec_code = row.get("secCode")
        sec_name = row.get("secName")
        item_ts_code = _ts_code_from_row(row) or resolved_ts_code
        if resolved_ts_code and item_ts_code != resolved_ts_code:
            continue
        items.append(
            {
                "title": row.get("announcementTitle"),
                "url": normalize_cninfo_pdf_url(adjunct),
                "published_at": _parse_date(row.get("announcementTime") or row.get("announcementDate")),
                "ts_code": item_ts_code,
                "stock_name": sec_name,
                "sec_code": sec_code,
                "org_id": row.get("orgId") or (selector or {}).get("org_id"),
                "announcement_id": row.get("announcementId") or row.get("id"),
                "category": row.get("category"),
                "column": row.get("columnId") or row.get("columnName"),
            }
        )
    return items
