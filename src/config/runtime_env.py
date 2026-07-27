"""服务层 runtime env 统一读点(结构收敛车 ST-5·2026-07-10)。

原则:服务代码不直读 `os.getenv`(结构收敛 T1 配置绕行违例);服务层 runtime 开关/参数
一律经本模块 accessor——**调用时读**(保留各点原「随时改 env 即生效/测试可 monkeypatch」
语义),真值集/默认值/异常回退与原直读点逐一保真。新增服务层 env 键在此登记。
分工:`settings`(启动期核心配置·import 时定)与 `domain_env`(领域数值 env 防呆)不动。
"""
from __future__ import annotations

import os

_TRUTHY = {"1", "true", "yes", "on"}


def runtime_env_str(name: str, default: str = "") -> str:
    """通用字符串读点(含动态键名场景,如 llm provider override 的 spec 内 env 键)。"""
    return os.getenv(name, default)


def env_flag(name: str, default: str = "false") -> bool:
    """真值开关:{1,true,yes,on} 不分大小写(AUTH_ENABLED / ALLOW_INSECURE_MULTIUSER 同族)。"""
    return str(os.getenv(name, default)).lower() in _TRUTHY


def env_interval_seconds(name: str, default: float) -> float:
    """节流间隔秒:非法值回退 default·下限 0(eastmoney/investor_qa/concept_ingest 同族)。"""
    try:
        return max(0.0, float(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return float(default)
