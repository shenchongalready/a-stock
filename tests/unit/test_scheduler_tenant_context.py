from __future__ import annotations

from typing import Any

import pytest

from src.infrastructure.tenant_context import DB_ROLE_BYPASS, current_db_role
from src.schedulers import jobs


pytestmark = pytest.mark.unit


def test_weekly_review_reads_and_writes_under_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {"session_roles": [], "save_role": None}

    class FakeRows:
        def mappings(self):
            return self

        def all(self):
            return [{"id": 1, "title": "r", "report_type": "weekly", "file_path": "x", "generated_at": "now"}]

    class FakeSession:
        def execute(self, statement, params):
            seen["session_roles"].append(current_db_role())
            return FakeRows()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class SessionContext:
        def __enter__(self):
            return FakeSession()

        def __exit__(self, exc_type, exc, tb):
            return False

    def fake_save_report(**kwargs):
        seen["save_role"] = current_db_role()
        seen["save_kwargs"] = kwargs
        return {"id": 88}

    monkeypatch.setattr(jobs, "session_scope", lambda: SessionContext())
    monkeypatch.setattr(jobs, "save_report", fake_save_report)

    result = jobs.job_weekly_review({})

    assert result == {"report_id": 88, "report_count": 1}
    assert seen["session_roles"] == [DB_ROLE_BYPASS]
    assert seen["save_role"] == DB_ROLE_BYPASS
