"""C-1c-ii 渠道 B:投资者关系活动记录表(巨潮·深+北 0.8 骨干·LLM 确认·复用 C-1a 框架)。

- **fetch(契约钉死·探针)**:POST hisAnnouncement/query form-urlencoded(复用 cninfo_client 基座);
  `searchkey=投资者关系活动记录表`·`column` 留空·**pageSize=30 硬编码**(50 重复第一页·禁用);
  停止=`hasMore=false` 或本页 rows<30;**totalpages 不可信·禁作循环边界**(7d totalpages=3 但
  page4 还有行)。市场判定**不依赖 category/columnId/column**(混返)·以 secCode 经
  `eastmoney_zt_pool_service.code_to_ts_code` 推(920/900 坑 DT-SEATS 已修·**严禁**本地
  `_infer_ts_code`/`_suffix_from_org_id` 再手写)·剔 HK/OTHER;标题松筛容错错字变体
  (探针实抓「投资者活动关系记录表」001237)。缺 announcementId 行诚实丢弃+log(DE-FAB·幂等键)。
- **confirm + attach**:PENDING 记录 → `_extract_pdf_body`(复用·8 页/25k·记录表通常几页够)→
  LLM 判「记录表正文是否确认该票与候选 node/driver 关系」——候选=该 ts_code 的 ACTIVE+PROPOSED
  mapping(bound 花费·一 record 一 call 判全候选);**强制引用原文·snippet 须逐字在正文中**·
  无据不入(DE-FAB);`llm_verdicts` 缓存防重复 LLM + `check_llm_budget` 护栏(超限停轮·剩余留
  PENDING 下轮续);确认 → `upgrade_relation_strength(mapping, ref, 0.8)`(C-1a 唯一上调通道)。
- **coverage=SZSE+BJ(沪市 v1 诚实空缺·已裁)**:探针证伪巨潮沪市渠道(SH=5/30d 噪声级);
  沪市确认档走 0.65 公告档进 secondary·不 pad 不假装统一;健康登记注明覆盖。
- 调度:周级内联 job·周六 21:30(量级≈百条/4 页/0.7s·C-0b 20:00 后·C-1b 22:00 前·周日 C-2 前)。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Callable

from src.infrastructure.postgres import execute, fetch_all
from src.services.ops.mapping_evidence_service import TIER_IR_RECORD, upgrade_relation_strength
from src.services.providers.cninfo_client_service import (
    _base_payload,
    _parse_date,
    _post_cninfo,
    normalize_cninfo_pdf_url,
)
from src.services.providers.eastmoney_zt_pool_service import code_to_ts_code

logger = logging.getLogger(__name__)

IR_KIND = "ir_record"
IR_SEARCHKEY = "投资者关系活动记录表"
IR_PAGE_SIZE = 30  # 契约硬编码:pageSize=50 重复第一页(探针)·禁改
IR_TITLE_PATTERN = re.compile(r"投资者.{0,6}(关系|活动).{0,6}记录表")  # 松筛容错错字变体(001237)
LLM_FEATURE = "ir_record_confirm"
_SYSTEM_PROMPT = "你判断投资者关系活动记录表正文是否确认公司与产业链主题/节点的关系。只返回 JSON。"
_MAX_PAGES = 40          # 兜底护栏(周窗≈4 页·防 hasMore 假死循环;非 totalpages)


class ConfirmBudgetStop(RuntimeError):
    """chat 返 llm_degraded(预算/降级)→ 停轮(剩余留 PENDING 下轮续·非记录级失败)。"""
_PDF_TEXT_LIMIT = 10_000  # LLM 输入正文截断(记录表几页·10k 字符够)
_CONFIRM_BATCH_LIMIT = 50  # 每轮 confirm 上限(bound LLM 花费)


# ---------------------------------------------------------------------------
# fetch(契约:分页/松筛/code_to_ts_code/幂等键)
# ---------------------------------------------------------------------------


def fetch_ir_records(*, days: int = 7, end_date: date | None = None) -> dict[str, Any]:
    end = end_date or date.today()
    begin = end - timedelta(days=max(1, int(days)))
    inserted = 0
    duplicate = 0
    seen = 0
    filtered_title = 0
    skipped_no_id = 0
    skipped_market = 0
    skipped_no_date = 0
    pages = 0
    error: str | None = None
    try:
        for page in range(1, _MAX_PAGES + 1):
            payload = _base_payload(limit=IR_PAGE_SIZE, begin=begin, end=end)  # 无 ts_code → column ""
            payload["searchkey"] = IR_SEARCHKEY
            payload["pageNum"] = str(page)
            payload["isHLtitle"] = "false"  # 关高亮:<em> 标签会打断标题正则
            data = _post_cninfo(payload)
            rows = data.get("announcements") or []
            pages += 1
            seen += len(rows)
            for row in rows:
                outcome = _ingest_row(row)
                if outcome == "inserted":
                    inserted += 1
                elif outcome == "duplicate":
                    duplicate += 1  # 幂等键命中(重拉窗口重叠·非新增)
                elif outcome == "filtered_title":
                    filtered_title += 1
                elif outcome == "no_id":
                    skipped_no_id += 1
                elif outcome == "market":
                    skipped_market += 1
                elif outcome == "no_date":
                    skipped_no_date += 1
            # 契约停止条件:hasMore=false 或本页 <30;totalpages 不可信·禁作边界
            if not data.get("hasMore") or len(rows) < IR_PAGE_SIZE:
                break
    except Exception as exc:  # noqa: BLE001 - DE-FAB:拉取失败显式记·已入库部分保留
        error = str(exc)[:300]
        logger.warning("ir_record fetch failed page≈%s: %s", pages + 1, exc)
    stats = {
        "pages": pages,
        "seen": seen,
        "inserted": inserted,  # 真新增(rowcount≥1);health sample_size 用此值(信号诚实)
        "duplicate": duplicate,
        "filtered_title": filtered_title,
        "skipped_no_id": skipped_no_id,  # DE-FAB:缺 announcementId 诚实丢(幂等键不造)
        "skipped_market": skipped_market,  # 剔 HK/OTHER
        "skipped_no_date": skipped_no_date,
        "error": error,
        "degraded": bool(error),
    }
    _report_health(stats)
    return stats


def _ingest_row(row: dict[str, Any]) -> str:
    title = str(row.get("announcementTitle") or "").strip()
    if not IR_TITLE_PATTERN.search(title):
        return "filtered_title"
    ann_id = str(row.get("announcementId") or row.get("id") or "").strip()
    if not ann_id:
        logger.warning("ir_record 缺 announcementId 丢弃(DE-FAB): title=%s secCode=%s", title[:50], row.get("secCode"))
        return "no_id"
    sec_code = str(row.get("secCode") or "").strip()
    ts_code = code_to_ts_code(sec_code)  # 契约:复用 DT-SEATS 修法(920→BJ/900→SH)·禁本地 _infer
    if not str(ts_code).endswith((".SZ", ".SH", ".BJ")):
        return "market"  # HK/OTHER(5 位港股码等推不出 A 股后缀)剔除
    ann_date = _parse_date(row.get("announcementTime") or row.get("announcementDate"))
    if ann_date is None:
        logger.warning("ir_record 缺 announcementTime 丢弃(DE-FAB): announcement_id=%s", ann_id)
        return "no_date"
    rowcount = execute(
        # tenant-ok: 全局证据源表;幂等键 announcement_id(裁定 A 案)·重拉 DO NOTHING。
        # C-1c-ii-FIX:接住 rowcount(execute 已返)——DO NOTHING 冲突返 0 → duplicate(计数诚实)。
        """
        INSERT INTO ir_record (
            ts_code, sec_code, org_id, title, announcement_id, ann_date, adjunct_url, raw
        )
        VALUES (
            :ts_code, :sec_code, :org_id, :title, :announcement_id,
            CAST(:ann_date AS timestamptz), :adjunct_url, CAST(:raw AS jsonb)
        )
        ON CONFLICT (announcement_id) DO NOTHING
        """,
        {
            "ts_code": str(ts_code),
            "sec_code": sec_code or None,
            "org_id": row.get("orgId"),
            "title": title,
            "announcement_id": ann_id,
            "ann_date": ann_date.isoformat(),
            "adjunct_url": normalize_cninfo_pdf_url(row.get("adjunctUrl")),
            "raw": json.dumps(row, ensure_ascii=False, default=str),
        },
    )
    return "inserted" if int(rowcount or 0) >= 1 else "duplicate"


def _report_health(stats: dict[str, Any]) -> None:
    try:
        from src.services.data_sync.data_source_health_service import record_source_health

        record_source_health(
            source_key="ir_record:cninfo",
            label="IR 记录表·巨潮(渠道 B·覆盖 SZ+BJ·沪市 v1 空缺)",
            category="evidence_source",
            status="FAIL" if stats.get("error") else "OK",
            sample_size=int(stats.get("inserted") or 0),
            error_message=stats.get("error"),
        )
    except Exception:  # noqa: BLE001 - 健康上报失败不影响拉取
        logger.debug("ir_record health report failed", exc_info=True)


# ---------------------------------------------------------------------------
# confirm + attach(LLM 确认 → C-1a 一次性上调 0.8)
# ---------------------------------------------------------------------------


def _candidate_mappings(ts_code: str) -> list[dict[str, Any]]:
    return fetch_all(
        # tenant-ok: 全局图谱(候选=该票 ACTIVE+PROPOSED·bound LLM 输入;DEMOTED 由 C-1a 框架
        # 只挂不动·但此处直接不进候选[无确认价值不烧预算];ARCHIVED 退出影子链)。
        """
        SELECT id, topic, industry_chain_node
        FROM a_share_mappings
        WHERE ts_code = :ts_code AND status IN ('ACTIVE', 'PROPOSED')
        ORDER BY id
        """,
        {"ts_code": str(ts_code).upper()},
    )


def _default_llm_call() -> Callable[[str], str] | None:
    """走 llm_service.chat(task_type=ir_record_confirm·DeepSeek 专线经 TASK_PROVIDER_OVERRIDE·
    system 走 payload 覆盖模板·照 concept_merger 形制);profile 缺 → None(诚实 skip)。"""
    from src.services.ops import config_service

    if not config_service.get_llm_runtime_profile(None, None):
        return None

    def call(prompt: str) -> str:
        from src.domain.schemas import LLMChatRequest
        from src.services.llm.llm_service import chat

        out = chat(
            LLMChatRequest(
                task_type=LLM_FEATURE,
                system=_SYSTEM_PROMPT,
                prompt=prompt,
                temperature=0.0,
                max_tokens=1200,  # 回落 System profile 时的输出上限;DeepSeek 专线由 override extra 4096 覆盖
            )
        )
        if out.get("llm_degraded"):
            raise ConfirmBudgetStop(str(out.get("degraded_reason") or "llm budget exceeded"))
        content = out.get("content")
        if not content:
            raise ValueError("empty llm content")
        return str(content)

    return call


def _budget_allowed() -> tuple[bool, str | None]:
    """预算护栏:查失败按不放行(护栏失效 ≠ 放行)。"""
    try:
        from src.infrastructure.llm_usage_meter import check_llm_budget

        verdict = check_llm_budget(feature=LLM_FEATURE, user_id=None)
        return bool(verdict.get("allowed")), verdict.get("reason")
    except Exception as exc:  # noqa: BLE001
        return False, f"budget check failed: {exc}"


def _confirm_prompt(text: str, ts_code: str, candidates: list[dict[str, Any]]) -> str:
    payload = [
        {"mapping_id": str(c["id"]), "topic": c.get("topic"), "node": c.get("industry_chain_node")}
        for c in candidates
    ]
    return (
        f"上市公司 {ts_code} 的投资者关系活动记录表正文如下。判断正文是否**确认**该公司与下列候选"
        "产业链主题/节点的关系:只有正文明确、可逐字引用地确认(如公司答复产品/客户/产能/订单涉及该节点)"
        "才算 confirmed;推测、投资者提问本身、未答复、泛泛而谈不算。snippet 必须是正文逐字片段。\n\n"
        f"候选(JSON):{json.dumps(payload, ensure_ascii=False)}\n\n"
        f"正文:\n{text[:_PDF_TEXT_LIMIT]}\n\n"
        '只返回合法 JSON:{"verdicts":[{"mapping_id":"...","confirmed":false,"snippet":null}]}'
    )


def _parse_verdicts(content: str | None) -> dict[str, dict[str, Any]] | None:
    if not content:
        return None
    stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.S)
    try:
        parsed = json.loads(stripped)
    except (TypeError, ValueError):
        match = re.search(r"\{.*\}", stripped, flags=re.S)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
        except (TypeError, ValueError):
            return None
    verdicts = parsed.get("verdicts") if isinstance(parsed, dict) else None
    if not isinstance(verdicts, list):
        return None
    out: dict[str, dict[str, Any]] = {}
    for item in verdicts:
        if isinstance(item, dict) and str(item.get("mapping_id") or "").strip():
            out[str(item["mapping_id"])] = {"confirmed": bool(item.get("confirmed")), "snippet": item.get("snippet")}
    return out


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _update_record(record_id: Any, status: str, verdicts: dict[str, Any]) -> None:
    execute(
        # tenant-ok: 全局证据源表(判定缓存回写·防重复 LLM 花费)。
        """
        UPDATE ir_record
        SET confirm_status = :status, llm_verdicts = CAST(:verdicts AS jsonb), updated_at = now()
        WHERE id = :id
        """,
        {"status": status, "verdicts": json.dumps(verdicts, ensure_ascii=False), "id": record_id},
    )


def confirm_pending_ir_records(
    llm_call: Callable[[str], str] | None = None,
    *,
    limit: int = _CONFIRM_BATCH_LIMIT,
) -> dict[str, Any]:
    if llm_call is None:
        llm_call = _default_llm_call()
        if llm_call is None:
            return {"skipped": True, "reason": "no llm profile", "confirmed": 0}  # 诚实 skip
    records = fetch_all(
        # tenant-ok: 全局证据源表(PENDING 批·bound 花费·budget 停轮剩余下轮续)。
        """
        SELECT id, ts_code, announcement_id, adjunct_url, llm_verdicts
        FROM ir_record
        WHERE confirm_status = 'PENDING'
        ORDER BY ann_date DESC
        LIMIT :limit
        """,
        {"limit": int(limit)},
    )
    processed = 0
    confirmed_records = 0
    rejected_records = 0
    skipped_records = 0
    attached = 0
    snippet_mismatch = 0
    degrade_reasons: list[dict[str, Any]] = []
    for record in records:
        allowed, reason = _budget_allowed()
        if not allowed:
            degrade_reasons.append({"stage": f"record:{record.get('announcement_id')}", "reason": str(reason or "budget exceeded")})
            break  # 剩余留 PENDING·下轮续(不硬闯预算)
        processed += 1
        ts_code = str(record.get("ts_code") or "").upper()
        candidates = _candidate_mappings(ts_code)
        cached = record.get("llm_verdicts")
        if isinstance(cached, str):
            try:
                cached = json.loads(cached)
            except (TypeError, ValueError):
                cached = {}
        verdicts: dict[str, Any] = dict(cached) if isinstance(cached, dict) else {}
        if not candidates:
            verdicts["_reason"] = "no candidate mappings"
            _update_record(record["id"], "SKIPPED", verdicts)
            skipped_records += 1
            continue
        pdf = _extract_pdf_body({"url": record.get("adjunct_url"), "announcement_id": record.get("announcement_id"), "id": None})
        text = str(pdf.get("text") or "")
        if not text:
            verdicts["_reason"] = f"pdf_extract_failed: {pdf.get('status')}"
            _update_record(record["id"], "SKIPPED", verdicts)  # 不无限重试·原因留痕(DE-FAB)
            skipped_records += 1
            continue
        pending_candidates = [c for c in candidates if str(c["id"]) not in verdicts]  # 缓存防重复 LLM
        if pending_candidates:
            try:
                content = llm_call(_confirm_prompt(text, ts_code, pending_candidates))
            except ConfirmBudgetStop as exc:
                degrade_reasons.append({"stage": f"record:{record.get('announcement_id')}", "reason": str(exc)[:200]})
                break  # 预算/降级停轮(剩余留 PENDING 下轮续)
            except Exception as exc:  # noqa: BLE001 - 记录级失败隔离·留 PENDING 下轮续
                degrade_reasons.append({"stage": f"record:{record.get('announcement_id')}", "reason": f"llm error: {str(exc)[:200]}"})
                continue
            parsed = _parse_verdicts(content)
            if parsed is None:
                degrade_reasons.append({"stage": f"record:{record.get('announcement_id')}", "reason": "llm 输出不可解析(留 PENDING)"})
                continue
            verdicts.update(parsed)
        record_confirmed = False
        normalized_text = _norm(text)
        for candidate in candidates:
            verdict = verdicts.get(str(candidate["id"])) or {}
            snippet = verdict.get("snippet")
            if not verdict.get("confirmed"):
                continue
            if not snippet or _norm(snippet) not in normalized_text:
                snippet_mismatch += 1  # 强制引用原文:无引用/引用不实 = 无据不入(DE-FAB·防幻觉)
                verdicts[str(candidate["id"])] = {"confirmed": False, "snippet": snippet, "_reason": "snippet_not_in_text"}
                continue
            ref = {
                "kind": IR_KIND,
                "ref_id": f"ir:{record.get('announcement_id')}",
                "url": record.get("adjunct_url"),
                "snippet": str(snippet)[:500],
                "confidence_tier": TIER_IR_RECORD,
                "observed_at": datetime.now().isoformat(timespec="seconds"),
            }
            out = upgrade_relation_strength(str(candidate["id"]), ref, TIER_IR_RECORD)
            if out.get("ok"):
                attached += 1
                record_confirmed = True
        status = "CONFIRMED" if record_confirmed else "REJECTED"
        _update_record(record["id"], status, verdicts)
        if record_confirmed:
            confirmed_records += 1
        else:
            rejected_records += 1
    return {
        "skipped": False,
        "processed": processed,
        "confirmed_records": confirmed_records,
        "rejected_records": rejected_records,
        "skipped_records": skipped_records,
        "attached": attached,
        "snippet_mismatch": snippet_mismatch,
        "degraded": bool(degrade_reasons),
        "degrade_reasons": degrade_reasons,
    }


def _extract_pdf_body(news: dict[str, Any]) -> dict[str, Any]:
    """薄壳:复用 announcement_parser 的 PDF 抽取链(pypdf·8 页/25k·id=None 时 asset 登记内部跳过)。"""
    from src.services.ops.announcement_parser_service import _extract_pdf_body as _parser_extract

    return _parser_extract(news)


def run_ir_record_scan(llm_call: Callable[[str], str] | None = None, *, days: int = 7) -> dict[str, Any]:
    """周级入口:fetch(周窗增量) + confirm/attach(LLM 确认 → 0.8)。"""
    fetch_stats = fetch_ir_records(days=days)
    confirm_stats = confirm_pending_ir_records(llm_call)
    return {"fetch": fetch_stats, "confirm": confirm_stats}
