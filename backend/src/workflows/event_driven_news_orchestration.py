from __future__ import annotations

from typing import Any, Callable

from src.services.event_query.impacts import normalize_event_ids


WorkflowFn = Callable[..., dict[str, Any]]


def run_event_driven_news_workflow_impl(
    *,
    sync_sources: list[str] | None,
    limit_per_source: int,
    news_limit: int,
    write_report: bool,
    family_id: int | None,
    user_id: int | None,
    account_id: int | None,
    portfolio_id: int | None,
    include_market_signals: bool,
    validate_market: bool,
    checkpoint: Callable[[str], None] | None,
    sync_news_fn: WorkflowFn,
    extract_events_fn: WorkflowFn,
    create_impacts_fn: WorkflowFn,
    sync_market_signals_fn: WorkflowFn,
    validate_impacts_fn: WorkflowFn,
    save_report_fn: WorkflowFn,
) -> dict[str, Any]:
    """Five cooperative stages plus the optional terminal report persist."""
    check = checkpoint or (lambda _stage: None)
    sources = sync_sources or ["eastmoney_global", "gdelt", "cninfo"]

    check("event_workflow.news_sync.before")
    sync_result = _call(
        sync_news_fn,
        checkpoint,
        sources=sources,
        limit_per_source=limit_per_source,
        family_id=family_id,
        user_id=user_id,
        account_id=account_id,
        portfolio_id=portfolio_id,
    )
    check("event_workflow.news_sync.after")

    check("event_workflow.extraction.before")
    extracted = _call(extract_events_fn, checkpoint, limit=news_limit, sources=sources)
    check("event_workflow.extraction.after")
    event_ids = normalize_event_ids(extracted.get("event_ids"))

    check("event_workflow.impacts.before")
    impacts = _call(create_impacts_fn, checkpoint, event_ids)
    check("event_workflow.impacts.after")

    signal_sync = None
    if include_market_signals:
        check("event_workflow.market_signals.before")
        signal_sync = _call(
            sync_market_signals_fn,
            checkpoint,
            portfolio_id=portfolio_id,
            account_id=account_id,
            family_id=family_id,
            user_id=user_id,
            limit=min(limit_per_source, 30),
        )
        check("event_workflow.market_signals.after")

    validation = None
    if validate_market:
        check("event_workflow.validation.before")
        validation = _call(validate_impacts_fn, checkpoint, limit=500)
        check("event_workflow.validation.after")

    sync_failures = [
        {
            "stage": "news_sync",
            "source": str(row.get("source") or ""),
            "error": str(row.get("error") or "")[:200],
        }
        for row in (sync_result.get("results") or [])
        if isinstance(row, dict) and row.get("ok") is False
    ]
    degrade_reasons = (
        sync_failures
        + list(extracted.get("degrade_reasons") or [])
        + list(impacts.get("degrade_reasons") or [])
    )
    report = None
    if write_report:
        check("event_workflow.report.before")
        report = _call(
            save_report_fn,
            checkpoint,
            impacts,
            event_ids=event_ids,
            degrade_reasons=degrade_reasons,
            family_id=family_id,
            user_id=user_id,
            account_id=account_id,
        )
        check("event_workflow.report.after")

    return {
        "news_sync": sync_result,
        "events": extracted,
        "event_graph_sync": {"status": "skipped", "reason": "event_extractor_pg_first"},
        "impacts": impacts,
        "signal_sync": signal_sync,
        "market_validation": validation,
        "report": report,
    }


def _call(
    function: WorkflowFn,
    checkpoint: Callable[[str], None] | None,
    *args: Any,
    **kwargs: Any,
) -> dict[str, Any]:
    if checkpoint is not None:
        kwargs["checkpoint"] = checkpoint
    return function(*args, **kwargs)


__all__ = ["run_event_driven_news_workflow_impl"]
