"""announcement_parser 共享基座（CONSOLIDATE T2-SLIMMING GFS-R2 拆分）。

imports + 公告类型/价值规则 + tiny coercion utils（_metadata_dict / _date_value，
candidates 与 insights 都用到）。其余 parts 子模块 `from ...common import *` 取这些；
行为逐字搬自原 announcement_parser_service.py，零逻辑改。
"""
from __future__ import annotations

import logging
import hashlib
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy import text

from src.config import scoring_constants as scoring
from src.config.settings import resolve_project_path
from src.infrastructure.postgres import session_scope
from src.services.providers.cninfo_client_service import download_cninfo_pdf, normalize_cninfo_pdf_url
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    mark_unit_failed,
    mark_unit_ok,
    mark_units_ok_bulk,
    prepare_sync_units,
    reclaim_stale_units,
    unit_status_counts,
)
from src.services.data_sync.unit_runner import run_unit_replan_loop
from src.services.news.news_dedup_service import register_news_object_ref
from src.services.providers.object_storage_service import store_file
from src.services.event_query_service import (
    list_announcement_insights_pg,
    list_unparsed_announcement_news_pg,
    bulk_upsert_announcement_insights_pg,
    upsert_announcement_insight_pg,
)
from src.utils.coercion import parse_json as _parse_json

logger = logging.getLogger(__name__)


TYPE_RULES: list[tuple[str, list[str]]] = [
    ("earnings", ["业绩", "财报", "年度报告", "季度报告", "利润", "净利润", "营收"]),
    ("buyback", ["回购"]),
    ("shareholder_change", ["增持", "减持", "权益变动", "持股变动"]),
    ("dividend", ["分红", "利润分配", "派息", "派发", "转增"]),
    ("guarantee", ["担保", "财务资助"]),
    ("major_contract", ["重大合同", "中标", "订单", "框架协议", "合作协议"]),
    ("restructuring", ["重组", "收购", "并购", "资产购买", "资产出售"]),
    ("financing", ["定增", "可转债", "债券", "融资", "配股"]),
    ("litigation", ["诉讼", "仲裁", "处罚", "立案调查", "监管函"]),
    ("meeting", ["股东会", "董事会", "监事会", "会议资料", "决议"]),
]

HIGH_VALUE_RULES: list[tuple[str, int, list[str]]] = [
    ("financial_report", 70, ["年度报告", "半年度报告", "季度报告", "一季报", "三季报", "业绩预告", "业绩快报", "利润分配"]),
    ("dividend", 65, ["分红", "权益分派", "派息", "转增", "现金红利"]),
    ("shareholder_change", 65, ["减持", "增持", "权益变动", "回购", "质押", "解押"]),
    ("restructuring", 75, ["重大资产重组", "重组", "并购", "收购", "资产出售", "资产购买"]),
    ("risk", 80, ["处罚", "立案调查", "监管函", "诉讼", "仲裁", "退市", "违约", "冻结", "无法表示意见"]),
    ("major_contract", 65, ["重大合同", "中标", "订单", "框架协议", "合作协议"]),
    ("financing", 60, ["定增", "配股", "可转债", "债券", "融资"]),
    ("liability", 60, ["担保", "财务资助", "借款", "债务", "逾期"]),
]

LOW_VALUE_RULES: list[tuple[str, int, list[str]]] = [
    ("meeting_notice", -30, ["股东大会通知", "召开股东大会", "临时股东大会"]),
    ("routine_resolution", -20, ["董事会决议", "监事会决议"]),
    ("independent_opinion", -25, ["独立董事意见", "法律意见书"]),
    ("charter", -20, ["章程修订", "公司章程"]),
    ("ir_record", -20, ["投资者关系活动记录"]),
    ("routine_progress", -15, ["进展公告", "提示性公告", "补充公告", "更正公告"]),
]

def _metadata_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    parsed = _parse_json(value, {})
    return parsed if isinstance(parsed, dict) else {}


def _date_value(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None



__all__ = [
    "logging", "hashlib", "re", "ThreadPoolExecutor", "as_completed", "date", "datetime",
    "Any", "Callable", "text", "scoring", "resolve_project_path", "session_scope",
    "download_cninfo_pdf", "normalize_cninfo_pdf_url", "claim_sync_units", "mark_unit_failed",
    "mark_unit_ok", "mark_units_ok_bulk", "prepare_sync_units", "reclaim_stale_units",
    "unit_status_counts", "run_unit_replan_loop", "register_news_object_ref", "store_file",
    "list_announcement_insights_pg", "list_unparsed_announcement_news_pg",
    "bulk_upsert_announcement_insights_pg", "upsert_announcement_insight_pg", "_parse_json",
    "logger", "TYPE_RULES", "HIGH_VALUE_RULES", "LOW_VALUE_RULES",
    "_metadata_dict", "_date_value",
]
