#!/usr/bin/env bash
set -euo pipefail

die() {
  printf 'frontend image cleanup: %s\n' "$1" >&2
  exit 1
}

stat_uid() {
  stat -c '%u' "$1" 2>/dev/null || stat -f '%u' "$1"
}

stat_mode() {
  stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"
}

canonical_path() {
  local target="$1" parent
  parent="$(dirname "$target")"
  printf '%s/%s\n' "$(cd "$parent" && pwd -P)" "$(basename "$target")"
}

revision="${1:-}"
run_key="${ASTOCK_CI_RUN_KEY:-}"
[[ "$revision" =~ ^[0-9a-f]{40}$ ]] || die "INVALID_REVISION"
[[ "$run_key" =~ ^pr-[A-Za-z0-9][A-Za-z0-9._-]{0,60}$ ]] || die "INVALID_RUN_KEY"
[[ "${GITHUB_REPOSITORY:-}" == "a-stock/a-stock-frontend" ]] \
  || die "INVALID_REPOSITORY"
if [[ "${GITHUB_EVENT_NAME:-}" == "pull_request" ]]; then
  [[ "${GITHUB_REF:-}" =~ ^refs/pull/[1-9][0-9]*/(head|merge)$ ]] \
    || die "INVALID_WORKFLOW_CONTEXT"
elif [[ "${GITHUB_EVENT_NAME:-}" == "workflow_dispatch" ]]; then
  [[ "${GITHUB_REF:-}" == "refs/heads/master" ]] || die "INVALID_WORKFLOW_CONTEXT"
else
  die "INVALID_WORKFLOW_CONTEXT"
fi

repo_root="$(git rev-parse --show-toplevel 2>/dev/null)" || die "SOURCE_CHECK_FAILED"
[[ "$(pwd -P)" == "$(cd "$repo_root" && pwd -P)" ]] || die "SOURCE_CHECK_FAILED"
[[ "$(git rev-parse HEAD 2>/dev/null)" == "$revision" ]] || die "SOURCE_CHECK_FAILED"

runner_temp="${RUNNER_TEMP:-}"
[[ "$runner_temp" == /* && -d "$runner_temp" && ! -L "$runner_temp" ]] \
  || die "RUNNER_TEMP_INVALID"
[[ "$(cd "$runner_temp" && pwd -P)" == "$runner_temp" ]] \
  || die "RUNNER_TEMP_INVALID"
[[ "$(stat_uid "$runner_temp")" == "$(id -u)" ]] || die "RUNNER_TEMP_INVALID"

run_dir="$runner_temp/astock-frontend-pr-cleanup-$run_key"
if [[ -e "$run_dir" ]]; then
  [[ -d "$run_dir" && ! -L "$run_dir" ]] || die "RETRY_DIRECTORY_INVALID"
  [[ "$(canonical_path "$run_dir")" == "$run_dir" ]] || die "RETRY_DIRECTORY_INVALID"
  [[ "$(stat_uid "$run_dir")" == "$(id -u)" && "$(stat_mode "$run_dir")" == 700 ]] \
    || die "RETRY_DIRECTORY_INVALID"
else
  umask 077
  mkdir -m 700 "$run_dir"
fi

stdout_log="$run_dir/docker.stdout"
stderr_log="$run_dir/docker.stderr"
retry_evidence="$run_dir/retry-evidence"
local_image="astock-frontend-ci:${revision}-${run_key}"

prepare_logs() {
  : >"$stdout_log"
  : >"$stderr_log"
  chmod 600 "$stdout_log" "$stderr_log"
}

discard_logs() {
  rm -f -- "$stdout_log" "$stderr_log"
}

record_failure() {
  discard_logs
  printf 'schema_version=1\nstatus=%s\nrevision=%s\nrun_key=%s\n' \
    "$1" "$revision" "$run_key" >"$retry_evidence"
  chmod 600 "$retry_evidence"
}

prepare_logs
if docker image inspect "$local_image" >"$stdout_log" 2>"$stderr_log"; then
  discard_logs
else
  inspect_error="$(tr -d '\r' <"$stderr_log")"
  inspect_output="$(tr -d '\r' <"$stdout_log")"
  discard_logs
  if [[ -z "$inspect_output" ]] && {
    [[ "$inspect_error" == "Error: No such image: $local_image" ]] \
      || [[ "$inspect_error" == "Error response from daemon: No such image: $local_image" ]]
  }; then
    rm -f -- "$retry_evidence"
    rm -rf -- "$run_dir"
    printf 'frontend image cleanup: CLEANUP_NOT_NEEDED\n'
    exit 0
  fi
  record_failure "IMAGE_INSPECT_FAILED"
  die "IMAGE_INSPECT_FAILED"
fi

prepare_logs
if ! docker image rm -f -- "$local_image" >"$stdout_log" 2>"$stderr_log"; then
  record_failure "IMAGE_REMOVE_FAILED"
  die "IMAGE_REMOVE_FAILED"
fi
discard_logs
rm -f -- "$retry_evidence"
rm -rf -- "$run_dir"
printf 'frontend image cleanup: CLEANUP_COMPLETE\n'
