"""risk_model_service facade — GOD-FILE-SPLIT-001 B2(纯移零逻辑改)。

原 1211 行按阶段拆入 risk_model_service_parts/:
  compute(run/evaluate 编排 + assemble 原语 + 校验 + 共享 helper)
  persist(persist_style/factor/risk 落库 + 读回 + 可变缓存全局 _BULK_EXPOSURE_STORE/_PERSISTED_EXPOSURE_PANEL_CACHE)
  bulk(批装 preload/assemble_bulk + _RiskHistoryCache/_BulkRiskBatchContext)
此处纯 re-export 保 public import 路径不变(`from ...risk_model_service import <name>` 及 rms.<name>)。

⚠️ 三向调用环(compute↔persist、persist↔bulk)无拓扑序 → 各 part **所有 def 在前、模块底部**才 `from .sibling import <names>`;
facade 先 import compute 触发链式加载、各 part defs 均先于其底部 import 完成 → 无部分绑定、bare-name 运行时全解析。
可变缓存全局单一 home 于 persist;facade `import *`(各 part __all__ 含私有名)取同一对象、保 rms._PERSISTED_EXPOSURE_PANEL_CACHE.clear() 等钩子。
下方 re-import 原顶层依赖(build_style_exposures/factor_covariance/... )以复原原模块对外属性面(如 rms.build_style_exposures 被测直接调用)。
"""
from __future__ import annotations

import multiprocessing
import time
from bisect import bisect_left, bisect_right, insort
from datetime import date, timedelta
from typing import Any

import numpy as np

from src.infrastructure.postgres import dispose_engine
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.risk_model.exposures import STYLE_FACTORS, build_style_exposures
from src.quant.risk_model.panel import assemble_estimation_panel_from_rows
from src.quant.risk_model.regression import align_lagged_exposure_returns, cross_section_factor_returns
from src.quant.risk_model.risk import factor_covariance, specific_risk
from src.quant.risk_model.validation import style_exposure_orthogonality_report
from src.repositories import pit_data_repository, risk_model_repository
from src.services.data_sync.data_sync_unit_service import (
    heartbeat_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.factor.risk_model_vra_service import apply_vra_to_factor_covariance_result

from src.services.factor.risk_model_service_parts.compute import *  # noqa: F401,F403,E402
from src.services.factor.risk_model_service_parts.persist import *  # noqa: F401,F403,E402
from src.services.factor.risk_model_service_parts.bulk import *  # noqa: F401,F403,E402
