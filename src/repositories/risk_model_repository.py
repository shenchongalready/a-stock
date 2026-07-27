"""risk_model_repository facade — GOD-FILE-SPLIT-001 B1（纯移零逻辑改）。

原 1643 行按实体拆入 risk_model_repository_parts/（helpers/estimation_panel/factor_exposures/
factor_returns/factor_covariance/specific）；此处纯 re-export 保 public import 路径不变
（`from src.repositories import risk_model_repository` → `rmr.<name>`，及 `from ... import <name>`）。
底层 fetch_all/fetch_val/session_scope 亦 re-import 以保 `rmr.fetch_all` 属性（测试 mock 靶兼容）。
"""
from __future__ import annotations

from src.infrastructure.postgres import fetch_all, fetch_val, session_scope  # noqa: F401
from src.repositories.risk_model_repository_parts.helpers import *  # noqa: F401,F403
from src.repositories.risk_model_repository_parts.estimation_panel import *  # noqa: F401,F403
from src.repositories.risk_model_repository_parts.factor_exposures import *  # noqa: F401,F403
from src.repositories.risk_model_repository_parts.factor_returns import *  # noqa: F401,F403
from src.repositories.risk_model_repository_parts.factor_covariance import *  # noqa: F401,F403
from src.repositories.risk_model_repository_parts.specific import *  # noqa: F401,F403
