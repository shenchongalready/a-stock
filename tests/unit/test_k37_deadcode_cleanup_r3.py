from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from src.config import factor_anchors
from src.services.event import event_extractor_service
from src.services.llm import llm_service
from src.services.market import market_validator_service


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def test_only_dead_factor_calibration_symbols_are_removed() -> None:
    assert not hasattr(factor_anchors, "CALIBRATION_LOW_PERCENTILE")
    assert not hasattr(factor_anchors, "CALIBRATION_HIGH_PERCENTILE")
    source = (ROOT / "src/config/factor_anchors.py").read_text(encoding="utf-8")
    assert "FACTOR_ANCHOR_CALIBRATION_LOW_PERCENTILE" not in source
    assert "FACTOR_ANCHOR_CALIBRATION_HIGH_PERCENTILE" not in source
    assert "DIRECTION_POSITIVE_CUTOFF" in source
    assert "DIRECTION_NEGATIVE_CUTOFF" in source


def test_only_dead_llm_templates_are_removed_and_general_fallback_remains() -> None:
    assert "news_classify" not in llm_service.PROMPT_TEMPLATES
    assert "trade_review" not in llm_service.PROMPT_TEMPLATES
    assert "general_chat" in llm_service.PROMPT_TEMPLATES
    fallback = (
        llm_service.PROMPT_TEMPLATES.get("unknown_dynamic_task")
        or llm_service.PROMPT_TEMPLATES["general_chat"]
    )
    assert fallback is llm_service.PROMPT_TEMPLATES["general_chat"]


def test_deleted_names_are_absent_from_runtime_dispatch_surfaces() -> None:
    exact_names = (
        "news_classify",
        "FACTOR_ANCHOR_CALIBRATION_LOW_PERCENTILE",
        "FACTOR_ANCHOR_CALIBRATION_HIGH_PERCENTILE",
    )
    roots = (
        ROOT / "src/services/data_sync/task_execution_policy.py",
        ROOT / "src/services/task_handler_parts",
        ROOT / "src/workers",
        ROOT / "src/schedulers",
        ROOT / "src/api",
        ROOT / "src/config",
    )
    for root in roots:
        paths = [root] if root.is_file() else sorted(root.rglob("*.py"))
        for path in paths:
            source = path.read_text(encoding="utf-8")
            for name in exact_names:
                assert name not in source, f"{name} still reachable via {path}"
    llm_source = (ROOT / "src/services/llm/llm_service.py").read_text(
        encoding="utf-8"
    )
    assert '"trade_review": {' not in llm_source


def test_date_only_paths_remain_live_and_semantically_guarded() -> None:
    event_day = datetime(2026, 7, 23)
    assert (
        market_validator_service._event_session(
            event_time=event_day,
            event_has_time=False,
            is_event_trade_day=True,
        )
        == "date_only"
    )
    assert event_extractor_service._date_only(event_day).isoformat() == "2026-07-23"
    extractor_source = (
        ROOT / "src/services/event/event_extractor_service.py"
    ).read_text(encoding="utf-8")
    assert extractor_source.count("_date_only(") >= 3
