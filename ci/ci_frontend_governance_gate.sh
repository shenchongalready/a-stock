#!/usr/bin/env bash
set -euo pipefail

impact="${1:-}"
base_sha="${2:-}"
head_sha="${3:-}"

die() {
  printf 'frontend governance gate: %s\n' "$1" >&2
  exit 1
}

[[ "$impact" == "docs" || "$impact" == "governance" ]] \
  || die "impact must be docs or governance"
[[ "$base_sha" =~ ^[0-9a-f]{40}$ ]] || die "invalid base SHA"
[[ "$head_sha" =~ ^[0-9a-f]{40}$ ]] || die "invalid head SHA"
git cat-file -e "${base_sha}^{commit}" 2>/dev/null || die "base commit missing"
git cat-file -e "${head_sha}^{commit}" 2>/dev/null || die "head commit missing"
git merge-base --is-ancestor "$base_sha" "$head_sha" 2>/dev/null \
  || die "base is not an ancestor of head"
[[ "$(node -p 'process.versions.node')" == "22.17.0" ]] || die "Node version drift"
[[ "$(npm --version)" == "11.16.0" ]] || die "npm version drift"

policy_args=()
if [[ -z "$(git branch --show-current)" ]]; then
  policy_args=(--allow-detached-head)
fi

if [[ "$impact" == "docs" ]]; then
  node scripts/check_repository_policy.mjs "${policy_args[@]}"
else
  make policy "POLICY_ARGS=${policy_args[*]}"
fi
git diff --check "$base_sha" "$head_sha"
