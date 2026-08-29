#!/usr/bin/env bash
set -euo pipefail

readonly expected_registry="registry.a-stock.cc"
readonly expected_repository="$expected_registry/a-stock/a-stock-frontend"
registry="${CI_REGISTRY:-}"
repository="${CI_REGISTRY_IMAGE:-}"
registry_username="${CI_REGISTRY_USER:-}"
registry_password="${CI_REGISTRY_PASSWORD:-}"
job_token="${CI_JOB_TOKEN:-}"
unset ASTOCK_ACR_PUSH_USERNAME ASTOCK_ACR_PUSH_PASSWORD CI_REGISTRY_PASSWORD
if [[ -n "$job_token" && "$job_token" == "$registry_password" ]]; then
  unset CI_JOB_TOKEN
fi
unset job_token
readonly source_base="https://git.a-stock.cc/a-stock/a-stock-frontend/commit"
readonly trusted_run_alias="/var/run"
readonly trusted_run_target="/run"
readonly trusted_run_namespace="act"
run_dir=""
run_dir_owned=false
docker_started=false
local_image=""
verified_digest=""
cleanup_digest=""
docker_stdout_file=""
docker_stderr_file=""
registry_session_started=false
cleanup_failure_status=""

die() {
  printf 'frontend image publish: %s\n' "$1" >&2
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

is_trusted_system_run_output() {
  local raw_path="$1" canonical="$2" alias_target
  [[ "$raw_path" == "$trusted_run_alias/$trusted_run_namespace/"* ]] || return 1
  [[ "$canonical" == "$trusted_run_target/$trusted_run_namespace/"* ]] || return 1
  [[ "${raw_path#"$trusted_run_alias"}" == "${canonical#"$trusted_run_target"}" ]] \
    || return 1
  [[ -L "$trusted_run_alias" ]] || return 1
  [[ "$(stat_uid "$trusted_run_alias")" == 0 ]] || return 1
  alias_target="$(readlink "$trusted_run_alias" 2>/dev/null)" || return 1
  [[ "$alias_target" == "$trusted_run_target" ]]
}

is_trusted_output_location() {
  local runner_temp="$1" output_file="$2" canonical="$3" runner_canonical
  runner_canonical="$(cd "$runner_temp" && pwd -P)" || return 1
  if [[ "$canonical" == "$output_file" && "$canonical" == "$runner_canonical/"* ]]; then
    return 0
  fi
  is_trusted_system_run_output "$output_file" "$canonical"
}

assert_runner_paths() {
  local runner_temp="$1" output_file="${2:-}" output_canonical
  [[ "$runner_temp" == /* && -d "$runner_temp" && ! -L "$runner_temp" ]] \
    || die "runner temp invalid"
  [[ "$(cd "$runner_temp" && pwd -P)" == "$runner_temp" ]] \
    || die "runner temp ancestry invalid"
  [[ "$(stat_uid "$runner_temp")" == "$(id -u)" ]] || die "runner temp owner invalid"
  if [[ -n "$output_file" ]]; then
    [[ "$output_file" == /* && -f "$output_file" && ! -L "$output_file" ]] \
      || die "GITHUB_OUTPUT invalid"
    output_canonical="$(canonical_path "$output_file" 2>/dev/null)" \
      || die "GITHUB_OUTPUT ancestry invalid"
    is_trusted_output_location "$runner_temp" "$output_file" "$output_canonical" \
      || die "GITHUB_OUTPUT ancestry invalid"
    [[ "$(stat_uid "$output_file")" == "$(id -u)" ]] || die "GITHUB_OUTPUT owner invalid"
  fi
}

prepare_docker_capture() {
  local operation="$1"
  [[ "$operation" =~ ^[a-z0-9-]+$ ]] || die "DOCKER_OPERATION_INVALID"
  docker_stdout_file="$run_dir/docker-$operation.stdout"
  docker_stderr_file="$run_dir/docker-$operation.stderr"
  : >"$docker_stdout_file"
  : >"$docker_stderr_file"
  chmod 600 "$docker_stdout_file" "$docker_stderr_file"
}

capture_docker() {
  local operation="$1"
  shift
  prepare_docker_capture "$operation"
  env -u DOCKER_AUTH_CONFIG DOCKER_CONFIG="$DOCKER_CONFIG" \
    docker "$@" >"$docker_stdout_file" 2>"$docker_stderr_file"
}

capture_docker_input() {
  local operation="$1" input="$2"
  shift 2
  prepare_docker_capture "$operation"
  printf '%s' "$input" | \
    env -u DOCKER_AUTH_CONFIG DOCKER_CONFIG="$DOCKER_CONFIG" \
      docker "$@" >"$docker_stdout_file" 2>"$docker_stderr_file"
}

discard_docker_capture() {
  [[ -z "$docker_stdout_file" ]] || rm -f -- "$docker_stdout_file"
  [[ -z "$docker_stderr_file" ]] || rm -f -- "$docker_stderr_file"
  docker_stdout_file=""
  docker_stderr_file=""
}

file_equals_line() {
  local file="$1" expected="$2"
  printf '%s' "$expected" | cmp -s - "$file" \
    || printf '%s\n' "$expected" | cmp -s - "$file" \
    || printf '%s\r\n' "$expected" | cmp -s - "$file"
}

file_is_empty_or_empty_array() {
  local file="$1" contents
  [[ ! -s "$file" ]] && return 0
  contents="$(cat "$file")"
  [[ "$contents" =~ ^[[:space:]]*\[\][[:space:]]*$ ]]
}

docker_missing_ref_output_is_exact() {
  local ref="$1"
  file_is_empty_or_empty_array "$docker_stdout_file" || return 1
  file_equals_line "$docker_stderr_file" "Error: No such image: $ref" \
    || file_equals_line "$docker_stderr_file" \
      "Error response from daemon: No such image: $ref" \
    || file_equals_line "$docker_stderr_file" "No such image: $ref" \
    || file_equals_line "$docker_stderr_file" "Error: No such object: $ref" \
    || file_equals_line "$docker_stderr_file" \
      "Error response from daemon: No such object: $ref" \
    || file_equals_line "$docker_stderr_file" "No such object: $ref"
}

manifest_missing_output_is_exact() {
  local ref="$1"
  [[ ! -s "$docker_stdout_file" ]] || return 1
  file_equals_line "$docker_stderr_file" "manifest unknown" \
    || file_equals_line "$docker_stderr_file" "manifest unknown: manifest unknown" \
    || file_equals_line "$docker_stderr_file" "no such manifest: $ref"
}

write_retry_evidence() {
  local status="$1" evidence="$run_dir/retry-evidence"
  [[ "$status" =~ ^[A-Z0-9_]+$ ]] || return 1
  discard_docker_capture
  printf 'schema_version=1\nstatus=%s\nrevision=%s\nrun_key=%s\n' \
    "$status" "$revision" "$run_key" >"$evidence"
  chmod 600 "$evidence"
}

docker_fail() {
  write_retry_evidence "$1"
  die "$1"
}

docker_ref_exists() {
  local ref="$1" operation="$2"
  if capture_docker "$operation" image inspect "$ref"; then
    discard_docker_capture
    return 0
  fi
  if docker_missing_ref_output_is_exact "$ref"; then
    discard_docker_capture
    return 1
  fi
  discard_docker_capture
  return 2
}

cleanup_resources() {
  local preserve_retry_evidence="${1:-false}"
  local remote_tag="${repository}:sha-${GITHUB_SHA:-invalid}"
  local refs=() existing_refs=()
  local cleanup_failed=false ref_status
  cleanup_failure_status=""
  if [[ "$docker_started" == true ]]; then
    if [[ "$registry_session_started" == true && -n "$run_dir" \
      && -d "$run_dir/docker-config" && ! -L "$run_dir/docker-config" ]]; then
      if capture_docker cleanup-logout logout "$registry"; then
        discard_docker_capture
      else
        discard_docker_capture
        cleanup_failed=true
        cleanup_failure_status="CLEANUP_LOGOUT_FAILED"
      fi
      rm -f -- "$run_dir/registry-session"
      registry_session_started=false
    fi
    if [[ -n "$run_dir" && -e "$run_dir/docker-config" ]]; then
      if [[ -d "$run_dir/docker-config" && ! -L "$run_dir/docker-config" ]]; then
        if ! rm -rf -- "$run_dir/docker-config" >/dev/null 2>&1; then
          cleanup_failed=true
          [[ -n "$cleanup_failure_status" ]] \
            || cleanup_failure_status="CLEANUP_CONFIG_REMOVE_FAILED"
        fi
      else
        cleanup_failed=true
        [[ -n "$cleanup_failure_status" ]] || cleanup_failure_status="CLEANUP_CONFIG_INVALID"
      fi
    fi
    [[ -n "$local_image" ]] && refs+=("$local_image")
    refs+=("$remote_tag")
    [[ -n "$cleanup_digest" ]] && refs+=("$cleanup_digest")
    for ref in "${refs[@]}"; do
      if docker_ref_exists "$ref" "cleanup-inspect-${#existing_refs[@]}"; then
        existing_refs+=("$ref")
      else
        ref_status=$?
        if [[ "$ref_status" == 2 ]]; then
          cleanup_failed=true
          [[ -n "$cleanup_failure_status" ]] || cleanup_failure_status="CLEANUP_INSPECT_FAILED"
        fi
      fi
    done
    if ((${#existing_refs[@]} > 0)); then
      if capture_docker cleanup-remove image rm -f -- "${existing_refs[@]}"; then
        discard_docker_capture
      else
        discard_docker_capture
        cleanup_failed=true
        [[ -n "$cleanup_failure_status" ]] \
          || cleanup_failure_status="CLEANUP_IMAGE_REMOVE_FAILED"
      fi
    fi
  fi
  if [[ "$cleanup_failed" == true ]]; then
    write_retry_evidence "$cleanup_failure_status"
  fi
  if [[ "$cleanup_failed" == false && "$run_dir_owned" == true \
    && -n "$run_dir" && -d "$run_dir" && ! -L "$run_dir" ]]; then
    if [[ "$preserve_retry_evidence" != true || ! -e "$run_dir/retry-evidence" ]]; then
      rm -rf -- "$run_dir"
    fi
  fi
  [[ "$cleanup_failed" == false ]]
}
cleanup_on_exit() {
  if ! cleanup_resources true; then
    printf 'frontend image publish: %s\n' "$cleanup_failure_status" >&2
  fi
}
trap cleanup_on_exit EXIT

read_digest_evidence() {
  local evidence="$run_dir/$1" digest
  [[ -f "$evidence" && ! -L "$evidence" ]] || return 1
  [[ "$(canonical_path "$evidence")" == "$evidence" ]] || return 1
  [[ "$(stat_uid "$evidence")" == "$(id -u)" && "$(stat_mode "$evidence")" == 600 ]] \
    || return 1
  [[ "$(wc -l <"$evidence" | tr -d ' ')" == 1 ]] || return 1
  IFS= read -r digest <"$evidence" || return 1
  [[ "$digest" =~ ^${repository}@sha256:[0-9a-f]{64}$ ]] || return 1
  printf '%s\n' "$digest"
}

assert_workflow_identity() {
  [[ "${GITHUB_REPOSITORY:-}" == "a-stock/a-stock-frontend" ]] \
    || die "source repository invalid"
  [[ "${GITHUB_REF:-}" == "refs/heads/master" ]] || die "publication is master-only"
  case "${GITHUB_EVENT_NAME:-}" in
    push|workflow_dispatch) ;;
    *) die "publication event invalid" ;;
  esac
  [[ "${GITHUB_SHA:-}" =~ ^[0-9a-f]{40}$ ]] || die "invalid revision"
  [[ "${ASTOCK_CI_RUN_KEY:-}" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] \
    || die "invalid run key"
}

assert_workflow_identity
revision="$GITHUB_SHA"
run_key="$ASTOCK_CI_RUN_KEY"
runner_temp="${RUNNER_TEMP:-}"
run_dir="${runner_temp}/astock-frontend-${run_key}"

if [[ "${1:-}" == "--cleanup" ]]; then
  [[ "$registry" == "$expected_registry" && "$repository" == "$expected_repository" ]] \
    || die "GitLab registry identity invalid"
  local_image="${2:-}"
  [[ "$local_image" == "astock-frontend-ci:${revision}-${run_key}" ]] \
    || die "cleanup image identity invalid"
  assert_runner_paths "$runner_temp"
  if [[ ! -e "$run_dir" ]]; then
    umask 077
    mkdir -m 700 "$run_dir"
  else
    [[ -d "$run_dir" && ! -L "$run_dir" ]] || die "cleanup run directory invalid"
    [[ "$(canonical_path "$run_dir")" == "$run_dir" ]] || die "cleanup ancestry invalid"
    [[ "$(stat_uid "$run_dir")" == "$(id -u)" && "$(stat_mode "$run_dir")" == 700 ]] \
      || die "cleanup run directory ownership invalid"
  fi
  run_dir_owned=true
  if [[ -e "$run_dir/cleanup-repo-digest" ]]; then
    cleanup_digest="$(read_digest_evidence cleanup-repo-digest)" \
      || die "cleanup digest evidence invalid"
  else
    [[ ! -e "$run_dir/verified-repo-digest" ]] || die "cleanup digest evidence missing"
  fi
  if [[ -e "$run_dir/registry-session" ]]; then
    [[ -f "$run_dir/registry-session" && ! -L "$run_dir/registry-session" ]] \
      || die "registry session evidence invalid"
    [[ "$(stat_uid "$run_dir/registry-session")" == "$(id -u)" \
      && "$(stat_mode "$run_dir/registry-session")" == 600 ]] \
      || die "registry session evidence invalid"
    [[ "$(cat "$run_dir/registry-session")" == active ]] \
      || die "registry session evidence invalid"
    [[ -d "$run_dir/docker-config" && ! -L "$run_dir/docker-config" ]] \
      || die "Docker config evidence invalid"
    export DOCKER_CONFIG="$run_dir/docker-config"
    registry_session_started=true
  fi
  if [[ ! -e "$run_dir/docker-config" ]]; then
    mkdir -m 700 "$run_dir/docker-config"
  fi
  [[ -d "$run_dir/docker-config" && ! -L "$run_dir/docker-config" ]] \
    || die "Docker config evidence invalid"
  export DOCKER_CONFIG="$run_dir/docker-config"
  docker_started=true
  if ! cleanup_resources false; then
    failure_status="$cleanup_failure_status"
    trap - EXIT
    die "$failure_status"
  fi
  trap - EXIT
  exit 0
fi

output_file="${GITHUB_OUTPUT:-}"
local_image="${1:-}"
assert_runner_paths "$runner_temp" "$output_file"
[[ "$registry" == "$expected_registry" && "$repository" == "$expected_repository" ]] \
  || die "GitLab registry identity invalid"
[[ "$registry_username" =~ ^[A-Za-z0-9@._+-]{1,128}$ && -n "$registry_password" ]] \
  || die "GitLab registry credentials missing"
[[ "$local_image" == "astock-frontend-ci:${revision}-${run_key}" ]] \
  || die "local image identity invalid"
[[ ! -e "$run_dir" ]] || die "run directory already exists"

umask 077
mkdir -m 700 "$run_dir"
run_dir_owned=true
mkdir -m 700 "$run_dir/docker-config"
[[ ! -L "$run_dir" && ! -L "$run_dir/docker-config" ]] || die "run directory symlink invalid"
[[ "$(canonical_path "$run_dir")" == "$run_dir" ]] || die "run directory ancestry invalid"
[[ "$(stat_uid "$run_dir")" == "$(id -u)" && "$(stat_mode "$run_dir")" == 700 ]] \
  || die "run directory ownership invalid"
[[ "$(stat_uid "$run_dir/docker-config")" == "$(id -u)" \
  && "$(stat_mode "$run_dir/docker-config")" == 700 ]] \
  || die "Docker config ownership invalid"
export DOCKER_CONFIG="$run_dir/docker-config"

source_url="${source_base}/${revision}"
docker_started=true
if ! capture_docker local-identity image inspect \
  --format '{{.Os}}|{{.Architecture}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|{{index .Config.Labels "org.opencontainers.image.source"}}' \
  "$local_image"; then
  docker_fail "LOCAL_IMAGE_INSPECT_FAILED"
fi
local_identity="$(cat "$docker_stdout_file")"
discard_docker_capture
[[ "$local_identity" == "linux|amd64|$revision|$source_url" ]] \
  || docker_fail "LOCAL_IMAGE_METADATA_INVALID"
if ! capture_docker local-fingerprint image inspect --format '{{.Id}}' "$local_image"; then
  docker_fail "LOCAL_FINGERPRINT_INSPECT_FAILED"
fi
local_fingerprint="$(cat "$docker_stdout_file")"
discard_docker_capture
[[ "$local_fingerprint" =~ ^sha256:[0-9a-f]{64}$ ]] \
  || docker_fail "LOCAL_IMAGE_FINGERPRINT_INVALID"

printf 'active\n' >"$run_dir/registry-session"
chmod 600 "$run_dir/registry-session"
registry_session_started=true
if capture_docker_input registry-login "$registry_password" login "$registry" \
  --username "$registry_username" --password-stdin; then
  unset registry_password registry_username
  discard_docker_capture
else
  unset registry_password registry_username
  docker_fail "REGISTRY_LOGIN_FAILED"
fi

remote_tag="${repository}:sha-${revision}"
if capture_docker manifest-probe manifest inspect "$remote_tag"; then
  discard_docker_capture
  publish_state="existing"
else
  if ! manifest_missing_output_is_exact "$remote_tag"; then
    discard_docker_capture
    docker_fail "REMOTE_MANIFEST_PROBE_FAILED"
  fi
  discard_docker_capture
  if ! capture_docker image-tag tag "$local_image" "$remote_tag"; then
    docker_fail "IMAGE_TAG_FAILED"
  fi
  discard_docker_capture
  if ! capture_docker image-push push "$remote_tag"; then
    docker_fail "IMAGE_PUSH_FAILED"
  fi
  discard_docker_capture
  publish_state="published"
fi

# Pull the canonical tag even after a first publish, then bind verification to its immutable digest.
if ! capture_docker pull-tag pull "$remote_tag"; then
  docker_fail "IMAGE_TAG_PULL_FAILED"
fi
discard_docker_capture
if ! capture_docker tag-digests image inspect \
  --format '{{range .RepoDigests}}{{println .}}{{end}}' "$remote_tag"; then
  docker_fail "IMAGE_DIGEST_INSPECT_FAILED"
fi
repo_digest="$(
  while IFS= read -r candidate; do
    digest="${candidate#"$repository@sha256:"}"
    if [[ "$candidate" == "$repository@sha256:"* && "$digest" =~ ^[0-9a-f]{64}$ ]]; then
      printf '%s\n' "$candidate"
    fi
  done <"$docker_stdout_file" | head -n 1
)"
discard_docker_capture
[[ "$repo_digest" =~ ^${repository}@sha256:[0-9a-f]{64}$ ]] \
  || docker_fail "PUBLISHED_DIGEST_INVALID"
cleanup_digest="$repo_digest"
cleanup_evidence="$run_dir/cleanup-repo-digest"
printf '%s\n' "$cleanup_digest" >"$cleanup_evidence"
chmod 600 "$cleanup_evidence"
[[ "$(read_digest_evidence cleanup-repo-digest)" == "$cleanup_digest" ]] \
  || die "cleanup digest evidence invalid"
if ! capture_docker pull-digest pull "$repo_digest"; then
  docker_fail "IMAGE_DIGEST_PULL_FAILED"
fi
discard_docker_capture
if ! capture_docker remote-identity image inspect \
  --format '{{.Os}}|{{.Architecture}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|{{index .Config.Labels "org.opencontainers.image.source"}}' \
  "$repo_digest"; then
  docker_fail "REMOTE_IMAGE_INSPECT_FAILED"
fi
remote_identity="$(cat "$docker_stdout_file")"
discard_docker_capture
if ! capture_docker remote-fingerprint image inspect --format '{{.Id}}' "$repo_digest"; then
  docker_fail "REMOTE_FINGERPRINT_INSPECT_FAILED"
fi
remote_fingerprint="$(cat "$docker_stdout_file")"
discard_docker_capture
if ! capture_docker remote-digests image inspect \
  --format '{{range .RepoDigests}}{{println .}}{{end}}' "$repo_digest"; then
  docker_fail "REMOTE_DIGEST_INSPECT_FAILED"
fi
remote_digests="$(cat "$docker_stdout_file")"
discard_docker_capture
[[ "$remote_identity" == "$local_identity" ]] || docker_fail "PUBLISHED_IMAGE_METADATA_DRIFT"
[[ "$remote_fingerprint" == "$local_fingerprint" ]] || docker_fail "PUBLISHED_IMAGE_CONTENT_DRIFT"
grep -Fxq "$repo_digest" <<<"$remote_digests" \
  || docker_fail "PUBLISHED_DIGEST_IDENTITY_DRIFT"

digest_evidence="$run_dir/verified-repo-digest"
printf '%s\n' "$repo_digest" >"$digest_evidence"
chmod 600 "$digest_evidence"
verified_digest="$(read_digest_evidence verified-repo-digest)" \
  || die "verified digest evidence invalid"
[[ "$verified_digest" == "$repo_digest" ]] || die "verified digest evidence drift"

python3 ci/frontend_release_manifest.py \
  --revision "$revision" \
  --image "$repo_digest" \
  --output "$run_dir/frontend-release.json"
python3 ci/frontend_handoff_manifest.py \
  --release-manifest "$run_dir/frontend-release.json" \
  --revision "$revision" \
  --output "$run_dir/frontend-handoff.json"

{
  printf 'publish_state=%s\n' "$publish_state"
  printf 'image=%s\n' "$repo_digest"
  printf 'release_manifest=%s\n' "$run_dir/frontend-release.json"
  printf 'handoff_manifest=%s\n' "$run_dir/frontend-handoff.json"
} >>"$output_file"
trap - EXIT
printf 'publish_state=%s\nimage=%s\n' "$publish_state" "$repo_digest"
