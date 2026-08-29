#!/usr/bin/env bash
set -euo pipefail
set +x

if [[ $# -ne 5 ]]; then
  echo "usage: $0 RELEASE_SHA EVENT REF MANIFEST_ROOT MANIFEST_PATH" >&2
  exit 2
fi

release_sha="$1"
event_name="$2"
git_ref="$3"
manifest_root="$4"
manifest_path="$5"
expected_registry="registry.a-stock.cc"
expected_repository="$expected_registry/a-stock/a-stock-backend"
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
expected_architecture="amd64"
expected_os="linux"
release_ref="$repository:$release_sha"
source_url="https://git.a-stock.cc/a-stock/a-stock-backend/commit/$release_sha"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
manifest_tool="$repo_root/ci/backend_release_manifest.py"

if [[ ! "$release_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "release must be a full lowercase commit SHA" >&2
  exit 2
fi
resource_key="${ASTOCK_CI_RUN_KEY:-}"
if [[ ! "$resource_key" =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]]; then
  echo "ASTOCK_CI_RUN_KEY must be a lowercase run-unique resource key" >&2
  exit 2
fi
local_image="astock-ci-backend:$release_sha-$resource_key"
if [[ "$git_ref" != "refs/heads/master" ||
      ( "$event_name" != "push" && "$event_name" != "workflow_dispatch" ) ]]; then
  echo "backend image publishing is restricted to master" >&2
  exit 3
fi
if [[ "$registry" != "$expected_registry" ||
      "$repository" != "$expected_repository" ]]; then
  echo "GitLab registry identity is invalid" >&2
  exit 2
fi
if [[ ! "$registry_username" =~ ^[A-Za-z0-9@._+-]{1,128}$ ]]; then
  echo "GitLab registry username is missing or invalid" >&2
  exit 2
fi
if [[ -z "$registry_password" ]]; then
  echo "GitLab registry password is empty" >&2
  exit 2
fi
if [[ -z "${RUNNER_TEMP:-}" ]]; then
  echo "RUNNER_TEMP is required for backend release manifest output" >&2
  exit 2
fi
expected_manifest_root="$RUNNER_TEMP/a-stock-backend-release-$resource_key"
if [[ "$manifest_root" != "$expected_manifest_root" ]]; then
  echo "backend release manifest root does not match this run" >&2
  exit 2
fi
python3 "$manifest_tool" check-target \
  "$manifest_root" "$manifest_path" >/dev/null

verify_image_identity() {
  local image="$1"
  local architecture os revision source

  architecture="$(docker_isolated image inspect "$image" --format '{{.Architecture}}')"
  os="$(docker_isolated image inspect "$image" --format '{{.Os}}')"
  revision="$(
    docker_isolated image inspect "$image" \
      --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'
  )"
  source="$(
    docker_isolated image inspect "$image" \
      --format '{{index .Config.Labels "org.opencontainers.image.source"}}'
  )"
  if [[ "$architecture" != "$expected_architecture" || "$os" != "$expected_os" ]]; then
    echo "backend image platform mismatch" >&2
    return 5
  fi
  if [[ "$revision" != "$release_sha" || "$source" != "$source_url" ]]; then
    echo "backend image OCI identity mismatch" >&2
    return 5
  fi
}

content_fingerprint_for() {
  local image="$1"
  local payload

  payload="$(
    docker_isolated image inspect "$image" \
      --format '{{json .Architecture}}|{{json .Os}}|{{json .Config}}|{{json .RootFS}}'
  )"
  printf '%s' "$payload" |
    python3 -c \
      'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'
}

repo_digest_for() {
  local image="$1"
  local candidate digest

  while IFS= read -r candidate; do
    [[ -n "$candidate" ]] || continue
    if [[ "${candidate%@sha256:*}" != "$repository" ]]; then
      continue
    fi
    digest="${candidate##*@sha256:}"
    if [[ "$digest" =~ ^[0-9a-f]{64}$ ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done < <(
    docker_isolated image inspect "$image" \
      --format '{{range .RepoDigests}}{{println .}}{{end}}'
  )
  return 1
}

unset DOCKER_CONFIG
docker_config="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/.docker-gitlab-ci.XXXXXX")"
chmod 0700 "$docker_config"
manifest_probe_error="$docker_config/manifest-inspect.error"
owned_refs=()

docker_isolated() {
  env -u DOCKER_AUTH_CONFIG DOCKER_CONFIG="$docker_config" docker "$@"
}

cleanup() {
  local ref
  for ref in "${owned_refs[@]}"; do
    docker_isolated image rm "$ref" >/dev/null || true
  done
  if [[ -n "${docker_config:-}" && -d "$docker_config" ]]; then
    docker_isolated logout "$registry" >/dev/null || true
    rm -rf -- "$docker_config"
  fi
}
trap cleanup EXIT

verify_image_identity "$local_image"
local_content_fingerprint="$(content_fingerprint_for "$local_image")"

if ! printf '%s' "$registry_password" |
  docker_isolated login "$registry" \
    --username "$registry_username" --password-stdin >/dev/null; then
  echo "GitLab registry login failed" >&2
  exit 6
fi
unset registry_password registry_username

pull_with_bounded_retry() {
  local reference="$1"
  local delay
  local -a retry_delays=(0 1 2 4 8)

  for delay in "${retry_delays[@]}"; do
    if (( delay > 0 )); then
      sleep "$delay"
    fi
    if docker_isolated pull \
      --quiet --platform "linux/$expected_architecture" "$reference" \
      >/dev/null; then
      return 0
    fi
  done
  return 1
}

: >"$manifest_probe_error"
chmod 0600 "$manifest_probe_error"
remote_exists=false
if docker_isolated manifest inspect "$release_ref" \
  >/dev/null 2>"$manifest_probe_error"; then
  remote_exists=true
elif grep -Eiq \
  'manifest unknown|no such manifest|requested manifest[^[:cntrl:]]*not found' \
  "$manifest_probe_error"; then
  remote_exists=false
else
  echo "backend release tag lookup failed" >&2
  exit 6
fi
rm -f "$manifest_probe_error"

if [[ "$remote_exists" != "true" ]]; then
  docker_isolated tag "$local_image" "$release_ref"
  owned_refs+=("$release_ref")
  printf 'backend_push_target=%s\n' "$release_ref"
  printf 'backend_ci_registry_image=%s\n' "$repository"
  if ! docker_isolated push --quiet "$release_ref" \
    >/dev/null; then
    echo "backend image push failed" >&2
    exit 6
  fi
fi

docker_isolated image rm "$release_ref" >/dev/null || true
if ! pull_with_bounded_retry "$release_ref"; then
  echo "backend canonical release tag pull failed" >&2
  exit 6
fi
owned_refs+=("$release_ref")
repo_digest="$(repo_digest_for "$release_ref")" || {
  echo "backend repository digest unavailable" >&2
  exit 4
}

docker_isolated image rm "$release_ref" >/dev/null || true
if ! pull_with_bounded_retry "$repo_digest"; then
  echo "backend digest re-pull failed" >&2
  exit 6
fi
owned_refs+=("$repo_digest")
if ! docker_isolated image inspect "$repo_digest" \
  --format '{{range .RepoDigests}}{{println .}}{{end}}' |
  grep -Fqx -- "$repo_digest"; then
  echo "backend digest mismatch after re-pull" >&2
  exit 4
fi
verify_image_identity "$repo_digest"
remote_content_fingerprint="$(content_fingerprint_for "$repo_digest")"
if [[ "$remote_content_fingerprint" != "$local_content_fingerprint" ]]; then
  echo "backend content fingerprint conflicts with immutable release tag" >&2
  exit 4
fi

python3 "$manifest_tool" write \
  "$repo_digest" "$release_sha" \
  "$manifest_root" "$manifest_path" >/dev/null

printf 'backend_digest=%s\n' "$repo_digest"
printf 'backend_architecture=%s\n' "$expected_architecture"
printf 'backend_revision=%s\n' "$release_sha"
