#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: $0 MODE BASE_SHA HEAD_SHA" >&2
  exit 2
fi

mode="$1"
base_sha="$2"
head_sha="$3"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(cd "$script_dir/.." && pwd -P)"
cd "$repo_root"

case "$mode" in
  docs|governance) ;;
  *)
    echo "unsupported backend governance gate mode" >&2
    exit 2
    ;;
esac
if [[ ! "$base_sha" =~ ^[0-9a-f]{40}$ ||
      ! "$head_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "backend governance gate requires full lowercase commit SHAs" >&2
  exit 2
fi
git cat-file -e "$base_sha^{commit}" 2>/dev/null
git cat-file -e "$head_sha^{commit}" 2>/dev/null
git merge-base --is-ancestor "$base_sha" "$head_sha"
python3 -c 'import sys; assert sys.version_info[:2] == (3, 11)'

if [[ "$mode" == "docs" ]]; then
  python3 - "$repo_root" <<'PY'
import importlib.util
import sys
from pathlib import Path

root = Path(sys.argv[1])
policy_path = root / "scripts/check_repository_policy.py"
spec = importlib.util.spec_from_file_location("repository_policy", policy_path)
if spec is None or spec.loader is None:
    raise SystemExit("repository snapshot policy is unavailable")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

targets, manifest_errors = policy.validate_manifest(root)
errors = sorted(
    set(
        [
            *manifest_errors,
            *policy.validate_tracked_paths(root),
            *policy.validate_repository_file_set(root, targets),
        ]
    )
)
if errors:
    print(f"repository_snapshot_policy=FAIL violations={len(errors)}")
    for error in errors:
        print(f"- {error}")
    raise SystemExit(1)
print("repository_snapshot_policy=PASS")
PY
else
  python3 scripts/check_repository_policy.py \
    --root "$repo_root" \
    --allow-detached-head
  python3 -m pytest -q --noconftest tests/unit/test_repository_policy.py
fi

git diff --check "$base_sha" "$head_sha" --
printf 'backend_%s_gate=PASS\n' "$mode"
