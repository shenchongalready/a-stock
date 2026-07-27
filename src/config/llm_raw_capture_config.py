"""O-C RAWCAP(观测性维·2026-07-14):承重 LLM 原文捕获治理配置。

承重白名单**默认开**(取证优先·env 总闸留彻底关出口);白名单实际字符串按各服务
LLM_FEATURE/TASK_TYPE 常量核定:sector_digest(盘前赛道要点)/premarket_summary(盘前简报)/
stock_analysis(个股研报·2026-07-15 切 DeepSeek 随切入册)/investor_qa_confirm(互动易
确认)/ir_record_confirm(IR 记录确认)。C-2 验证引擎经纯统计判定、无 LLM chat 调用点,
白名单不含(实况修正,原 spec 曾列)。
"""

from __future__ import annotations

import os

from src.config.domain_env import env_csv, env_int


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


LLM_RAW_CAPTURE_ENABLED = _env_bool("LLM_RAW_CAPTURE_ENABLED", True)
LLM_RAW_CAPTURE_TASK_TYPES = frozenset(
    env_csv(
        "LLM_RAW_CAPTURE_TASK_TYPES",
        # REPORT-LINE-SWITCH 钉③b(2026-07-15):premarket_summary 入册——报告线切 DeepSeek 后
        # 原文留证覆盖全报告线(抽审要能复盘「GPT-5.6」类实体幻觉·O-C 建了要证明能抓);
        # STOCK-ANALYSIS-SWITCH(同日):stock_analysis 随切入册(同一取证理由)。
        ("sector_digest", "premarket_summary", "stock_analysis", "investor_qa_confirm", "ir_record_confirm"),
    )
)
LLM_RAW_CAPTURE_RETENTION_DAYS = env_int("LLM_RAW_CAPTURE_RETENTION_DAYS", 90)
