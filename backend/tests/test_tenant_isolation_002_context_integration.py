from __future__ import annotations

import pytest

from src.infrastructure.postgres import fetch_val
from src.infrastructure.tenant_context import reset_current_user_id, set_current_user_id


pytestmark = pytest.mark.integration


def test_tenant_context_sets_postgres_setting_for_transaction_only() -> None:
    token = set_current_user_id(83001)
    try:
        value = fetch_val("SELECT current_setting('app.current_user_id', true)")
    finally:
        reset_current_user_id(token)
    assert value == "83001"

    assert fetch_val("SELECT current_setting('app.current_user_id', true)") in (None, "")


def test_tenant_context_does_not_leak_between_tasks() -> None:
    first = set_current_user_id(83002)
    try:
        assert fetch_val("SELECT current_setting('app.current_user_id', true)") == "83002"
    finally:
        reset_current_user_id(first)

    assert fetch_val("SELECT current_setting('app.current_user_id', true)") in (None, "")

    second = set_current_user_id(83003)
    try:
        assert fetch_val("SELECT current_setting('app.current_user_id', true)") == "83003"
    finally:
        reset_current_user_id(second)

    assert fetch_val("SELECT current_setting('app.current_user_id', true)") in (None, "")
