"""factor_science_prep_service facade — GOD-FILE-SPLIT-001 B3(纯移零逻辑改)。

原 2568 行按域拆入 factor_science_prep_parts/(_shared/orchestration/compute/market_load/candidates/financial/profiling)。
此处复原原顶层 import(对外属性面)+ 七 part import * re-export 全名(各 part __all__ 含私有)。
⚠️ 域间调用环 → 各 part 所有 def 在前、模块底部才 from .sibling import;_shared(dataclass+常量+纯 helper)为叶子、各 part top-import。
可变全局 _FS_PREP_SHARED_CONTEXT(fork 子进程共享)/_FS_PREP_DB_LOCK 单一 home 于 orchestration、其 bare 读写者(run/shard/build_window_context)同 part。
"""
from __future__ import annotations

import csv
import ast
import importlib
import inspect
import json
import math
import multiprocessing
import resource
import time
import tracemalloc
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import numpy as np
from sqlalchemy import text

from src.config import factor_anchors as anchors
from src.config import risk_model_config as risk_cfg
from src.infrastructure.postgres import dispose_engine, fetch_all, session_scope
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.factor_science_prep import (
    factor_batches,
    monthly_non_overlapping_dates,
    non_overlapping_t_stat,
    series_distribution,
    top_quintile_turnover,
)
from src.quant.factors import evaluate_factor, get_factor, list_factors
from src.quant.factors.registry import FactorDefinition
from src.repositories import risk_model_repository
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    heartbeat_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.factor import factor_service as factor_mod
from src.services.data_sync.task_run_service import (
    create_task_run,
    mark_task_failed,
    mark_task_running,
    mark_task_succeeded,
    update_task_progress,
)
from src.services.market.tradable_universe_service import TRADABLE_ADV_WINDOW_DAYS, evaluate_tradable_status
from src.utils.dates import flexible_date_value

from src.services.factor.factor_science_prep_parts._shared import *  # noqa: F401,F403,E402
from src.services.factor.factor_science_prep_parts.orchestration import *  # noqa: F401,F403,E402
from src.services.factor.factor_science_prep_parts.compute import *  # noqa: F401,F403,E402
from src.services.factor.factor_science_prep_parts.market_load import *  # noqa: F401,F403,E402
from src.services.factor.factor_science_prep_parts.candidates import *  # noqa: F401,F403,E402
from src.services.factor.factor_science_prep_parts.financial import *  # noqa: F401,F403,E402
from src.services.factor.factor_science_prep_parts.profiling import *  # noqa: F401,F403,E402
