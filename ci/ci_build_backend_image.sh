#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 RELEASE_SHA" >&2
  exit 2
fi

release_sha="$1"
expected_architecture="amd64"
expected_os="linux"
base_repository="registry.a-stock.cc/a-stock/a-stock-backend"
source_url="https://git.a-stock.cc/a-stock/a-stock-backend/commit/$release_sha"
debian_mirror="mirrors.aliyun.com"
expected_wheel_sha="6d57d5e86a526e33f85a12cbb9a4e078c56aa3de9c2057981771916968863810"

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

require_digest_image() {
  local selector_name="$1"
  local image_ref="$2"
  local repository

  if [[ ! "$image_ref" =~ ^[^[:space:]@]+@sha256:[0-9a-f]{64}$ ]]; then
    echo "$selector_name must be an explicit repo@sha256 digest" >&2
    return 2
  fi
  repository="${image_ref%@sha256:*}"
  if [[ "${repository##*/}" == *:* ]]; then
    echo "$selector_name must not combine a tag with a digest" >&2
    return 2
  fi
  if [[ "$repository" != "$base_repository" ]]; then
    echo "$selector_name must use the approved backend base repository" >&2
    return 2
  fi
}

python_image="${ASTOCK_CI_PYTHON_IMAGE:-}"
uv_image="${ASTOCK_CI_UV_IMAGE:-}"
uv_cache_dir="${ASTOCK_CI_BACKEND_UV_CACHE_DIR:-}"
uv_cache_manifest_sha="${ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256:-}"
require_digest_image ASTOCK_CI_PYTHON_IMAGE "$python_image"
require_digest_image ASTOCK_CI_UV_IMAGE "$uv_image"
if [[ "$uv_cache_dir" != /* ]]; then
  echo "ASTOCK_CI_BACKEND_UV_CACHE_DIR must be absolute" >&2
  exit 2
fi
if [[ ! "$uv_cache_manifest_sha" =~ ^[0-9a-f]{64}$ ]]; then
  echo "backend uv cache manifest SHA must be 64 lowercase hex characters" >&2
  exit 2
fi

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
wheel="$repo_root/third_party/mootdx/mootdx-0.11.7+astock.1-py3-none-any.whl"
if [[ ! -f "$wheel" || -L "$wheel" ]] ||
  [[ "$(sha256sum "$wheel" | awk '{print $1}')" != "$expected_wheel_sha" ]]; then
  echo "backend compatibility wheel checksum mismatch" >&2
  exit 4
fi
"$repo_root/ci/ci_verify_uv_cache.sh" \
  "$uv_cache_dir" \
  "$uv_cache_manifest_sha"

created_aliases=()
docker_config=""
cleanup_aliases() {
  local alias
  for alias in "${created_aliases[@]}"; do
    docker image rm "$alias" >/dev/null 2>&1 || true
  done
  if [[ -n "$docker_config" && -d "$docker_config" ]]; then
    find "$docker_config" -type f -exec chmod 0600 {} + 2>/dev/null || true
    find "$docker_config" -depth -delete
  fi
}
trap cleanup_aliases EXIT

prepare_local_base() {
  local selector_name="$1"
  local image_ref="$2"
  local alias_prefix="$3"
  local digest_hex="${image_ref##*@sha256:}"
  local architecture os
  local local_alias="astock-ci-base-${alias_prefix}:${digest_hex}-${resource_key}"

  if ! architecture="$(
    docker image inspect "$image_ref" --format '{{.Architecture}}'
  )" || ! os="$(docker image inspect "$image_ref" --format '{{.Os}}')"; then
    echo "$selector_name exact digest must be preloaded by the SRE runner" >&2
    return 4
  fi
  if [[ "$architecture" != "$expected_architecture" || "$os" != "$expected_os" ]]; then
    echo "$selector_name preloaded image platform mismatch" >&2
    return 5
  fi
  docker tag "$image_ref" "$local_alias"
  created_aliases+=("$local_alias")
  prepared_base="$local_alias"
}

prepared_base=""
prepare_local_base ASTOCK_CI_PYTHON_IMAGE "$python_image" python
python_build_image="$prepared_base"
prepare_local_base ASTOCK_CI_UV_IMAGE "$uv_image" uv
uv_build_image="$prepared_base"

# The SRE runner keeps its pull-only identity outside the job environment.
# Authenticate this job's buildx client only long enough to resolve the
# governed cross-project python-base digest, then shred the isolated config.
registry_username="${ASTOCK_ACR_PULL_USERNAME:-}"
registry_password_file="${ASTOCK_ACR_PULL_PASSWORD:-}"
if [[ ! "$registry_username" =~ ^[A-Za-z0-9@._+-]{1,128}$ ]]; then
  echo "ASTOCK_ACR_PULL_USERNAME must be a valid registry username" >&2
  exit 2
fi
if [[ ! -f "$registry_password_file" || -L "$registry_password_file" ]]; then
  echo "ASTOCK_ACR_PULL_PASSWORD must be a regular file variable" >&2
  exit 2
fi
IFS= read -r registry_password < "$registry_password_file" || true
if [[ -z "$registry_password" ]]; then
  echo "ASTOCK_ACR_PULL_PASSWORD file must not be empty" >&2
  exit 2
fi
docker_config="$(mktemp -d "${RUNNER_TEMP:-/tmp}/.backend-build-docker.XXXXXX")"
chmod 0700 "$docker_config"
registry_auth="$(
  printf '%s:%s' "$registry_username" "$registry_password" | base64 | tr -d '\n'
)"
printf '{"auths":{"registry.a-stock.cc":{"auth":"%s"}}}\n' \
  "$registry_auth" > "$docker_config/config.json"
chmod 0600 "$docker_config/config.json"
unset registry_auth registry_password registry_password_file registry_username
unset ASTOCK_ACR_PULL_USERNAME ASTOCK_ACR_PULL_PASSWORD
export DOCKER_CONFIG="$docker_config"
unset DOCKER_AUTH_CONFIG

cd "$repo_root"
docker buildx build \
  --platform "linux/$expected_architecture" \
  --load \
  --build-context "astock_uv_cache=$uv_cache_dir" \
  --target ci-test \
  --file docker/Dockerfile \
  --build-arg "PYTHON_IMAGE=$python_build_image" \
  --build-arg "UV_IMAGE=$uv_build_image" \
  --build-arg "DEBIAN_MIRROR=$debian_mirror" \
  --build-arg "ASTOCK_UV_OFFLINE=1" \
  --build-arg "ASTOCK_RELEASE_ID=$release_sha" \
  --build-arg "ASTOCK_SOURCE_URL=$source_url" \
  --tag "$local_image" \
  .

architecture="$(docker image inspect "$local_image" --format '{{.Architecture}}')"
os="$(docker image inspect "$local_image" --format '{{.Os}}')"
revision="$(
  docker image inspect "$local_image" \
    --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'
)"
source="$(
  docker image inspect "$local_image" \
    --format '{{index .Config.Labels "org.opencontainers.image.source"}}'
)"
if [[ "$architecture" != "$expected_architecture" || "$os" != "$expected_os" ]]; then
  echo "backend image platform mismatch after build" >&2
  exit 5
fi
if [[ "$revision" != "$release_sha" || "$source" != "$source_url" ]]; then
  echo "backend image OCI identity mismatch after build" >&2
  exit 5
fi

printf 'backend_image=%s\n' "$local_image"
printf 'backend_architecture=%s\n' "$architecture"
printf 'backend_os=%s\n' "$os"
printf 'backend_revision=%s\n' "$revision"
printf 'backend_source=%s\n' "$source"
