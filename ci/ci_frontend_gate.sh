#!/usr/bin/env bash
set -euo pipefail

expected_cache="/opt/a-stock-npm-cache"
cache="${NPM_CONFIG_CACHE:-}"

die() {
  printf 'frontend gate: %s\n' "$1" >&2
  exit 1
}

[[ "$(node -p 'process.versions.node')" == "22.17.0" ]] || die "Node version drift"
[[ "$(npm --version)" == "11.16.0" ]] || die "npm version drift"
[[ "$cache" == "$expected_cache" ]] || die "npm cache path drift"
[[ -d "$cache" && ! -L "$cache" ]] || die "npm cache must be a real directory"
[[ "$(stat -c '%u' "$cache")" == "$(id -u)" ]] || die "npm cache owner drift"
mode="$(stat -c '%a' "$cache")"
(( (8#$mode & 8#022) == 0 )) || die "npm cache permissions are too broad"

export PYTHONDONTWRITEBYTECODE=1
npm ci
if [[ -z "$(git branch --show-current)" ]]; then
  make policy POLICY_ARGS=--allow-detached-head
else
  make policy
fi
npm run gate
