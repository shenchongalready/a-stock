"""日志初始化：强制 UTF-8 输出，避免 Windows 终端默认 GBK 导致中文乱码。

Windows 上 Python 默认走 sys.stdout 的编码 = code page（cp936/GBK），
我们的代码里到处是中文消息，碰到 GBK 不能编码的字符（比如不常见的中文标点）
就会抛 UnicodeEncodeError，或者被 errors='replace' 显示成 '?'。
做法：在 setup_logging 里把 stdout / stderr 强转 UTF-8 + 不抛异常。
"""

import logging
import sys
from typing import IO

from src.config.settings import settings


def _coerce_utf8(stream: IO[str] | None) -> None:
    if stream is None:
        return
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            # 某些被重定向的流（PowerShell Receive-Job 抓的）不支持 reconfigure，忽略即可
            pass


def setup_logging() -> None:
    _coerce_utf8(sys.stdout)
    _coerce_utf8(sys.stderr)

    root = logging.getLogger()
    # 清掉旧 handler，避免重复 setup 时累加
    for h in list(root.handlers):
        root.removeHandler(h)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
    root.addHandler(handler)
    root.setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
