"""东财研报服务（list + PDF 下载）。

数据源
======
- list: https://reportapi.eastmoney.com/report/list
  - param: industry / market / pageNo=1 / pageSize=50 / sortFieldsCode=-publishDate
  - 返回 JSON：{ data: [{ title, orgSName, publishDate, infoCode, stockCode, stockName, attachPages, attachSize, ratingChange, indvInduName, ... }] }
- PDF: https://pdf.dfcfw.com/pdf/H3_{infoCode}_1.pdf

设计
====
- `fetch_research_list(ts_code=None, industry=None, days=180, limit=50)` → list[ResearchItem]
- `download_research_pdf(info_code, dest_dir="reports/research")` → 本地文件路径
- 不入库，按需在线拉取；StockPage 研报 Tab 直接调用
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean
from typing import Any, Callable

from src.config import scoring_constants as scoring
from src.config.settings import project_relative_path, resolve_project_path, settings
from src.services.providers.eastmoney_client_service import eastmoney_download_file, eastmoney_get_json, symbol_to_ts_code
from src.services.providers.object_storage_service import store_file
from src.services.providers.pdf_processing_service import (
    PdfParserUnavailable,
    invalidate_pdf_resource_cache,
    load_pdf_resource_singleflight,
    parse_pdf_isolated,
)
from src.utils.bounded_io import is_pdf_file
from src.utils.market_units import cn_amount_to_yi

logger = logging.getLogger(__name__)

LIST_URL = "https://reportapi.eastmoney.com/report/list"
PDF_TPL = "https://pdf.dfcfw.com/pdf/H3_{info_code}_1.pdf"


@dataclass
class ResearchItem:
    info_code: str
    title: str
    org_name: str | None  # 机构简称
    author: str | None
    publish_date: str | None
    rating: str | None
    rating_change: str | None
    ts_code: str | None  # 600000.SH 格式
    stock_name: str | None
    industry: str | None
    pages: int | None
    size_kb: float | None
    pdf_url: str
    abstract: str | None


def _to_ts_code(stock_code: str | None) -> str | None:
    return symbol_to_ts_code(stock_code)


def fetch_research_list(
    *,
    ts_code: str | None = None,
    industry: str = "*",
    days: int = 180,
    page_size: int = 50,
    page_no: int = 1,
) -> list[ResearchItem]:
    """拉取研报列表。

    - ts_code: 600000.SH / 600000；为空时按行业 / 全市场拉取
    - industry: '*' 全行业；或具体行业名（中文）
    - days: 回溯天数
    """
    end = datetime.now()
    begin = end - timedelta(days=max(days, 7))

    params: dict[str, str] = {
        "industryCode": industry if industry and industry != "*" else "*",
        "pageSize": str(page_size),
        "pageNo": str(page_no),
        "qType": "0",  # 0=全部行业研报；1=个股研报
        "sortFieldsCode": "-publishDate",
        "fields": "",
        "p": str(page_no),
        "pageNum": str(page_no),
        "pageNumber": str(page_no),
        "beginTime": begin.strftime("%Y-%m-%d"),
        "endTime": end.strftime("%Y-%m-%d"),
        "_": str(int(end.timestamp() * 1000)),
    }

    if ts_code:
        # 个股研报：qType 仍用 0（全部行业）+ code 过滤即可，qType=1 实测命中率低
        code = ts_code.split(".")[0]
        params["code"] = code

    url = LIST_URL + "?" + "&".join(f"{k}={v}" for k, v in params.items())
    payload = eastmoney_get_json(url, referer="https://data.eastmoney.com/")

    rows = payload.get("data") or []
    items: list[ResearchItem] = []
    for r in rows:
        info_code = r.get("infoCode") or r.get("encodeUrl") or ""
        if not info_code:
            continue
        items.append(
            ResearchItem(
                info_code=info_code,
                title=str(r.get("title") or "").strip(),
                org_name=r.get("orgSName") or r.get("orgName") or None,
                author=r.get("researcher") or None,
                publish_date=r.get("publishDate") or None,
                rating=str(r.get("emRatingName") or r.get("sRatingName") or "").strip() or None,
                rating_change=str(r.get("ratingChange") or "").strip() or None,
                ts_code=_to_ts_code(r.get("stockCode")),
                stock_name=r.get("stockName") or None,
                industry=r.get("indvInduName") or r.get("industryName") or None,
                pages=int(r.get("attachPages") or 0) or None,
                size_kb=(float(r.get("attachSize")) / 1024) if r.get("attachSize") else None,
                pdf_url=PDF_TPL.format(info_code=info_code),
                abstract=(r.get("encodeUrl") and None) or r.get("summary") or None,
            )
        )
    return items


def _download_research_pdf_candidate(
    info_code: str,
    *,
    dest_dir: str | Path = "reports/research",
    _candidate_state: dict[str, Any] | None = None,
) -> str:
    """Download a candidate without publishing an object before parsing."""
    info_code = info_code.strip()
    if not info_code:
        raise ValueError("info_code is empty")
    dest = Path(dest_dir)
    if not dest.is_absolute():
        dest = resolve_project_path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    file_path = dest / f"{info_code}.pdf"
    url = PDF_TPL.format(info_code=info_code)
    resource_identity = f"{info_code}|{file_path.resolve()}"
    created_by_call = False
    if _candidate_state is not None:
        _candidate_state.update(
            {
                "created": False,
                "cached": False,
                "path": project_relative_path(file_path),
                "resource_identity": resource_identity,
                "pdf_url": url,
            }
        )

    def download() -> dict[str, Any]:
        nonlocal created_by_call
        cached = file_path.exists() and file_path.stat().st_size > 1024 and is_pdf_file(file_path)
        if not cached:
            eastmoney_download_file(
                url,
                file_path,
                referer="https://data.eastmoney.com/",
                timeout=30,
                accept="application/pdf",
                max_bytes=int(settings.pdf_download_max_bytes),
                expected_magic=b"%PDF",
            )
            created_by_call = True
            if _candidate_state is not None:
                _candidate_state.update({"created": True, "cached": False})
        return {"path": project_relative_path(file_path), "cached": cached}

    download_result = load_pdf_resource_singleflight("eastmoney", resource_identity, "download", download)
    saved_path = str((download_result or {}).get("path") or "")
    resolved_saved = resolve_project_path(saved_path)
    if not saved_path or not is_pdf_file(resolved_saved):
        invalidate_pdf_resource_cache("eastmoney", resource_identity, "download")
        download_result = load_pdf_resource_singleflight("eastmoney", resource_identity, "download", download)
        saved_path = str((download_result or {}).get("path") or "")
        resolved_saved = resolve_project_path(saved_path)
    if not saved_path or not is_pdf_file(resolved_saved):
        raise RuntimeError(f"研报 PDF 下载异常（infoCode={info_code}）")
    if _candidate_state is not None:
        _candidate_state.update(
            {
                "created": created_by_call,
                "cached": not created_by_call,
                "path": saved_path,
                "resource_identity": resource_identity,
                "pdf_url": url,
            }
        )
    return saved_path


def _cleanup_research_pdf_candidate(path: str | Path, state: dict[str, Any]) -> None:
    if not bool(state.get("created")):
        return
    try:
        resolve_project_path(path).unlink(missing_ok=True)
    finally:
        identity = str(state.get("resource_identity") or "")
        if identity:
            invalidate_pdf_resource_cache("eastmoney", identity, "download")


def _archive_research_pdf_candidate(
    info_code: str,
    saved_path: str,
    state: dict[str, Any],
) -> dict[str, Any]:
    resource_identity = str(state["resource_identity"])

    def archive() -> dict[str, Any]:
        archive_metadata = {
            "source": "eastmoney_research",
            "info_code": info_code,
            "pdf_url": str(state["pdf_url"]),
        }
        if bool(state.get("cached")):
            archive_metadata["cached"] = True
        return store_file(
            saved_path,
            object_type="research_pdf",
            retention_days=3650,
            metadata=archive_metadata,
        )

    return load_pdf_resource_singleflight("eastmoney", resource_identity, "archive", archive)


def download_research_pdf(
    info_code: str,
    *,
    dest_dir: str | Path = "reports/research",
    require_archive: bool = False,
) -> str:
    """下载研报 PDF；保持直接调用的历史 best-effort 归档契约。"""
    candidate_state: dict[str, Any] = {}
    saved_path = _download_research_pdf_candidate(
        info_code,
        dest_dir=dest_dir,
        _candidate_state=candidate_state,
    )
    try:
        _archive_research_pdf_candidate(info_code, saved_path, candidate_state)
    except Exception as exc:  # noqa: BLE001
        if require_archive:
            raise
        logger.warning("research PDF object registration failed info_code=%s path=%s: %s", info_code, saved_path, exc)
    return saved_path


def _normalize_pdf_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _context(text: str, start: int, end: int, *, width: int = 90) -> str:
    left = max(0, start - width)
    right = min(len(text), end + width)
    return re.sub(r"\s+", " ", text[left:right]).strip()


def _to_number(value: str | None) -> float | None:
    if value is None:
        return None
    cleaned = str(value).strip().replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _unique_records(records: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for record in records:
        marker = tuple(record.get(key) for key in keys)
        if marker in seen:
            continue
        seen.add(marker)
        out.append(record)
    return out


def _extract_target_prices(text: str) -> list[dict[str, Any]]:
    label = r"(?:目标(?:价|价格|股价)|合理(?:价值|估值|价格)|target\s+price)"
    price = r"(?P<low>\d+(?:\.\d+)?)\s*(?:[-~至到]\s*(?P<high>\d+(?:\.\d+)?))?"
    unit = r"(?:元|人民币|CNY|RMB)?"
    patterns = [
        rf"{label}[^\d]{{0,32}}{price}\s*{unit}",
        rf"{price}\s*(?:元|人民币|CNY|RMB)[^\n。；;]{{0,32}}{label}",
    ]
    records: list[dict[str, Any]] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.I):
            low = _to_number(match.group("low"))
            high = _to_number(match.groupdict().get("high"))
            if low is None or low <= 0 or low > 10_000:
                continue
            high = high if high is not None and high > 0 else low
            if high < low:
                low, high = high, low
            records.append(
                {
                    "target_price_low": low,
                    "target_price_high": high,
                    "unit": "CNY",
                    "context": _context(text, match.start(), match.end()),
                }
            )
    return _unique_records(records, ("target_price_low", "target_price_high"))[:8]


def _numbers_after_metric(line: str, metric_pattern: str) -> list[float]:
    match = re.search(metric_pattern, line, flags=re.I)
    if not match:
        return []
    tail = line[match.end():]
    nums: list[float] = []
    number_pattern = r"(?<!\d)-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    for raw in re.findall(number_pattern, tail):
        value = _to_number(raw)
        if value is not None and not (1900 <= abs(value) <= 2100):
            nums.append(value)
    return nums


def _extract_years(fragment: str) -> list[int]:
    years: list[int] = []
    for start, end in re.findall(r"(?<!\d)(20[2-3]\d)\s*[-~至]\s*(20[2-3]\d)\s*年?", fragment):
        start_year = int(start)
        end_year = int(end)
        if start_year <= end_year <= start_year + 6:
            years.extend(range(start_year, end_year + 1))
    years.extend(int(y) for y in re.findall(r"(?<!\d)(20[2-3]\d)\s*[AaEe]?(?!\d)", fragment))
    out: list[int] = []
    seen: set[int] = set()
    for year in years:
        if year in seen:
            continue
        seen.add(year)
        out.append(year)
    return out


def _metric_record_score(record: dict[str, Any]) -> int:
    context = str(record.get("context") or "")
    score = 0
    if re.search(r"(?:预计|预测|分别|对应|forecast)", context, flags=re.I):
        score += scoring.EASTMONEY_RESEARCH_METRIC_FORECAST_SCORE
    if re.search(r"20[2-3]\d\s*[Ee]", context):
        score += scoring.EASTMONEY_RESEARCH_METRIC_YEAR_SCORE
    if re.search(r"20[2-3]\d\s*[-~至]\s*20[2-3]\d", context):
        score += scoring.EASTMONEY_RESEARCH_METRIC_YEAR_RANGE_SCORE
    if re.search(r"(?:前三季度|三季报|同比|增长率|增速)", context):
        score += scoring.EASTMONEY_RESEARCH_METRIC_YTD_PENALTY
    value = record.get("value")
    if (
        record.get("metric") == "net_profit"
        and isinstance(value, (int, float))
        and abs(value) < scoring.EASTMONEY_RESEARCH_TINY_PROFIT_ABS_MAX
    ):
        score += scoring.EASTMONEY_RESEARCH_METRIC_TINY_PROFIT_PENALTY
    return score


def _rank_metric_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique = _unique_records(records, ("metric", "year", "value"))
    unique.sort(key=lambda r: (-_metric_record_score(r), r.get("year") or 0, r.get("value") or 0))
    selected = unique[:12]
    selected.sort(key=lambda r: (r.get("year") or 0, str(r.get("metric") or ""), r.get("value") or 0))
    return selected


def _extract_metric_forecasts(text: str, *, metric: str, metric_pattern: str) -> list[dict[str, Any]]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    records: list[dict[str, Any]] = []
    last_years: list[int] = []
    for idx, line in enumerate(lines):
        line_years = _extract_years(line)
        if line_years:
            last_years = line_years
        if not re.search(metric_pattern, line, flags=re.I):
            continue
        source = line
        extended = " ".join(lines[idx: min(len(lines), idx + 2)])
        years = line_years or last_years or _extract_years(extended)
        if not years:
            continue
        values = _numbers_after_metric(source, metric_pattern)
        if len(values) < len(years):
            source = extended
            values = _numbers_after_metric(source, metric_pattern)
        if len(values) < len(years):
            values = [v for v in values if v not in years]
        for year, value in zip(years, values):
            money_unit = _metric_money_unit(source, metric_pattern=metric_pattern) if metric == "net_profit" else None
            record = {
                "metric": metric,
                "year": year,
                "value": _normalized_metric_value(value, metric=metric, money_unit=money_unit),
                "context": source[:260],
            }
            if metric == "net_profit":
                record["unit"] = "亿元" if money_unit else "unknown"
            records.append(record)

    if records:
        return _rank_metric_records(records)

    sentence_pattern = (
        r"(?P<year>20[2-3]\d)\s*[AaEe]?\s*年?[^\n。；]{0,36}"
        + metric_pattern
        + r"[^\d-]{0,16}(?P<value>-?\d+(?:\.\d+)?)"
    )
    for match in re.finditer(sentence_pattern, text, flags=re.I):
        value = _to_number(match.group("value"))
        if value is None:
            continue
        context = _context(text, match.start(), match.end())
        money_unit = _metric_money_unit(context, metric_pattern=metric_pattern) if metric == "net_profit" else None
        record = {
            "metric": metric,
            "year": int(match.group("year")),
            "value": _normalized_metric_value(value, metric=metric, money_unit=money_unit),
            "context": context,
        }
        if metric == "net_profit":
            record["unit"] = "亿元" if money_unit else "unknown"
        records.append(record)
    return _rank_metric_records(records)


def _metric_money_unit(context: str, *, metric_pattern: str) -> str | None:
    metric_match = re.search(metric_pattern, context, flags=re.I)
    unit_scope = context[metric_match.end():] if metric_match else context
    unit_match = re.search(r"(?:百万元|亿元|万元|百万|亿|万|元)", unit_scope)
    if unit_match is None:
        unit_match = re.search(r"(?:百万元|亿元|万元|百万|亿|万|元)", context)
    return unit_match.group(0) if unit_match else None


def _normalized_metric_value(value: float, *, metric: str, money_unit: str | None) -> float:
    if metric != "net_profit":
        return value
    normalized = cn_amount_to_yi(value, unit=money_unit)
    return float(normalized if normalized is not None else value)


def parse_research_pdf_insights(text: str) -> dict[str, Any]:
    """Extract decision-useful numbers from a research PDF text body."""
    target_prices = _extract_target_prices(text)
    eps_forecasts = _extract_metric_forecasts(text, metric="eps", metric_pattern=r"(?:EPS|每股收益)")
    net_profit_forecasts = _extract_metric_forecasts(
        text,
        metric="net_profit",
        metric_pattern=r"(?:归母净利润|归属于母公司(?:股东)?的?净利润|净利润(?!率))",
    )
    pe_forecasts = _extract_metric_forecasts(text, metric="pe", metric_pattern=r"(?:PE|P/E|市盈率)")
    return {
        "target_prices": target_prices,
        "eps_forecasts": eps_forecasts,
        "net_profit_forecasts": net_profit_forecasts,
        "pe_forecasts": pe_forecasts,
        "has_structured_numbers": bool(target_prices or eps_forecasts or net_profit_forecasts or pe_forecasts),
    }


def extract_research_pdf_text(
    info_code: str,
    *,
    max_pages: int = 12,
    max_chars: int = 30_000,
    require_archive: bool = False,
) -> dict[str, Any]:
    """Download a research PDF and extract text with pypdf when available."""
    candidate_state: dict[str, Any] = {}
    try:
        saved_path = _download_research_pdf_candidate(
            info_code,
            _candidate_state=candidate_state,
        )
    except BaseException:
        candidate_path = candidate_state.get("path")
        if candidate_path:
            _cleanup_research_pdf_candidate(str(candidate_path), candidate_state)
        raise
    pdf_path = resolve_project_path(saved_path)
    try:
        parsed = parse_pdf_isolated(
            pdf_path,
            max_pages=max_pages,
            max_chars=max_chars,
        )
    except PdfParserUnavailable:
        _cleanup_research_pdf_candidate(saved_path, candidate_state)
        return {
            "info_code": info_code,
            "path": saved_path,
            "parser": "pypdf",
            "parser_available": False,
            "text": "",
            "page_count": None,
            "parsed_pages": 0,
            "warnings": ["pypdf not installed or unavailable"],
        }
    except BaseException:
        _cleanup_research_pdf_candidate(saved_path, candidate_state)
        raise
    try:
        _archive_research_pdf_candidate(info_code, saved_path, candidate_state)
    except BaseException as exc:
        _cleanup_research_pdf_candidate(saved_path, candidate_state)
        if not isinstance(exc, Exception) or require_archive:
            raise
        logger.warning("research PDF object registration failed info_code=%s path=%s: %s", info_code, saved_path, exc)
    return {
        "info_code": info_code,
        "path": saved_path,
        **parsed,
    }


def analyze_research_pdf(
    info_code: str,
    *,
    max_pages: int = 12,
    max_chars: int = 30_000,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    require_archive: bool = False,
) -> dict[str, Any]:
    if progress_callback is not None:
        progress_callback(0, 3, "downloading PDF")
    if cancel_check is not None and cancel_check():
        return {"info_code": info_code, "cancelled": True, "stage": "before download"}
    extracted = extract_research_pdf_text(
        info_code,
        max_pages=max_pages,
        max_chars=max_chars,
        require_archive=require_archive,
    )
    if progress_callback is not None:
        progress_callback(1, 3, "PDF text extracted")
    if cancel_check is not None and cancel_check():
        return {
            "info_code": info_code,
            "path": extracted.get("path"),
            "cancelled": True,
            "stage": "after extraction",
        }
    text = extracted.get("text") or ""
    insights = parse_research_pdf_insights(text) if text else {
        "target_prices": [],
        "eps_forecasts": [],
        "net_profit_forecasts": [],
        "pe_forecasts": [],
        "has_structured_numbers": False,
    }
    if progress_callback is not None:
        progress_callback(2, 3, "structured numbers extracted")
    if cancel_check is not None and cancel_check():
        return {
            "info_code": info_code,
            "path": extracted.get("path"),
            "cancelled": True,
            "stage": "after structured extraction",
        }
    result = {
        "info_code": info_code,
        "pdf_url": PDF_TPL.format(info_code=info_code.strip()),
        "path": extracted.get("path"),
        "parser": extracted.get("parser"),
        "parser_available": extracted.get("parser_available"),
        "page_count": extracted.get("page_count"),
        "parsed_pages": extracted.get("parsed_pages"),
        "text_chars": len(text),
        "text_excerpt": text[:1200],
        "insights": insights,
        "warnings": extracted.get("warnings") or [],
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }
    if progress_callback is not None:
        progress_callback(3, 3, "done")
    return result


def serialize_items(items: list[ResearchItem]) -> list[dict[str, Any]]:
    return [asdict(i) for i in items]


POSITIVE_RATINGS = ("买入", "增持", "推荐", "强烈推荐", "跑赢", "优于", "overweight", "buy", "outperform")
NEGATIVE_RATINGS = ("减持", "卖出", "回避", "低于", "underperform", "sell", "reduce")
UPGRADE_WORDS = ("上调", "调高", "首次", "维持买入", "维持增持", "upgrade", "raise")
DOWNGRADE_WORDS = ("下调", "调低", "降低", "downgrade", "cut")


def _contains_any(text: str, needles: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(needle.lower() in lowered for needle in needles)


def _research_sentiment(item: ResearchItem) -> str:
    text = " ".join(str(part or "") for part in [item.title, item.rating, item.rating_change])
    if _contains_any(text, NEGATIVE_RATINGS) or _contains_any(text, DOWNGRADE_WORDS):
        return "negative"
    if _contains_any(text, POSITIVE_RATINGS) or _contains_any(text, UPGRADE_WORDS):
        return "positive"
    return "neutral"


def structure_research_items(items: list[ResearchItem]) -> dict[str, Any]:
    """Compress research reports into decision-oriented signals."""
    sentiments = Counter(_research_sentiment(item) for item in items)
    ratings = Counter((str(item.rating) if item.rating not in (None, "") else "N/A") for item in items)
    changes = Counter((str(item.rating_change) if item.rating_change not in (None, "") else "N/A") for item in items)
    orgs = Counter((item.org_name or "N/A") for item in items)
    latest = items[0] if items else None
    positive = sentiments.get("positive", 0)
    negative = sentiments.get("negative", 0)
    if positive > negative and positive >= max(1, len(items) * scoring.EASTMONEY_RESEARCH_POSITIVE_MIN_SHARE):
        consensus = "positive"
    elif negative > positive:
        consensus = "negative"
    elif items:
        consensus = "mixed"
    else:
        consensus = "none"
    confidence = 0.0
    if items:
        confidence = min(
            scoring.EASTMONEY_RESEARCH_CONFIDENCE_MAX,
            scoring.EASTMONEY_RESEARCH_CONFIDENCE_BASE
            + min(len(items), scoring.EASTMONEY_RESEARCH_ITEM_CONFIDENCE_CAP) * scoring.EASTMONEY_RESEARCH_ITEM_CONFIDENCE_STEP
            + min(len(orgs), scoring.EASTMONEY_RESEARCH_ORG_CONFIDENCE_CAP) * scoring.EASTMONEY_RESEARCH_ORG_CONFIDENCE_STEP,
        )
        if consensus in {"positive", "negative"}:
            confidence += scoring.EASTMONEY_RESEARCH_DIRECTION_CONFIDENCE_BONUS
    key_points: list[str] = []
    if latest:
        key_points.append(f"latest: {latest.publish_date or 'N/A'} {latest.org_name or ''} {latest.rating or 'N/A'}")
    if ratings:
        name, count = ratings.most_common(1)[0]
        key_points.append(f"top_rating: {name} x{count}")
    if changes and changes.most_common(1)[0][0] != "N/A":
        name, count = changes.most_common(1)[0]
        key_points.append(f"rating_change: {name} x{count}")
    covered_orgs = [org for org in orgs if org != "N/A"]
    if covered_orgs:
        key_points.append(f"coverage_orgs: {len(covered_orgs)}")
    return {
        "count": len(items),
        "latest_publish_date": latest.publish_date if latest else None,
        "latest_title": latest.title if latest else None,
        "latest_rating": latest.rating if latest else None,
        "latest_rating_change": latest.rating_change if latest else None,
        "consensus": consensus,
        "confidence": round(confidence, 2),
        "sentiment_counts": dict(sentiments),
        "rating_distribution": dict(ratings.most_common(8)),
        "rating_change_distribution": dict(changes.most_common(8)),
        "top_orgs": [{"org": org, "count": count} for org, count in orgs.most_common(8) if org != "N/A"],
        "key_points": key_points,
        "recent": [asdict(item) for item in items[:8]],
    }


def _research_source(item: ResearchItem) -> dict[str, Any]:
    return {
        "info_code": item.info_code,
        "title": item.title,
        "org_name": item.org_name,
        "publish_date": item.publish_date,
        "rating": item.rating,
        "rating_change": item.rating_change,
        "pdf_url": item.pdf_url,
    }


def build_research_pdf_consensus(items: list[ResearchItem], *, max_reports: int = 3) -> dict[str, Any]:
    """Parse recent PDFs and aggregate target price / forecast consensus."""
    parsed_reports: list[dict[str, Any]] = []
    target_records: list[dict[str, Any]] = []
    forecast_records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for item in items[: max(0, max_reports)]:
        source = _research_source(item)
        try:
            parsed = analyze_research_pdf(item.info_code, max_pages=10, max_chars=25_000)
        except Exception as exc:  # noqa: BLE001
            errors.append({"info_code": item.info_code, "title": item.title, "error": str(exc)[:240]})
            continue

        insights = parsed.get("insights") or {}
        parsed_reports.append(
            {
                **source,
                "parser_available": parsed.get("parser_available"),
                "text_chars": parsed.get("text_chars"),
                "has_structured_numbers": insights.get("has_structured_numbers"),
                "warnings": parsed.get("warnings") or [],
            }
        )
        for record in insights.get("target_prices") or []:
            low = _to_number(record.get("target_price_low"))
            high = _to_number(record.get("target_price_high"))
            if low is None or high is None:
                continue
            target_records.append(
                {
                    **source,
                    "target_price_low": low,
                    "target_price_high": high,
                    "target_price_mid": round((low + high) / 2, 4),
                    "context": record.get("context"),
                }
            )
        for metric_key in ("eps_forecasts", "net_profit_forecasts", "pe_forecasts"):
            for record in insights.get(metric_key) or []:
                year = record.get("year")
                value = _to_number(record.get("value"))
                metric = record.get("metric")
                if not isinstance(year, int) or value is None or not metric:
                    continue
                forecast_records.append(
                    {
                        **source,
                        "metric": metric,
                        "year": year,
                        "value": value,
                        "unit": record.get("unit"),
                        "context": record.get("context"),
                    }
                )

    target_consensus: dict[str, Any] = {
        "count": len(target_records),
        "low": None,
        "high": None,
        "avg_low": None,
        "avg_high": None,
        "avg_mid": None,
        "sources": target_records[:8],
    }
    if target_records:
        lows = [r["target_price_low"] for r in target_records]
        highs = [r["target_price_high"] for r in target_records]
        mids = [r["target_price_mid"] for r in target_records]
        target_consensus.update(
            {
                "low": min(lows),
                "high": max(highs),
                "avg_low": round(mean(lows), 4),
                "avg_high": round(mean(highs), 4),
                "avg_mid": round(mean(mids), 4),
            }
        )

    forecast_consensus: dict[str, list[dict[str, Any]]] = {}
    buckets: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for record in forecast_records:
        if record.get("metric") == "net_profit" and record.get("unit") != "亿元":
            continue
        buckets.setdefault((str(record["metric"]), int(record["year"])), []).append(record)
    for (metric, year), records in sorted(buckets.items(), key=lambda item: (item[0][0], item[0][1])):
        values = [float(r["value"]) for r in records]
        forecast_consensus.setdefault(metric, []).append(
            {
                "year": year,
                "avg_value": round(mean(values), 4),
                "count": len(records),
                "min_value": round(min(values), 4),
                "max_value": round(max(values), 4),
                "sources": records[:6],
                **({"unit": "亿元"} if metric == "net_profit" else {}),
            }
        )

    return {
        "pdf_parse": {
            "checked": min(len(items), max_reports),
            "parsed": len(parsed_reports),
            "errors": errors[:8],
        },
        "target_price_consensus": target_consensus,
        "forecast_consensus": forecast_consensus,
        "parsed_reports": parsed_reports,
    }


def fetch_research_signals(
    *,
    ts_code: str | None = None,
    industry: str = "*",
    days: int = 365,
    page_size: int = 50,
) -> dict[str, Any]:
    items = fetch_research_list(ts_code=ts_code, industry=industry, days=days, page_size=page_size)
    summary = structure_research_items(items)
    if ts_code:
        summary.update(build_research_pdf_consensus(items, max_reports=3))
    return {
        "ts_code": ts_code,
        "industry": industry,
        "days": days,
        "source": "eastmoney_reportapi",
        "summary": summary,
        "items": serialize_items(items),
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }
