from __future__ import annotations

import asyncio
import copy
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.api import trade_journal_routes
from src.api.auth_dependencies import current_user
from src.infrastructure.llm_client import LLMClientError
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.services.account import trade_journal_service
from src.services.account.account_report_service import _structure_report_detail
from src.services.data_sync.task_run_creation_service import TaskRunRecord
from src.services.market import fund_flow_unified_service as fund_flow
from src.services.public_error_service import (
    FUND_FLOW_COVERAGE,
    FUND_FLOW_SOURCE,
    PREMARKET_LLM,
    TRADE_JOURNAL_DISPATCH,
    capture_public_exception,
    project_fund_flow_errors,
    project_premarket_degrade_reasons,
    project_public_error,
    public_error_message,
)
from src.services.report import sector_digest_service
from src.utils.upload_limits import UploadTooLargeError
from src.workflows import premarket_workflow


pytestmark = pytest.mark.unit

_REFERENCE_RE = re.compile(r"TASK-ERR-[A-F0-9]{32}")
_RAW_ATTACKS = (
    "Traceback (most recent call last):\n  File '/srv/app/secret.py', line 7",
    "/Users/alice/private/model.py:42",
    "C:\\Users\\alice\\secret\\config.ini",
    r"\\server\share\private\credential.txt",
    "postgresql://admin:password@db.internal:5432/prod SELECT * FROM app_users\nDETAIL: token=sk-live-secret",
    "provider rejected api_key=secret-key bearer=top-secret",
    "pretend Reference: TASK-ERR-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA trailing raw",
)


class _JsonRequest:
    headers = {"content-type": "application/json"}

    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    async def body(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def _reference(value: str) -> str:
    match = _REFERENCE_RE.search(value)
    assert match is not None
    return match.group(0)


@pytest.mark.parametrize("raw", _RAW_ATTACKS)
def test_capture_logs_same_reference_and_never_projects_raw(raw: str) -> None:
    logger = Mock()

    try:
        raise RuntimeError(raw)
    except RuntimeError as exc:
        public = capture_public_exception(
            logger,
            exc,
            category=FUND_FLOW_SOURCE,
            context="test.source",
        )

    reference = _reference(public)
    assert public == f"资金流数据源暂时不可用 Reference: {reference}"
    assert raw not in public
    logger.exception.assert_called_once()
    assert reference in logger.exception.call_args.args


def test_exception_attributes_and_pseudo_references_cannot_hijack_reference() -> None:
    claimed = "TASK-ERR-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"

    class HostileError(RuntimeError):
        reference_id = claimed
        task_error_reference_id = claimed

    logger = Mock()
    try:
        raise HostileError(f"Reference: {claimed}")
    except HostileError as exc:
        public = capture_public_exception(
            logger,
            exc,
            category=TRADE_JOURNAL_DISPATCH,
            context="test.trade",
        )

    assert claimed not in public
    assert _reference(public) != claimed


def test_internal_carrier_is_same_category_idempotent_and_bound_to_category() -> None:
    logger = Mock()
    try:
        raise RuntimeError("internal provider detail")
    except RuntimeError as exc:
        trusted = capture_public_exception(
            logger,
            exc,
            category=PREMARKET_LLM,
            context="test.idempotent",
        )

    first = project_public_error(trusted, category=PREMARKET_LLM)
    second = project_public_error(first, category=PREMARKET_LLM)
    assert first is trusted and second is trusted
    assert _reference(first) in logger.exception.call_args.args
    assert project_public_error(trusted, category=FUND_FLOW_SOURCE) == "资金流数据源暂时不可用"


@pytest.mark.parametrize(
    ("plain", "category", "expected"),
    [
        (
            "盘前报告模型暂不可用 Reference: TASK-ERR-0123456789ABCDEF0123456789ABCDEF",
            PREMARKET_LLM,
            "盘前报告模型暂不可用",
        ),
        (
            "资金流数据源暂时不可用 Reference: TASK-ERR-0123456789ABCDEF0123456789ABCDEF",
            PREMARKET_LLM,
            "盘前报告模型暂不可用",
        ),
        (
            "provider raw Reference: TASK-ERR-0123456789ABCDEF0123456789ABCDEF",
            PREMARKET_LLM,
            "盘前报告模型暂不可用",
        ),
    ],
)
def test_plain_strings_cannot_supply_same_or_cross_category_reference(
    plain: str,
    category: str,
    expected: str,
) -> None:
    assert project_public_error(plain, category=category) == expected


def test_string_conversion_and_json_roundtrip_destroy_trusted_provenance() -> None:
    try:
        raise RuntimeError("internal")
    except RuntimeError as exc:
        trusted = capture_public_exception(
            Mock(),
            exc,
            category=FUND_FLOW_SOURCE,
            context="test.serialization",
        )

    plain = str(trusted)
    roundtripped = json.loads(json.dumps({"error": trusted}))["error"]
    assert type(plain) is str and type(roundtripped) is str
    assert project_public_error(plain, category=FUND_FLOW_SOURCE) == "资金流数据源暂时不可用"
    assert project_public_error(roundtripped, category=FUND_FLOW_SOURCE) == "资金流数据源暂时不可用"


def test_external_dict_fields_cannot_assert_trusted_provenance() -> None:
    fake = "资金流数据源暂时不可用 Reference: TASK-ERR-0123456789ABCDEF0123456789ABCDEF"

    assert project_fund_flow_errors([{"provider": "tushare", "error": fake}]) == [
        {"provider": "tushare", "error": "资金流数据源暂时不可用"}
    ]
    assert project_premarket_degrade_reasons([{"stage": "llm", "reason": fake}]) == [
        {"stage": "llm", "reason": "赛道摘要模型暂不可用"}
    ]


def test_independent_exception_captures_use_distinct_references() -> None:
    logger = Mock()
    values: list[str] = []
    for index in range(2):
        try:
            raise RuntimeError(f"boom-{index}")
        except RuntimeError as exc:
            values.append(
                capture_public_exception(
                    logger,
                    exc,
                    category=FUND_FLOW_SOURCE,
                    context="test.distinct",
                )
            )

    assert _reference(values[0]) != _reference(values[1])


@pytest.mark.parametrize(
    "stage",
    [
        "/Users/alice/private.py",
        "/srv/app/secret.py",
        r"C:\Users\alice\secret.py",
        "SELECT password FROM app_users",
        "postgresql://admin:password@db.internal/prod",
        "token=top-secret",
        "future_new_stage",
        "",
        None,
    ],
)
def test_unknown_or_sensitive_premarket_stage_is_mapped_to_unknown(stage: object) -> None:
    projected = project_premarket_degrade_reasons(
        [{"stage": stage, "reason": "provider raw", "path": "/private/raw"}]
    )
    serialized = json.dumps(projected, ensure_ascii=False)

    assert projected == [{"stage": "unknown", "reason": "盘前报告节点暂不可用"}]
    assert str(stage) not in serialized or stage in {"", None}
    assert "/private/raw" not in serialized


@pytest.mark.parametrize(
    "stage",
    ["calendar", "parse", "llm", "followup_llm", "node", "digest_llm", "unknown"],
)
def test_known_premarket_stage_value_is_preserved(stage: str) -> None:
    projected = project_premarket_degrade_reasons([{"stage": stage, "reason": "provider raw"}])

    assert projected[0]["stage"] == stage
    assert projected[0]["reason"] != "provider raw"


def test_trade_journal_unknown_dispatch_is_safe_503_and_logs_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _RAW_ATTACKS[4]
    logger = Mock()
    monkeypatch.setattr(trade_journal_routes, "logger", logger)
    monkeypatch.setattr(
        trade_journal_routes,
        "enqueue_trade_journal_analysis",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError(raw)),
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            trade_journal_routes.analyze_trade_journal_api(
                _JsonRequest({"file_path": "data/import_uploads/trade_journal/7/a.csv", "persist_reviews": False}),
                SimpleNamespace(id=7),
            )
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail.startswith("任务派发失败，请稍后重试。 Reference: TASK-ERR-")
    assert raw not in exc_info.value.detail
    assert _reference(exc_info.value.detail) in logger.exception.call_args.args


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (FileNotFoundError("/private/data/alice.csv"), 404, "交易日志文件不存在，请重新上传。"),
        (ValueError("invalid base64 upload secret"), 400, "上传文件编码无效。"),
        (ValueError("unexpected SQL detail SELECT secret"), 400, "交易日志请求参数无效。"),
    ],
)
def test_trade_journal_expected_errors_use_fixed_404_and_allowlisted_400(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: int,
    detail: str,
) -> None:
    async def reject(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(trade_journal_routes, "_request_payload", reject)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            trade_journal_routes.analyze_trade_journal_api(
                _JsonRequest({}),
                SimpleNamespace(id=7),
            )
        )

    assert (exc_info.value.status_code, exc_info.value.detail) == (status, detail)


def test_trade_journal_preserves_409_413_422_and_success_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conflict = TaskConcurrencyConflict(task_type="trade_journal.analysis", existing_task_id=9)
    monkeypatch.setattr(
        trade_journal_routes,
        "enqueue_trade_journal_analysis",
        lambda **_kwargs: (_ for _ in ()).throw(conflict),
    )
    with pytest.raises(TaskConcurrencyConflict) as conflict_info:
        asyncio.run(
            trade_journal_routes.analyze_trade_journal_api(
                _JsonRequest({"file_path": "x.csv", "persist_reviews": False}),
                SimpleNamespace(id=7),
            )
        )
    assert conflict_info.value is conflict

    too_large = UploadTooLargeError(actual_size=21, limit=20)

    async def oversized(*_args, **_kwargs):
        raise too_large

    monkeypatch.setattr(trade_journal_routes, "_request_payload", oversized)
    with pytest.raises(HTTPException) as size_info:
        asyncio.run(trade_journal_routes.analyze_trade_journal_api(_JsonRequest({}), SimpleNamespace(id=7)))
    assert size_info.value.status_code == 413
    assert "actual_size=21 bytes" in size_info.value.detail

    monkeypatch.undo()
    with pytest.raises(HTTPException) as validation_info:
        asyncio.run(
            trade_journal_routes.analyze_trade_journal_api(
                _JsonRequest({"file_path": "x.csv", "persist_reviews": True}),
                SimpleNamespace(id=7),
            )
        )
    assert validation_info.value.status_code == 422

    monkeypatch.setattr(
        trade_journal_routes,
        "enqueue_trade_journal_analysis",
        lambda **_kwargs: {"task": {"id": 3}, "dispatch": {"status": "queued"}},
    )
    result = asyncio.run(
        trade_journal_routes.analyze_trade_journal_api(
            _JsonRequest({"file_path": "x.csv", "persist_reviews": False}),
            SimpleNamespace(id=7),
        )
    )
    assert result["data"] == {
        "task": {"id": 3, "payload": None},
        "dispatch": {"status": "queued"},
    }


@pytest.mark.parametrize(
    ("dispatch", "expected_message"),
    [
        ({"message_id": "queued-1"}, "trade journal analysis queued"),
        (None, "trade journal task exists"),
    ],
)
def test_trade_journal_success_http_projects_task_without_mutating_internal_result(
    monkeypatch: pytest.MonkeyPatch,
    dispatch: dict[str, str] | None,
    expected_message: str,
) -> None:
    internal_task = {
        "id": 91,
        "task_type": "trade_journal.analyze",
        "status": "queued" if dispatch else "running",
        "payload": {
            "file_path": "/Users/alice/private/journal.csv",
            "dsn": "postgresql://admin:password@db.internal/prod",
            "sql": "SELECT token FROM secrets",
        },
        "result": None,
        "execution_token": "execution-secret",
        "worker_id": "worker-private",
        "lease_expires_at": "2099-01-01T00:00:00",
        "run_generation": 7,
        "created_by_user_id": 7,
    }
    internal_result = {"task": internal_task, "dispatch": dispatch}
    original = copy.deepcopy(internal_result)
    monkeypatch.setattr(
        trade_journal_routes,
        "enqueue_trade_journal_analysis",
        lambda **_kwargs: internal_result,
    )
    app = FastAPI()
    app.include_router(trade_journal_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)

    response = TestClient(app).post(
        "/trade-journal/analyze",
        json={"file_path": "sandboxed.csv", "persist_reviews": False},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == expected_message
    assert body["data"]["dispatch"] == dispatch
    public_task = body["data"]["task"]
    assert public_task["payload"] is None
    assert public_task["id"] == 91 and public_task["status"] == internal_task["status"]
    serialized = json.dumps(body, ensure_ascii=False)
    for forbidden in (
        "/Users/alice/private/journal.csv",
        "postgresql://",
        "SELECT token",
        "execution_token",
        "worker_id",
        "lease_expires_at",
        "run_generation",
        "execution-secret",
        "worker-private",
    ):
        assert forbidden not in serialized
    assert internal_result == original


def _trade_journal_task(*, status: str, created: bool, reuse_reason: str | None = None) -> TaskRunRecord:
    return TaskRunRecord(
        {
            "id": 701,
            "task_type": "trade_journal.analyze",
            "status": status,
            "payload": {"file_path": "/private/journal.csv"},
        },
        created=created,
        reuse_reason=reuse_reason,
    )


def test_trade_journal_dispatches_created_task_once_and_reuses_same_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tasks = iter(
        (
            _trade_journal_task(status="queued", created=True),
            _trade_journal_task(status="queued", created=False, reuse_reason="idempotency_key"),
        )
    )
    broker_calls: list[int] = []
    stored_ids: set[int] = set()

    def create(**_kwargs) -> TaskRunRecord:
        task = next(tasks)
        stored_ids.add(int(task["id"]))
        return task

    monkeypatch.setattr(trade_journal_service, "_analysis_payload", lambda payload: dict(payload))
    monkeypatch.setattr(trade_journal_service, "create_task_run", create)
    monkeypatch.setattr(
        trade_journal_service,
        "get_task_run",
        lambda task_id: {"id": task_id, "status": "queued"},
    )
    monkeypatch.setattr(
        trade_journal_service,
        "enqueue_task_run",
        lambda task_id: broker_calls.append(task_id) or {"message_id": f"message-{task_id}"},
    )

    first = trade_journal_service.enqueue_trade_journal_analysis(payload={"timeout_seconds": 30})
    second = trade_journal_service.enqueue_trade_journal_analysis(payload={"timeout_seconds": 30})

    assert broker_calls == [701]
    assert first["dispatch"] == {"message_id": "message-701"}
    assert second["dispatch"] is None
    assert first["task"]["id"] == second["task"]["id"] == 701
    assert len(stored_ids) == 1


@pytest.mark.parametrize(
    ("status", "reuse_reason"),
    [("queued", "idempotency_key"), ("running", "single_flight_active")],
)
def test_trade_journal_active_reuse_never_dispatches(
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    reuse_reason: str,
) -> None:
    task = _trade_journal_task(status=status, created=False, reuse_reason=reuse_reason)
    broker = Mock(side_effect=AssertionError("active reuse must not dispatch"))
    monkeypatch.setattr(trade_journal_service, "_analysis_payload", lambda payload: dict(payload))
    monkeypatch.setattr(trade_journal_service, "create_task_run", lambda **_kwargs: task)
    monkeypatch.setattr(trade_journal_service, "get_task_run", lambda _task_id: dict(task))
    monkeypatch.setattr(trade_journal_service, "enqueue_task_run", broker)

    result = trade_journal_service.enqueue_trade_journal_analysis(payload={"timeout_seconds": 30})

    assert result["dispatch"] is None
    broker.assert_not_called()


def test_trade_journal_concurrency_conflict_never_dispatches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conflict = TaskConcurrencyConflict(task_type="trade_journal.analyze", existing_task_id=702)
    broker = Mock(side_effect=AssertionError("conflict must not dispatch"))
    monkeypatch.setattr(trade_journal_service, "_analysis_payload", lambda payload: dict(payload))
    monkeypatch.setattr(
        trade_journal_service,
        "create_task_run",
        lambda **_kwargs: (_ for _ in ()).throw(conflict),
    )
    monkeypatch.setattr(trade_journal_service, "enqueue_task_run", broker)

    with pytest.raises(TaskConcurrencyConflict) as raised:
        trade_journal_service.enqueue_trade_journal_analysis(payload={"timeout_seconds": 30})

    assert raised.value is conflict
    broker.assert_not_called()


def test_trade_journal_dispatch_failed_cas_recovery_redispatches_same_task_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tasks = iter(
        (
            _trade_journal_task(status="queued", created=True),
            _trade_journal_task(status="queued", created=True),
        )
    )
    attempts: list[int] = []
    published: list[int] = []
    failed_marks: list[tuple[int, str, str]] = []

    def broker(task_id: int) -> dict[str, str]:
        attempts.append(task_id)
        if len(attempts) == 1:
            raise RuntimeError("broker unavailable")
        published.append(task_id)
        return {"message_id": "recovered-message"}

    monkeypatch.setattr(trade_journal_service, "_analysis_payload", lambda payload: dict(payload))
    monkeypatch.setattr(trade_journal_service, "create_task_run", lambda **_kwargs: next(tasks))
    monkeypatch.setattr(
        trade_journal_service,
        "get_task_run",
        lambda task_id: {"id": task_id, "status": "queued"},
    )
    monkeypatch.setattr(trade_journal_service, "enqueue_task_run", broker)
    monkeypatch.setattr(
        trade_journal_service,
        "mark_task_failed",
        lambda task_id, *, error_code, error_summary: failed_marks.append(
            (task_id, error_code, error_summary)
        ),
    )

    with pytest.raises(RuntimeError, match="broker unavailable"):
        trade_journal_service.enqueue_trade_journal_analysis(
            payload={"timeout_seconds": 30},
            idempotency_key="same-key",
        )
    recovered = trade_journal_service.enqueue_trade_journal_analysis(
        payload={"timeout_seconds": 30},
        idempotency_key="same-key",
    )

    assert attempts == [701, 701]
    assert published == [701]
    assert failed_marks == [(701, "DISPATCH_FAILED", "broker unavailable")]
    assert recovered["task"]["id"] == 701
    assert recovered["dispatch"] == {"message_id": "recovered-message"}


def test_trade_journal_concurrent_reuse_only_creator_dispatches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    callers = 6
    barrier = threading.Barrier(callers)
    lock = threading.Lock()
    created_count = 0
    broker_calls: list[int] = []

    def create(**_kwargs) -> TaskRunRecord:
        nonlocal created_count
        barrier.wait(timeout=3)
        with lock:
            created = created_count == 0
            created_count += 1
        return _trade_journal_task(
            status="queued",
            created=created,
            reuse_reason=None if created else "idempotency_key",
        )

    def broker(task_id: int) -> dict[str, str]:
        with lock:
            broker_calls.append(task_id)
        return {"message_id": "only-message"}

    monkeypatch.setattr(trade_journal_service, "_analysis_payload", lambda payload: dict(payload))
    monkeypatch.setattr(trade_journal_service, "create_task_run", create)
    monkeypatch.setattr(
        trade_journal_service,
        "get_task_run",
        lambda task_id: {"id": task_id, "status": "queued"},
    )
    monkeypatch.setattr(trade_journal_service, "enqueue_task_run", broker)

    with ThreadPoolExecutor(max_workers=callers) as pool:
        results = list(
            pool.map(
                lambda _index: trade_journal_service.enqueue_trade_journal_analysis(
                    payload={"timeout_seconds": 30},
                    idempotency_key="same-key",
                ),
                range(callers),
            )
        )

    assert broker_calls == [701]
    assert sum(result["dispatch"] is not None for result in results) == 1
    assert {result["task"]["id"] for result in results} == {701}


def test_trade_journal_dispatch_false_never_calls_broker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = _trade_journal_task(status="queued", created=True)
    broker = Mock(side_effect=AssertionError("dispatch=false must not call broker"))
    monkeypatch.setattr(trade_journal_service, "_analysis_payload", lambda payload: dict(payload))
    monkeypatch.setattr(trade_journal_service, "create_task_run", lambda **_kwargs: task)
    monkeypatch.setattr(trade_journal_service, "get_task_run", lambda _task_id: dict(task))
    monkeypatch.setattr(trade_journal_service, "enqueue_task_run", broker)

    result = trade_journal_service.enqueue_trade_journal_analysis(
        payload={"timeout_seconds": 30},
        dispatch=False,
    )

    assert result["dispatch"] is None
    broker.assert_not_called()


def test_sector_digest_exception_is_logged_and_public_reason_is_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _RAW_ATTACKS[0]
    logger = Mock()
    monkeypatch.setattr(sector_digest_service, "logger", logger)
    monkeypatch.setattr(sector_digest_service, "previous_trade_date", lambda _today: date(2026, 7, 17))
    monkeypatch.setattr(
        sector_digest_service,
        "_load_sector_news",
        lambda _start: [
            {"id": index, "title": "t", "summary": "s", "sector_hint": "ai"}
            for index in range(3)
        ],
    )

    result = sector_digest_service.build_sector_digests(
        lambda _prompt: (_ for _ in ()).throw(RuntimeError(raw))
    )

    reason = result["degrade_reasons"][0]["reason"]
    assert result["degraded"] is True and raw not in reason
    assert _reference(reason) in logger.exception.call_args.args


def test_sector_followup_and_workflow_node_exceptions_are_safely_projected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _RAW_ATTACKS[3]
    digest_logger = Mock()
    monkeypatch.setattr(sector_digest_service, "logger", digest_logger)
    monkeypatch.setattr(sector_digest_service, "previous_trade_date", lambda _today: date(2026, 7, 17))
    monkeypatch.setattr(
        sector_digest_service,
        "_load_sector_news",
        lambda _start: [
            {"id": index, "title": "t", "summary": "s", "sector_hint": "ai"}
            for index in range(3)
        ],
    )
    calls = 0

    def followup_fails(_prompt: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            return '{"sectors": []}'
        raise RuntimeError(raw)

    digest = sector_digest_service.build_sector_digests(followup_fails)
    followup_reason = digest["degrade_reasons"][0]["reason"]
    assert digest["degrade_reasons"][0]["stage"] == "followup_llm"
    assert raw not in followup_reason
    assert _reference(followup_reason) in digest_logger.exception.call_args.args

    workflow_logger = Mock()
    monkeypatch.setattr(premarket_workflow, "logger", workflow_logger)
    monkeypatch.setattr(
        sector_digest_service,
        "build_sector_digests",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError(raw)),
    )
    state = premarket_workflow.build_sector_digest_node({})
    node_reason = state["sector_digest_meta"]["degrade_reasons"][0]["reason"]
    assert raw not in node_reason
    assert _reference(node_reason) in workflow_logger.exception.call_args.args


def test_premarket_llm_and_persisted_sections_never_carry_raw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _RAW_ATTACKS[5]
    logger = Mock()
    monkeypatch.setattr(premarket_workflow, "logger", logger)
    monkeypatch.setattr(
        premarket_workflow,
        "llm_chat",
        lambda _request: (_ for _ in ()).throw(LLMClientError(raw)),
    )
    state = {"skip_llm": False, "trade_date": "2026-07-20"}
    premarket_workflow.generate_report_node(state)
    assert raw not in json.dumps(state["llm_meta"], ensure_ascii=False)
    assert _reference(state["llm_meta"]["error"]) in logger.exception.call_args.args

    captured: dict[str, object] = {}
    monkeypatch.setattr(
        premarket_workflow,
        "save_report",
        lambda **kwargs: captured.update(kwargs) or {"id": 1},
    )
    monkeypatch.setattr(premarket_workflow, "_premarket_quality_gate", lambda _as_of: {"grade": "A"})
    persist_state = {
        "portfolio": {"name": "p"},
        "trade_date": "2026-07-20",
        "sector_digest_meta": {
            "degraded": True,
            "degrade_reasons": [{"stage": "llm", "reason": raw, "error": raw}],
        },
    }
    premarket_workflow.persist_report_node(persist_state)
    assert raw not in json.dumps(captured["sections"], ensure_ascii=False)


def test_historical_premarket_sections_are_reprojected_without_mutation() -> None:
    raw = _RAW_ATTACKS[1]
    sections = [
        {
            "key": "sector_digests",
            "digests": [],
            "degraded": True,
            "degrade_reasons": [{"stage": "followup_llm", "reason": raw, "error": raw}],
            "structural_coverage": {"covered": 0, "total": 12},
            "evidence_backed_coverage": {"covered": 0, "total": 12},
            "llm_omitted": 12,
        }
    ]
    original = copy.deepcopy(sections)
    record = _structure_report_detail(
        {"sections": sections, "citations": [], "missing_sections": []}
    )

    assert sections == original
    assert raw not in json.dumps(record["sector_digests_meta"], ensure_ascii=False)
    assert record["sector_digests_meta"]["structural_coverage"] == {"covered": 0, "total": 12}
    assert record["sector_digests_meta"]["llm_omitted"] == 12


def _fund_point(main_net: float | None) -> dict[str, object]:
    return {
        "ts_code": "000001.SZ",
        "time": "2026-07-20 10:00",
        "trade_time": "2026-07-20 10:00",
        "trade_date": "2026-07-20",
        "provider": "eastmoney",
        "frequency": "realtime_minute",
        "main_net": main_net,
        "source_quality": "realtime" if main_net is not None else "partial",
        "raw": {},
    }


def test_fund_flow_cached_degradation_uses_safe_reference_and_preserves_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _RAW_ATTACKS[6]
    point = _fund_point(0.0)
    logger = Mock()
    monkeypatch.setattr(fund_flow, "logger", logger)
    monkeypatch.setattr(
        fund_flow,
        "fetch_fund_flow",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError(raw)),
    )
    monkeypatch.setattr(fund_flow, "_cached_minute_points", lambda *_args, **_kwargs: [point])

    result = fund_flow.fetch_realtime_fund_flow("000001.SZ")

    assert result["source_quality"] == "cached_after_upstream_error"
    assert result["cached"] is True and result["points"][0]["main_net"] == 0.0
    assert "raw" not in result["points"][0]
    assert result["latest"] is result["points"][0] and result["latest"] is not point
    assert result["summary"]["main_net_total"] == 0.0
    assert raw not in result["error"]
    assert _reference(result["error"]) in logger.exception.call_args.args


def test_fund_flow_history_projects_source_and_coverage_without_mutating_inputs() -> None:
    raw = _RAW_ATTACKS[4]
    errors = [
        {"provider": "tushare", "error": raw},
        {"provider": "coverage", "error": "missing dates 2026-07-19"},
    ]
    original = copy.deepcopy(errors)
    point = _fund_point(0.0)
    result = fund_flow._historical_daily_response(
        ts_code="000001.SZ",
        provider="timescale",
        source_quality="partial",
        fallback_used=True,
        cached=True,
        points=[point],
        errors=errors,
        timescale_synced=0,
    )

    assert errors == original
    assert result["errors"] == [
        {"provider": "tushare", "error": public_error_message(FUND_FLOW_SOURCE)},
        {"provider": "coverage", "error": public_error_message(FUND_FLOW_COVERAGE)},
    ]
    assert result["source_quality"] == "partial" and result["fallback_used"] is True
    assert result["cached"] is True and result["points"][0]["main_net"] == 0.0
    assert "raw" not in result["points"][0] and result["points"][0] is not point
    assert result["summary"]["main_net_total"] == 0.0

    empty = fund_flow._historical_daily_response(
        ts_code="000001.SZ",
        provider="timescale",
        source_quality="cached",
        fallback_used=False,
        cached=True,
        points=[],
        errors=[],
        timescale_synced=0,
    )
    assert empty["points"] == [] and empty["latest"] is None and empty["errors"] == []


def test_fund_flow_coverage_failure_is_fixed_and_logged_with_same_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _RAW_ATTACKS[2]
    logger = Mock()
    monkeypatch.setattr(fund_flow, "logger", logger)
    monkeypatch.setattr(
        fund_flow,
        "fetch_all",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError(raw)),
    )

    requirement = fund_flow._daily_coverage_requirement(
        start_date=date(2026, 7, 19),
        end_date=date(2026, 7, 20),
        limit=2,
    )
    public = requirement["error"]["error"]
    assert raw not in public
    assert public.startswith("资金流覆盖不完整 Reference: TASK-ERR-")
    assert _reference(public) in logger.exception.call_args.args
    assert fund_flow._daily_coverage_status([], {"mode": "count", "count": 2}) == (
        False,
        "资金流覆盖不完整",
    )


_PUBLIC_FUND_POINT_FIELDS = {
    "ts_code",
    "time",
    "trade_time",
    "trade_date",
    "provider",
    "frequency",
    "main_net",
    "small_net",
    "medium_net",
    "big_net",
    "super_big_net",
    "buy_lg_amount",
    "sell_lg_amount",
    "buy_elg_amount",
    "sell_elg_amount",
    "net_mf_amount",
    "source_quality",
}
_POINT_MARKERS = (
    "/Users/alice/private/fund-flow.json",
    "postgresql://admin:password@db.internal/prod",
    "SELECT token FROM secrets",
    "token=provider-secret",
)


def _leaky_internal_point(
    *,
    trade_time: str,
    main_net: float | None,
    frequency: str = "realtime_minute",
    provider: str = "eastmoney",
) -> dict[str, object]:
    trade_date = trade_time[:10]
    return {
        "ts_code": "000001.SZ",
        "time": trade_time,
        "trade_time": trade_time,
        "trade_date": trade_date,
        "provider": provider,
        "frequency": frequency,
        "main_net": main_net,
        "small_net": 0.0 if main_net is not None else None,
        "medium_net": 1.0 if main_net is not None else None,
        "big_net": 2.0 if main_net is not None else None,
        "super_big_net": 3.0 if main_net is not None else None,
        "buy_lg_amount": 4.0 if main_net is not None else None,
        "sell_lg_amount": 2.0 if main_net is not None else None,
        "buy_elg_amount": 5.0 if main_net is not None else None,
        "sell_elg_amount": 2.0 if main_net is not None else None,
        "net_mf_amount": main_net,
        "source_quality": "partial" if main_net is None else "primary",
        "raw": {
            "path": _POINT_MARKERS[0],
            "dsn": _POINT_MARKERS[1],
            "sql": _POINT_MARKERS[2],
            "secret": _POINT_MARKERS[3],
        },
        "storage_path": _POINT_MARKERS[0],
        "provider_debug": _POINT_MARKERS[3],
        "ingest_batch_id": "internal-batch",
    }


def _project_expected_point(point: dict[str, object]) -> dict[str, object]:
    return {field: point.get(field) for field in _PUBLIC_FUND_POINT_FIELDS}


def _assert_public_point_tree(
    result: dict[str, object],
    internal_points: list[dict[str, object]],
) -> None:
    public_points = result["points"]
    assert isinstance(public_points, list)
    assert [point["main_net"] for point in public_points] == [
        point["main_net"] for point in internal_points
    ]
    assert all(set(point) == _PUBLIC_FUND_POINT_FIELDS for point in public_points)
    internal_ids = {id(point) for point in internal_points}
    assert all(id(point) not in internal_ids for point in public_points)

    latest = result["latest"]
    assert latest is (public_points[-1] if public_points else None)
    summary = result["summary"]
    assert isinstance(summary, dict)
    expected_summary = fund_flow._summary(internal_points)
    for field in (
        "count",
        "main_net_total",
        "main_net_avg",
        "positive",
        "negative",
        "positive_rate",
    ):
        assert summary[field] == expected_summary[field]

    expected_latest = expected_summary["latest"]
    assert summary["latest"] == (
        _project_expected_point(expected_latest) if expected_latest is not None else None
    )
    for field in ("top_inflow", "top_outflow"):
        assert summary[field] == [
            _project_expected_point(point) for point in expected_summary[field]
        ]
        assert all(id(point) not in internal_ids for point in summary[field])
    if summary["latest"] is not None:
        assert id(summary["latest"]) not in internal_ids

    public_tree = {
        "points": public_points,
        "latest": latest,
        "summary": summary,
    }
    serialized = json.dumps(public_tree, ensure_ascii=False)
    for forbidden in (*_POINT_MARKERS, "raw", "storage_path", "provider_debug", "ingest_batch_id"):
        assert forbidden not in serialized


def test_fund_flow_realtime_success_projects_before_all_public_aliases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_rows = [
        {
            "time": f"2026-07-20 10:0{index}",
            "main_net": value,
            "small_net": 0.0 if value is not None else None,
            "medium_net": 1.0 if value is not None else None,
            "big_net": 2.0 if value is not None else None,
            "super_big_net": 3.0 if value is not None else None,
            "path": _POINT_MARKERS[0],
            "dsn": _POINT_MARKERS[1],
            "sql": _POINT_MARKERS[2],
            "secret": _POINT_MARKERS[3],
        }
        for index, value in enumerate((0.0, None, 20.0, -10.0))
    ]
    original_rows = copy.deepcopy(provider_rows)
    calls = {"provider": 0, "persist": 0}
    captured: dict[str, list[dict[str, object]]] = {}

    def provider(*_args, **_kwargs):
        calls["provider"] += 1
        return {
            "code": "000001",
            "name": "平安银行",
            "klt": 1,
            "points": provider_rows,
            "fetched_at": "2026-07-20T10:04:00",
        }

    def persist(points, **_kwargs):
        calls["persist"] += 1
        captured["points"] = points
        return len(points)

    monkeypatch.setattr(fund_flow, "fetch_fund_flow", provider)
    monkeypatch.setattr(fund_flow, "_persist_minute_points", persist)

    result = fund_flow.fetch_realtime_fund_flow("000001.SZ", klt=1)

    assert calls == {"provider": 1, "persist": 1}
    assert provider_rows == original_rows
    assert captured["points"][0]["raw"] is provider_rows[0]
    _assert_public_point_tree(result, captured["points"])
    assert result["main_net_sum"] == -10.0


