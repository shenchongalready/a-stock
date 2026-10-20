"""C-1d 互动易问答证据(巨潮 irm·深市 only 0.8 最强档·LLM 确认·收尾 C-1·复用 C-1a 框架)。

- **2-step fetcher(契约逐字·[[cninfo-irm-shenzhen-only]] 探针钉死)**:
  步1 POST /newircs/index/queryKeyboardInfo **form-urlencoded `keyWord=6位码`(非 JSON·JSON 返
  HTML)** → data[0].secid=orgId(缓存进 org_id 列·每票一次);
  步2 POST /newircs/company/question **参数全 query string·body 留空(否则 400)** →
  rows[](mainContent 提问[零效力·散户提问是题材造谣温床]/attachedContent 公司回复[可空·效力
  载体]/attachedAuthor/pubDate 毫秒)。零鉴权仅 UA;外呼走 http_client 基座(铁律);
  模块级 throttle serial ≥1s(cninfo 域·不挤东财单点锁)。
- **.SZ gate(探针证伪沪市)**:仅 `.SZ` 票调步2——沪市 secid 存在≠覆盖(company/question 返 0·
  不白打);coverage=SZSE·沪市 v1 诚实空缺(e互动 backlog)·BJ 待探针。
- **分页**:停止=本页 rows<pageSize + _MAX_PAGES 兜底;响应 total 仅记录**不作循环边界**
  (ir_record totalpages 教训)。增量 startDay 锚 per-ts max(pub_date)·首拉 365 天窗。
- **幂等 B 案(裁定)**:content_hash=hash(mainContent)——公司**答复到达时更新原行**
  (DO UPDATE SET attached_content/attached_author + confirm_status='PENDING' 重新确认·
  WHERE 旧 attached 为空),一问一行不并存;RETURNING (xmax=0) 拆 inserted/answer_updated/
  duplicate(计数诚实·C-1c-ii-FIX 同精神)。
- **confirm(仿 C-1c-ii·无 PDF)**:确认文本=attached_content 直接在库;LLM 判「公司回复是否
  确认该票与候选 node/driver 关系」(提问仅作上下文·判定只认回复);**强制引用硬门:snippet
  逐字(去空白)在 attached_content 内**·无据不入;attachedContent 空 → SKIPPED(no_answer);
  llm_verdicts 缓存 + check_llm_budget(feature='investor_qa_confirm') 超限停轮;
  确认 → upgrade_relation_strength(mapping, ref, 0.8)·kind='investor_qa'(C-1a 上线真相·
  非 irm_qa)·ref_id='qa:{id}'·url=null(互动易无稳定详情页 URL·以 snippet 为准)。
- 调度:task news.investor_qa_sync(task queue 非内联·几百 .SZ 票 × ≥1s ≈ 十几分钟)+
  job investor_qa_scan 周六 20:30 enqueue(C-0b 20:00 后·公告 21:00 前)。
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable
from urllib.parse import urlencode

from src.config.runtime_env import env_interval_seconds
from src.infrastructure.http_client import get_shared_http_client
from src.infrastructure.postgres import execute, fetch_all
from src.services.ops.ir_record_service import _norm, _parse_verdicts
from src.services.ops.mapping_evidence_service import TIER_INVESTOR_QA, upgrade_relation_strength
from src.services.providers.cninfo_client_service import _parse_date

logger = logging.getLogger(__name__)

QA_KIND = "investor_qa"  # C-1a 上线真相(EVIDENCE_TIERS 键)·非契约草案 irm_qa
IRM_KEYBOARD_URL = "https://irm.cninfo.com.cn/newircs/index/queryKeyboardInfo"
IRM_QUESTION_URL = "https://irm.cninfo.com.cn/newircs/company/question"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 InvestorQA/1.0"
QA_PAGE_SIZE = 30
_MAX_PAGES = 40           # 兜底护栏(per 票问答量长尾·探针 total 最大 70≈3 页)
_FIRST_PULL_DAYS = 365    # 首拉窗
LLM_FEATURE = "investor_qa_confirm"
_SYSTEM_PROMPT = "你判断互动易问答中公司回复是否确认公司与产业链主题/节点的关系。只返回 JSON。"
_CONFIRM_BATCH_LIMIT = 50


class ConfirmBudgetStop(RuntimeError):
    """chat 返 llm_degraded(预算/降级)→ 停轮(剩余留 PENDING 下轮续·非记录级失败)。"""


def _qa_min_interval() -> float:
    # ST-5 settings 收口:经 runtime_env 统一读点(调用时读·语义保真)
    return env_interval_seconds("INVESTOR_QA_MIN_INTERVAL_SECONDS", 1.0)


# cninfo irm 域串行节流(≥1s·独立于东财 Part B 锁·锁持有期 sleep 天然串行)
QA_MIN_INTERVAL = _qa_min_interval()
_qa_lock = threading.Lock()
_qa_last_call = [0.0]


def _irm_throttle() -> None:
    with _qa_lock:
        wait = QA_MIN_INTERVAL - (time.time() - _qa_last_call[0])
        if wait > 0:
            time.sleep(wait + random.uniform(0.05, 0.3))
        _qa_last_call[0] = time.time()


# ---------------------------------------------------------------------------
# 2-step fetcher(契约逐字)
# ---------------------------------------------------------------------------


def _resolve_org_id(short_code: str) -> str | None:
    """步1:queryKeyboardInfo form-urlencoded keyWord=6位码(非 JSON——JSON body 返 HTML·参考坑)。"""
    _irm_throttle()
    response = get_shared_http_client().request(
        "POST",
        IRM_KEYBOARD_URL,
        data=urlencode({"keyWord": short_code}).encode("utf-8"),
        headers={
            "User-Agent": UA,
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Accept": "application/json",
        },
        timeout=15,
    )
    payload = json.loads(response.content.decode("utf-8", errors="replace"))
    rows = payload.get("data") or []
    if rows and isinstance(rows[0], dict) and rows[0].get("secid"):
        return str(rows[0]["secid"])
    return None


def _fetch_question_page(short_code: str, org_id: str, *, page: int, start_day: str, end_day: str) -> dict[str, Any]:
    """步2:company/question 参数全 query string·body 留空(否则 400·契约钉死)。"""
    _irm_throttle()
    params = {
        "stockcode": short_code,
        "orgId": org_id,
        "pageSize": str(QA_PAGE_SIZE),
        "pageNum": str(page),
        "keyWord": "",
        "startDay": start_day,
        "endDay": end_day,
    }
    response = get_shared_http_client().request(
        "POST",
        f"{IRM_QUESTION_URL}?{urlencode(params)}",
        data=b"",  # body 空(契约)
        headers={"User-Agent": UA, "Accept": "application/json"},
        timeout=15,
    )
    return json.loads(response.content.decode("utf-8", errors="replace"))


def _sz_universe() -> list[str]:
    rows = fetch_all(
        # tenant-ok: 全局图谱(拉取范围=映射在册成员票·.SZ gate 探针证伪沪市覆盖)。
        """
        SELECT DISTINCT ts_code
        FROM a_share_mappings
        WHERE status IN ('ACTIVE', 'PROPOSED') AND ts_code LIKE '%.SZ'
        ORDER BY ts_code
        """,
        {},
    )
    return [str(r["ts_code"]).upper() for r in rows if r.get("ts_code")]


def _cached_org_id(ts_code: str) -> str | None:
    rows = fetch_all(
        # tenant-ok: 全局证据源表(orgId 每票解析一次·缓存复用)。
        "SELECT org_id FROM investor_qa WHERE ts_code = :ts_code AND org_id IS NOT NULL LIMIT 1",
        {"ts_code": ts_code},
    )
    return str(rows[0]["org_id"]) if rows and rows[0].get("org_id") else None


def _start_day(ts_code: str) -> str:
    rows = fetch_all(
        # tenant-ok: 全局证据源表(增量锚 per-ts max(pub_date))。
        "SELECT MAX(pub_date) AS latest FROM investor_qa WHERE ts_code = :ts_code",
        {"ts_code": ts_code},
    )
    latest = rows[0].get("latest") if rows else None
    if latest:
        return str(latest)[:10]
    return (date.today() - timedelta(days=_FIRST_PULL_DAYS)).isoformat()


def _ingest_qa_row(ts_code: str, org_id: str, row: dict[str, Any]) -> str:
    main = str(row.get("mainContent") or "").strip()
    if not main:
        return "empty"
    pub = _parse_date(row.get("pubDate"))  # 毫秒兼容(复用 cninfo_client)
    if pub is None:
        return "no_date"
    attached = str(row.get("attachedContent") or "").strip() or None
    # 幂等 B 案:hash 只算 mainContent——答复到达 hash 不变 → DO UPDATE 更新原行(一问一行)
    content_hash = hashlib.sha256(main.encode("utf-8")).hexdigest()
    rows = fetch_all(
        # tenant-ok: 全局证据源表;B 案:答复到达更新原行+重置 PENDING 重新确认(仅旧答复为空时);
        # RETURNING (xmax=0) 拆 真新增/答复更新;无返回行=幂等命中且无需更新(duplicate)。
        """
        INSERT INTO investor_qa (
            ts_code, org_id, pub_date, main_content, attached_content,
            attached_author, content_hash, raw
        )
        VALUES (
            :ts_code, :org_id, CAST(:pub_date AS timestamptz), :main_content, :attached_content,
            :attached_author, :content_hash, CAST(:raw AS jsonb)
        )
        ON CONFLICT (ts_code, pub_date, content_hash) DO UPDATE SET
            attached_content = EXCLUDED.attached_content,
            attached_author = EXCLUDED.attached_author,
            confirm_status = 'PENDING',
            updated_at = now()
        WHERE (investor_qa.attached_content IS NULL OR investor_qa.attached_content = '')
          AND EXCLUDED.attached_content IS NOT NULL
        RETURNING (xmax = 0) AS inserted
        """,
        {
            "ts_code": ts_code,
            "org_id": org_id,
            "pub_date": pub.isoformat(),
            "main_content": main,
            "attached_content": attached,
            "attached_author": row.get("attachedAuthor"),
            "content_hash": content_hash,
            "raw": json.dumps(row, ensure_ascii=False, default=str),
        },
    )
    if not rows:
        return "duplicate"
    return "inserted" if rows[0].get("inserted") else "answer_updated"


def sync_investor_qa(
    ts_codes: list[str] | None = None,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """拉取(task queue 调):映射在册 .SZ 成员票·2-step·增量 startDay·失败隔离。"""
    if ts_codes:
        codes = [str(c).upper() for c in ts_codes if str(c).strip()]
        codes = [c for c in codes if c.endswith(".SZ")]  # .SZ gate(显式传参同过滤·沪市不白打)
    else:
        codes = _sz_universe()
    stats = {
        "codes": len(codes), "fetched_rows": 0, "inserted": 0, "answer_updated": 0,
        "duplicate": 0, "skipped_no_org": 0, "failed": 0, "cancelled": False,
    }
    for idx, code in enumerate(codes):
        if cancel_check is not None and cancel_check():
            stats["cancelled"] = True
            break
        short_code = code.split(".")[0]
        try:
            org_id = _cached_org_id(code) or _resolve_org_id(short_code)
            if not org_id:
                stats["skipped_no_org"] += 1  # DE-FAB:解析不到 orgId 诚实跳过
                continue
            start_day = _start_day(code)
            end_day = date.today().isoformat()
            for page in range(1, _MAX_PAGES + 1):
                data = _fetch_question_page(short_code, org_id, page=page, start_day=start_day, end_day=end_day)
                rows = data.get("rows") or []
                stats["fetched_rows"] += len(rows)
                for row in rows:
                    outcome = _ingest_qa_row(code, org_id, row)
                    if outcome in ("inserted", "answer_updated", "duplicate"):
                        stats[outcome] += 1
                # 停止=本页 <pageSize(+_MAX_PAGES 兜底);响应 total 仅记录·不作循环边界
                if len(rows) < QA_PAGE_SIZE:
                    break
        except Exception as exc:  # noqa: BLE001 - 票级失败隔离(不断轮)
            stats["failed"] += 1
            logger.warning("investor_qa sync failed ts_code=%s: %s", code, exc)
        if (idx + 1) % 50 == 0:
            logger.info("investor_qa sync progress %s/%s", idx + 1, len(codes))
    stats["degraded"] = stats["failed"] > 0
    _report_health(stats)
    return stats


def _report_health(stats: dict[str, Any]) -> None:
    try:
        from src.services.data_sync.data_source_health_service import record_source_health

        status = "OK" if not stats.get("failed") else ("DEGRADED" if stats.get("inserted") or stats.get("duplicate") else "FAIL")
        record_source_health(
            source_key="irm_qa:cninfo",
            label="互动易问答·巨潮 irm(覆盖 SZSE·沪市 v1 空缺[e互动 backlog]·BJ 待探针)",
            category="evidence_source",
            status=status,
            sample_size=int(stats.get("inserted") or 0),
            error_message=(f"failed={stats.get('failed')}" if stats.get("failed") else None),
        )
    except Exception:  # noqa: BLE001
        logger.debug("investor_qa health report failed", exc_info=True)


# ---------------------------------------------------------------------------
# confirm + attach(仿 C-1c-ii·无 PDF·确认文本=attached_content)
# ---------------------------------------------------------------------------


def _candidate_mappings(ts_code: str) -> list[dict[str, Any]]:
    return fetch_all(
        # tenant-ok: 全局图谱(候选=该票 ACTIVE+PROPOSED·bound LLM 输入;DEMOTED 不进候选不烧预算)。
        """
        SELECT id, topic, industry_chain_node
        FROM a_share_mappings
        WHERE ts_code = :ts_code AND status IN ('ACTIVE', 'PROPOSED')
        ORDER BY id
        """,
        {"ts_code": str(ts_code).upper()},
    )


def _default_llm_call() -> Callable[[str], str] | None:
    """走 llm_service.chat(task_type=investor_qa_confirm·DeepSeek 专线经 TASK_PROVIDER_OVERRIDE·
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


def _confirm_prompt(question: str, answer: str, ts_code: str, candidates: list[dict[str, Any]]) -> str:
    payload = [
        {"mapping_id": str(c["id"]), "topic": c.get("topic"), "node": c.get("industry_chain_node")}
        for c in candidates
    ]
    return (
        f"互动易问答(上市公司 {ts_code})。判断**公司回复**是否确认该公司与下列候选产业链主题/节点的"
        "关系:只有回复明确、可逐字引用地确认(产品/客户/产能/订单涉及该节点)才算 confirmed;"
        "投资者提问本身零效力(仅作上下文)·推测/含糊/否认不算。snippet 必须是**公司回复**的逐字片段。\n\n"
        f"候选(JSON):{json.dumps(payload, ensure_ascii=False)}\n\n"
        f"投资者提问(仅上下文):{question[:1000]}\n\n公司回复(判定依据):{answer[:4000]}\n\n"
        '只返回合法 JSON:{"verdicts":[{"mapping_id":"...","confirmed":false,"snippet":null}]}'
    )


def _update_record(record_id: Any, status: str, verdicts: dict[str, Any]) -> None:
    execute(
        # tenant-ok: 全局证据源表(判定缓存回写·防重复 LLM 花费)。
        """
        UPDATE investor_qa
        SET confirm_status = :status, llm_verdicts = CAST(:verdicts AS jsonb), updated_at = now()
        WHERE id = :id
        """,
        {"status": status, "verdicts": json.dumps(verdicts, ensure_ascii=False), "id": record_id},
    )


def confirm_pending_investor_qa(
    llm_call: Callable[[str], str] | None = None,
    *,
    limit: int = _CONFIRM_BATCH_LIMIT,
) -> dict[str, Any]:
    if llm_call is None:
        llm_call = _default_llm_call()
        if llm_call is None:
            return {"skipped": True, "reason": "no llm profile", "confirmed_records": 0}  # 诚实 skip
    records = fetch_all(
        # tenant-ok: 全局证据源表(PENDING 批·bound 花费·budget 停轮剩余下轮续)。
        """
        SELECT id, ts_code, main_content, attached_content, llm_verdicts
        FROM investor_qa
        WHERE confirm_status = 'PENDING'
        ORDER BY pub_date DESC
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
            degrade_reasons.append({"stage": f"qa:{record.get('id')}", "reason": str(reason or "budget exceeded")})
            break  # 剩余留 PENDING·下轮续
        processed += 1
        verdicts_raw = record.get("llm_verdicts")
        if isinstance(verdicts_raw, str):
            try:
                verdicts_raw = json.loads(verdicts_raw)
            except (TypeError, ValueError):
                verdicts_raw = {}
        verdicts: dict[str, Any] = dict(verdicts_raw) if isinstance(verdicts_raw, dict) else {}
        answer = str(record.get("attached_content") or "").strip()
        if not answer:
            verdicts["_reason"] = "no_answer"  # 未答复零效力;B 案答复到达 fetch 侧重置 PENDING 再来
            _update_record(record["id"], "SKIPPED", verdicts)
            skipped_records += 1
            continue
        ts_code = str(record.get("ts_code") or "").upper()
        candidates = _candidate_mappings(ts_code)
        if not candidates:
            verdicts["_reason"] = "no candidate mappings"
            _update_record(record["id"], "SKIPPED", verdicts)
            skipped_records += 1
            continue
        pending_candidates = [c for c in candidates if str(c["id"]) not in verdicts]  # 缓存防重复 LLM
        if pending_candidates:
            try:
                content = llm_call(_confirm_prompt(str(record.get("main_content") or ""), answer, ts_code, pending_candidates))
            except ConfirmBudgetStop as exc:
                degrade_reasons.append({"stage": f"qa:{record.get('id')}", "reason": str(exc)[:200]})
                break  # 预算/降级停轮(剩余留 PENDING 下轮续)
            except Exception as exc:  # noqa: BLE001 - 记录级失败隔离·留 PENDING 下轮续
                degrade_reasons.append({"stage": f"qa:{record.get('id')}", "reason": f"llm error: {str(exc)[:200]}"})
                continue
            parsed = _parse_verdicts(content)
            if parsed is None:
                degrade_reasons.append({"stage": f"qa:{record.get('id')}", "reason": "llm 输出不可解析(留 PENDING)"})
                continue
            verdicts.update(parsed)
        record_confirmed = False
        normalized_answer = _norm(answer)
        for candidate in candidates:
            verdict = verdicts.get(str(candidate["id"])) or {}
            snippet = verdict.get("snippet")
            if not verdict.get("confirmed"):
                continue
            if not snippet or _norm(snippet) not in normalized_answer:
                snippet_mismatch += 1  # 强制引用硬门:snippet 须逐字在公司回复内(防幻觉·无据不入)
                verdicts[str(candidate["id"])] = {"confirmed": False, "snippet": snippet, "_reason": "snippet_not_in_answer"}
                continue
            ref = {
                "kind": QA_KIND,
                "ref_id": f"qa:{record.get('id')}",  # 表自增 id 稳定(裁定③)
                "url": None,  # 互动易无稳定详情页 URL·以 snippet 为准(裁定)
                "snippet": str(snippet)[:500],
                "confidence_tier": TIER_INVESTOR_QA,
                "observed_at": datetime.now().isoformat(timespec="seconds"),
            }
            out = upgrade_relation_strength(str(candidate["id"]), ref, TIER_INVESTOR_QA)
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


def run_investor_qa_scan(
    llm_call: Callable[[str], str] | None = None,
    *,
    ts_codes: list[str] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """task 入口:fetch(.SZ 增量) + confirm/attach(LLM 确认 → 0.8)。"""
    fetch_stats = sync_investor_qa(ts_codes, cancel_check=cancel_check)
    confirm_stats = confirm_pending_investor_qa(llm_call)
    return {"fetch": fetch_stats, "confirm": confirm_stats}
