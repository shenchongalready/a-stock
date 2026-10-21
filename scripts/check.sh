#!/bin/bash
# 推送前检查：全局 pre-push 钩子每次推送前会自动跑（基准 CHECK_BASE 由钩子传入），也可以手动跑。
# 只检查改到的部分（后端、前端）；CHECK_ALL=1 scripts/check.sh 全跑。
# 命令照 AGENTS.md"改完怎么检查"。（2026-10-21 加）
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

base=${CHECK_BASE:-$(git merge-base HEAD origin/main 2>/dev/null || echo HEAD)}
# --no-renames：改名时新旧路径都列出来；quotePath=false：中文路径不转义，否则匹配不上目录
if ! files=$(git -c core.quotePath=false diff --name-only --no-renames "$base"); then
    echo "算不出改动范围（基准 ${base}），改为全部检查。" >&2
    CHECK_ALL=1
fi
files+=$'\n'$(git -c core.quotePath=false ls-files --others --exclude-standard)
changed=$(grep -v -E '^$|\.md$|^docs/' <<<"$files" || true)
touched() { [ "${CHECK_ALL:-0}" = 1 ] || grep -q -E "$1" <<<"$changed"; }
ran=0

if touched '^backend/'; then
    echo "== 后端单元测试"
    (cd backend && uv run pytest -m unit -q)
    ran=1
fi
if touched '^frontend/'; then
    echo "== 前端 gate（类型检查、lint、依赖策略、单元测试、构建）"
    # npm ci 每次都会删掉重装依赖，很慢；只在本地装的依赖和当前锁文件对不上时才跑（装好后记下锁文件的哈希）
    lock=$(shasum -a 256 frontend/package-lock.json | cut -d' ' -f1)
    stamp=frontend/node_modules/.check-installed-lock
    if [ "$(cat "$stamp" 2>/dev/null)" != "$lock" ]; then
        (cd frontend && npm ci)
        echo "$lock" > "$stamp"
    fi
    (cd frontend && npm run gate)
    ran=1
fi

if [ $ran = 0 ]; then
    echo "只改了文档或其他文件，不用检查。"
else
    echo "检查全部通过。"
fi