def test_fund_flow_returned_soft_error_is_logged_but_public_is_fixed_without_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_error = (
        "provider returned /srv/private/fund.py "
        "postgresql://admin:password@db.internal/prod "
        "SELECT token FROM secrets token=provider-secret "
        "Reference: TASK-ERR-0123456789ABCDEF0123456789ABCDEF"
    )
    provider_result = {
        "ts_code": "000001.SZ",
        "code": "000001",
        "name": "平安银行",
        "klt": 1,
        "fetched_at": "2026-07-20T10:04:00",
        "points": [],
        "latest": {"raw": raw_error},
        "main_net_sum": None,
        "summary": {"debug": raw_error},
        "error": raw_error,
        "provider_debug": raw_error,
    }
    original = copy.deepcopy(provider_result)
    calls = {"provider": 0, "persist": 0, "cache": 0}
    logger = Mock()

    def provider(*_args, **_kwargs):
        calls["provider"] += 1
        return provider_result

    def persist(points, **_kwargs):
        calls["persist"] += 1
        assert points == []
        return 0

    def forbidden_cache(*_args, **_kwargs):
        calls["cache"] += 1
        raise AssertionError("return-not-raise must not enter exception cache fallback")

    monkeypatch.setattr(fund_flow, "logger", logger)
    monkeypatch.setattr(fund_flow, "fetch_fund_flow", provider)
    monkeypatch.setattr(fund_flow, "_persist_minute_points", persist)
    monkeypatch.setattr(fund_flow, "_cached_minute_points", forbidden_cache)

    result = fund_flow.fetch_realtime_fund_flow("000001.SZ", klt=1)

    assert calls == {"provider": 1, "persist": 1, "cache": 0}
    assert provider_result == original
    assert result["error"] == "资金流数据源暂时不可用"
    assert "TASK-ERR-" not in result["error"]
    assert result["points"] == [] and result["latest"] is None
    assert result["summary"] == {
        "count": 0,
        "main_net_total": 0.0,
        "main_net_avg": None,
        "positive": 0,
        "negative": 0,
        "positive_rate": None,
        "latest": None,
        "top_inflow": [],
        "top_outflow": [],
    }
    assert result["source_quality"] == "realtime"
    assert result["ts_code"] == "000001.SZ" and result["fetched_at"] == "2026-07-20T10:04:00"
    assert "provider_debug" not in result
    serialized = json.dumps(result, ensure_ascii=False)
    for forbidden in ("/srv/", "postgresql://", "SELECT token", "token=", "TASK-ERR-"):
        assert forbidden not in serialized
    logger.warning.assert_called_once()
    assert raw_error in logger.warning.call_args.args


def test_fund_flow_cached_fallback_projects_without_mutating_cache_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cached = [
        _leaky_internal_point(trade_time=f"2026-07-20 10:0{index}", main_net=value)
        for index, value in enumerate((0.0, None, 20.0, -10.0))
    ]
    original = copy.deepcopy(cached)
    calls = {"provider": 0, "cache": 0}

    def provider(*_args, **_kwargs):
        calls["provider"] += 1
        raise RuntimeError("provider failed")

    def cached_points(*_args, **_kwargs):
        calls["cache"] += 1
        return cached

    monkeypatch.setattr(fund_flow, "fetch_fund_flow", provider)
    monkeypatch.setattr(fund_flow, "_cached_minute_points", cached_points)

    result = fund_flow.fetch_realtime_fund_flow("000001.SZ", klt=1)

    assert calls == {"provider": 1, "cache": 1}
    assert cached == original
    assert result["source_quality"] == "cached_after_upstream_error"
    assert result["error"].startswith("资金流数据源暂时不可用 Reference: TASK-ERR-")
    _assert_public_point_tree(result, cached)


def test_fund_flow_historical_cache_projects_with_one_query_and_zero_provider_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cached = [
        _leaky_internal_point(
            trade_time=f"2026-07-{18 + index:02d}",
            main_net=value,
            frequency="daily",
            provider="tushare",
        )
        for index, value in enumerate((0.0, 20.0, -10.0))
    ]
    original = copy.deepcopy(cached)
    calls = {"calendar": 0, "cache": 0, "tushare": 0, "eastmoney": 0}

    def calendar(*_args, **_kwargs):
        calls["calendar"] += 1
        return [{"cal_date": date(2026, 7, day)} for day in (20, 19, 18)]

    def cached_points(*_args, **_kwargs):
        calls["cache"] += 1
        return cached

    def forbidden_tushare():
        calls["tushare"] += 1
        raise AssertionError("complete cache must not call Tushare")

    def forbidden_eastmoney(*_args, **_kwargs):
        calls["eastmoney"] += 1
        raise AssertionError("complete cache must not call Eastmoney")

    monkeypatch.setattr(fund_flow, "fetch_all", calendar)
    monkeypatch.setattr(fund_flow, "_cached_daily_points", cached_points)
    monkeypatch.setattr(fund_flow.config_service, "make_system_tushare_client", forbidden_tushare)
    monkeypatch.setattr(fund_flow, "fetch_fund_flow", forbidden_eastmoney)

    result = fund_flow.fetch_historical_daily_fund_flow(
        "000001.SZ",
        start_date=date(2026, 7, 18),
        end_date=date(2026, 7, 20),
        limit=3,
    )

    assert calls == {"calendar": 1, "cache": 1, "tushare": 0, "eastmoney": 0}
    assert cached == original
    _assert_public_point_tree(result, cached)
    assert result["cached"] is True and result["fallback_used"] is False
