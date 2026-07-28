#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 RELEASE_SHA" >&2
  exit 2
fi

release_sha="$1"
expected_architecture="amd64"
expected_wheel_sha="6d57d5e86a526e33f85a12cbb9a4e078c56aa3de9c2057981771916968863810"
resource_key="${ASTOCK_CI_RUN_KEY:-}"
if [[ ! "$resource_key" =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]]; then
  echo "ASTOCK_CI_RUN_KEY must be a lowercase run-unique resource key" >&2
  exit 2
fi
local_image="astock-ci-backend:$release_sha-$resource_key"
container_name="astock-ci-backend-gate-$release_sha-$resource_key"
cache_volume="${ASTOCK_CI_BACKEND_UV_CACHE_VOLUME:-}"
cache_manifest_sha="${ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256:-}"
gate_cache_volume="astock-ci-backend-gate-cache-$release_sha-$resource_key"
gate_source_volume="astock-ci-backend-gate-source-$release_sha-$resource_key"

if [[ ! "$release_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "release must be a full lowercase commit SHA" >&2
  exit 2
fi
if [[ "$cache_volume" != "astock-ci-uv-cache" ]]; then
  echo "ASTOCK_CI_BACKEND_UV_CACHE_VOLUME must be astock-ci-uv-cache" >&2
  exit 2
fi
if [[ ! "$cache_manifest_sha" =~ ^[0-9a-f]{64}$ ]]; then
  echo "backend uv cache manifest SHA must be 64 lowercase hex characters" >&2
  exit 2
fi

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for required_path in \
  pyproject.toml \
  uv.lock \
  scripts/export_backend_resolved_versions.py \
  third_party/mootdx/mootdx-0.11.7+astock.1-py3-none-any.whl
do
  if [[ ! -f "$repo_root/$required_path" ]]; then
    echo "backend locked gate input is missing: $required_path" >&2
    exit 2
  fi
done
wheel="$repo_root/third_party/mootdx/mootdx-0.11.7+astock.1-py3-none-any.whl"
if [[ "$(sha256sum "$wheel" | awk '{print $1}')" != "$expected_wheel_sha" ]]; then
  echo "backend compatibility wheel checksum mismatch" >&2
  exit 4
fi

architecture="$(
  docker image inspect "$local_image" --format '{{.Architecture}}'
)"
revision="$(
  docker image inspect "$local_image" \
    --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'
)"
if [[ "$architecture" != "$expected_architecture" ]]; then
  echo "backend gate image architecture mismatch" >&2
  exit 5
fi
if [[ "$revision" != "$release_sha" ]]; then
  echo "backend gate image revision mismatch" >&2
  exit 5
fi
if docker container inspect "$container_name" >/dev/null 2>&1; then
  echo "stale backend gate container exists" >&2
  exit 6
fi
if ! docker volume inspect "$cache_volume" >/dev/null 2>&1; then
  echo "shared backend uv cache volume is missing" >&2
  exit 6
fi
if docker volume inspect "$gate_cache_volume" >/dev/null 2>&1; then
  echo "stale backend gate cache volume exists" >&2
  exit 6
fi
if docker volume inspect "$gate_source_volume" >/dev/null 2>&1; then
  echo "stale backend gate source volume exists" >&2
  exit 6
fi

cleanup_gate_state() {
  docker container rm --force "$container_name" >/dev/null 2>&1 || true
  docker volume rm --force "$gate_cache_volume" >/dev/null 2>&1 || true
  docker volume rm --force "$gate_source_volume" >/dev/null 2>&1 || true
}
trap cleanup_gate_state EXIT

docker volume create "$gate_cache_volume" >/dev/null
docker volume create "$gate_source_volume" >/dev/null

docker create \
  --init \
  --name "$container_name" \
  --platform "linux/$expected_architecture" \
  --cap-drop ALL \
  --security-opt no-new-privileges:true \
  --network none \
  --tmpfs /tmp:rw,nosuid,nodev,exec,size=4g \
  --env HOME=/tmp/a-stock-ci-home \
  --env UV_CACHE_DIR=/opt/a-stock-uv-cache \
  --env UV_PROJECT_ENVIRONMENT=/tmp/a-stock-ci-venv \
  --env UV_OFFLINE=1 \
  --env UV_LINK_MODE=copy \
  --env "ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256=$cache_manifest_sha" \
  --mount \
    "type=volume,src=$gate_cache_volume,dst=/opt/a-stock-uv-cache" \
  --mount "type=volume,src=$gate_source_volume,dst=/workspace" \
  --workdir /workspace \
  --entrypoint bash \
  "$local_image" \
  -euo pipefail -c '
    test "$(uname -s)" = "Linux"
    test "$(uname -m)" = "x86_64"
    test "$(python -c "import sys; print(\".\".join(map(str, sys.version_info[:2])))")" = "3.11"
    uv_version="$(uv --version)"
    if [[ "$uv_version" != "uv 0.11.16" \
      && "$uv_version" != "uv 0.11.16 "* ]]; then
      echo "backend gate uv version mismatch" >&2
      exit 2
    fi
    mkdir -p "$HOME" "$UV_CACHE_DIR"
    ci/ci_verify_uv_cache.sh \
      "$UV_CACHE_DIR" \
      "$ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256"
    uv lock --check
    uv sync --locked --no-editable \
      --extra ai \
      --extra data \
      --extra infra \
      --extra opt \
      --extra test
    export VIRTUAL_ENV="$UV_PROJECT_ENVIRONMENT"
    export PATH="$VIRTUAL_ENV/bin:$PATH"
    uv pip check
    python scripts/export_backend_resolved_versions.py \
      --profile ci \
      --output /tmp/backend-resolved-versions.json
    python -m pytest -m unit -q -p no:cacheprovider
  ' >/dev/null

docker cp "$repo_root/." "$container_name:/workspace"
docker run \
  --rm \
  --pull never \
  --platform "linux/$expected_architecture" \
  --user root \
  --cap-drop ALL \
  --cap-add CHOWN \
  --security-opt no-new-privileges:true \
  --network none \
  --mount "type=volume,src=$cache_volume,dst=/seed,readonly" \
  --mount \
    "type=volume,src=$gate_cache_volume,dst=/opt/a-stock-uv-cache" \
  --mount "type=volume,src=$gate_source_volume,dst=/workspace" \
  --entrypoint sh \
  "$local_image" \
  -euc '
    cp -a /seed/. /opt/a-stock-uv-cache/
    chown -R 10001:10001 /opt/a-stock-uv-cache /workspace
  '
docker start "$container_name" >/dev/null
docker logs --follow "$container_name"
gate_status="$(docker wait "$container_name")"
if [[ ! "$gate_status" =~ ^[0-9]+$ ]] || (( gate_status != 0 )); then
  echo "backend locked gate container failed with status $gate_status" >&2
  exit 7
fi

printf 'backend_locked_gate=PASS\n'
printf 'backend_gate_architecture=%s\n' "$architecture"
printf 'backend_gate_revision=%s\n' "$revision"
