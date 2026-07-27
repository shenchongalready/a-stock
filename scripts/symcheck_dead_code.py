#!/usr/bin/env python
"""死码 symcheck:符号引用计数(判死前置门·固化自删码车临时 AST/grep 流程)。

用法:
    python scripts/symcheck_dead_code.py SYMBOL [SYMBOL ...]

扫描面(三眼回炉③钉定 2026-07-11·第三批死码车前置):仓根全部 *.py——
含 src/ tests/ **scripts/** alembic/ 与各级 **conftest.py**(scripts 与 conftest 曾不在
删码车 α/β 临时检测器扫描面,引用藏身其中会漏判;本脚本 rglob 全捕,不再靠人记)。
排除:.venv / __pycache__ / .git / web(TS 面另核)。

判死标准=「双零」:符号在定义行(def/class 本体)之外引用 0(src 面 0 + 测试面 0)。
逐行词界匹配(含字符串字面量——任务名字符串派发/mock 靶 setattr 这类动态引用同样计入)。

★本脚本只出引用清单,不替代白名单六面人工核:registry 注册 / jobs cron / CLI+scripts 入口 /
api enqueue / 任务名字符串派发 / dormant 声明 / mock 靶 / re-export 消费 / 星导入共享面。
全量单测套件是 mock 靶终审(删后必跑)。

退出码:全部符号双零 → 0;任一符号有定义外引用 → 1(可作 gate 用)。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_PARTS = {".venv", "__pycache__", ".git", "web", "web-next", "node_modules"}
DEF_PATTERN = "^\\s*(?:async\\s+def|def|class)\\s+{name}\\b"


def _scan_files() -> list[Path]:
    return [
        path
        for path in sorted(REPO_ROOT.rglob("*.py"))
        if not (set(path.relative_to(REPO_ROOT).parts[:-1]) & EXCLUDED_PARTS)
    ]


def check_symbol(symbol: str, files: list[Path]) -> tuple[list[str], list[str]]:
    word = re.compile(rf"\b{re.escape(symbol)}\b")
    definition = re.compile(DEF_PATTERN.format(name=re.escape(symbol)))
    defs: list[str] = []
    refs: list[str] = []
    self_path = Path(__file__).resolve()
    for path in files:
        if path.resolve() == self_path:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        rel = path.relative_to(REPO_ROOT)
        for lineno, line in enumerate(lines, start=1):
            if not word.search(line):
                continue
            record = f"{rel}:{lineno}: {line.strip()[:160]}"
            if definition.search(line):
                defs.append(record)
            else:
                refs.append(record)
    return defs, refs


def main(argv: list[str]) -> int:
    symbols = [arg for arg in argv if not arg.startswith("-")]
    if not symbols:
        print(__doc__)
        return 2
    files = _scan_files()
    print(f"扫描面: {len(files)} 个 .py 文件(仓根 rglob·排除 {sorted(EXCLUDED_PARTS)})")
    any_referenced = False
    for symbol in symbols:
        defs, refs = check_symbol(symbol, files)
        verdict = "DOUBLE-ZERO(判死候选·白名单六面仍须人工核)" if not refs else f"REFERENCED x{len(refs)}"
        print(f"\n== {symbol} -> {verdict}")
        for record in defs:
            print(f"  [def] {record}")
        for record in refs:
            print(f"  [ref] {record}")
        if refs:
            any_referenced = True
    return 1 if any_referenced else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
