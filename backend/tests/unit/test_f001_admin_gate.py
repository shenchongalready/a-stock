"""修复车 F-001 · P0 越权面封堵(6 端点补 admin gate·2026-07-10)。

覆盖 DoD:每端点签名级断言 Depends(admin_user) 真挂(防 F-001 类复发·同 C-4 signature 测)
+ 非 admin → 403(gate 真拒)。三态矩阵(匿名/USER/admin → 401/403/200)归 Codex 真库验(主档 §6.2)。
F-002(export 无界)拆二期:table allowlist + size cap + streaming/async。
"""
from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.params import Depends as DependsParam

import src.api.management_routes as management_routes
import src.api.market_routes as market_routes
from src.api.auth_dependencies import admin_user

pytestmark = pytest.mark.unit


# ─────────────── 6 端点依赖真挂(签名级·挂错/漏挂即红) ───────────────

_GATED_ENDPOINTS = [
    market_routes.market_sync_jobs_api,            # GET  /market/sync-jobs
    market_routes.list_data_source_health_api,     # GET  /admin/data-sources/health
    market_routes.run_data_source_health_api,      # POST /admin/data-sources/health/run
    management_routes.backup_list_api,             # GET  /backup/list
    management_routes.backup_database_api,         # POST /backup/database
    management_routes.backup_export_table_api,     # POST /backup/export-table
]


@pytest.mark.parametrize("endpoint", _GATED_ENDPOINTS, ids=lambda e: e.__name__)
def test_endpoint_wired_to_admin_user_dependency(endpoint):
    # F-001 机制真相:route 函数签名里真挂 Depends(admin_user)——挂 current_user/漏挂均红
    deps = [
        param.default.dependency
        for param in inspect.signature(endpoint).parameters.values()
        if isinstance(param.default, DependsParam)
    ]
    assert admin_user in deps, f"{endpoint.__name__} 未挂 Depends(admin_user)"


# ─────────────── gate 真拒:非 admin → 403 ───────────────

def test_admin_user_gate_rejects_non_admin_403():
    with pytest.raises(HTTPException) as exc:
        admin_user(user=SimpleNamespace(is_admin=False))
    assert exc.value.status_code == 403
    ok = SimpleNamespace(is_admin=True)
    assert admin_user(user=ok) is ok
