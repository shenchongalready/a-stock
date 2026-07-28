#!/usr/bin/env bash
set -euo pipefail

readonly node_image="crpi-m2vxznzfd8t47jx5-vpc.cn-hangzhou.personal.cr.aliyuncs.com/a_stock/astockcc_web@sha256:bebb136d00598e6b11c09fb24277f48dce36d6f7511c43e89d929f9e206fa71c"
readonly caddy_image="crpi-m2vxznzfd8t47jx5-vpc.cn-hangzhou.personal.cr.aliyuncs.com/a_stock/astockcc_web@sha256:c02101f3513885d1f1980f73fdbe1b00ba47d4f19bd8883c44f5864eff5d704c"
readonly source_base="https://git.a-stock.cc/a-stock/a-stock-frontend/commit"

die() {
  printf 'frontend image build: %s\n' "$1" >&2
  exit 1
}

revision="${1:-${GITHUB_SHA:-}}"
run_key="${ASTOCK_CI_RUN_KEY:-}"
[[ "$revision" =~ ^[0-9a-f]{40}$ ]] || die "invalid revision"
[[ "$run_key" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] || die "invalid run key"

repo_root="$(git rev-parse --show-toplevel 2>/dev/null)" || die "source repository missing"
[[ "$(pwd -P)" == "$(cd "$repo_root" && pwd -P)" ]] || die "source checkout root invalid"
origin="$(git config --get remote.origin.url 2>/dev/null)" || die "source origin missing"
case "$origin" in
  ssh://git@git.a-stock.cc:2222/a-stock/a-stock-frontend.git|\
  ssh://git@git.a-stock.cc:2222/a-stock/a-stock-frontend|\
  git@git.a-stock.cc:a-stock/a-stock-frontend.git|\
  git@git.a-stock.cc:a-stock/a-stock-frontend|\
  https://git.a-stock.cc/a-stock/a-stock-frontend.git|\
  https://git.a-stock.cc/a-stock/a-stock-frontend)
    ;;
  *)
    die "source origin invalid"
    ;;
esac
[[ "$(git rev-parse HEAD 2>/dev/null)" == "$revision" ]] || die "source revision drift"
git diff --quiet --ignore-submodules -- || die "tracked source worktree dirty"
git diff --cached --quiet --ignore-submodules -- || die "tracked source index dirty"
untracked_dir=""
cleanup_untracked_query() {
  if [[ -n "$untracked_dir" && -d "$untracked_dir" && ! -L "$untracked_dir" ]]; then
    rm -rf -- "$untracked_dir"
  fi
}
trap cleanup_untracked_query EXIT
untracked_dir="$(mktemp -d "${TMPDIR:-/tmp}/astock-frontend-untracked.XXXXXX")" \
  || die "untracked source query setup failed"
chmod 700 "$untracked_dir"
untracked_file="$untracked_dir/paths"
(umask 077 && : >"$untracked_file")
[[ -f "$untracked_file" && ! -L "$untracked_file" ]] \
  || die "untracked source query setup failed"
if ! git ls-files --others --exclude-standard -z >"$untracked_file"; then
  die "untracked source query failed"
fi
untracked=()
while IFS= read -r -d '' path; do
  untracked+=("$path")
done <"$untracked_file"
if ((${#untracked[@]} > 0)); then
  printf 'frontend image build: untracked source input present (count=%d)\n' \
    "${#untracked[@]}" >&2
  for path in "${untracked[@]:0:20}"; do
    if [[ "$path" =~ ^[A-Za-z0-9_./@+-]+$ ]]; then
      printf 'frontend image build: untracked path=%s\n' "$path" >&2
    else
      printf 'frontend image build: untracked path=<unsafe-name>\n' >&2
    fi
  done
  exit 1
fi
cleanup_untracked_query
trap - EXIT

assert_base_image() {
  local image="$1" identity
  identity="$(docker image inspect --format '{{.Os}}/{{.Architecture}} {{join .RepoDigests " "}}' "$image" 2>/dev/null)" \
    || die "required base image missing"
  [[ "$identity" == linux/amd64\ * ]] || die "base image architecture drift"
  [[ " $identity " == *" $image "* ]] || die "base image digest identity drift"
}

assert_base_image "$node_image"
assert_base_image "$caddy_image"

local_tag="astock-frontend-ci:${revision}-${run_key}"
source_url="${source_base}/${revision}"
docker buildx build \
  --platform linux/amd64 \
  --load \
  --tag "$local_tag" \
  --build-arg "NODE_IMAGE=$node_image" \
  --build-arg "CADDY_IMAGE=$caddy_image" \
  --build-arg "NPM_VERSION=11.16.0" \
  --build-arg "ASTOCK_RELEASE_ID=$revision" \
  --build-arg "ASTOCK_SOURCE_URL=$source_url" \
  .

identity="$(docker image inspect --format '{{.Os}}|{{.Architecture}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|{{index .Config.Labels "org.opencontainers.image.source"}}' "$local_tag")"
[[ "$identity" == "linux|amd64|$revision|$source_url" ]] || die "built image identity drift"
printf 'local_image=%s\nrevision=%s\nsource=%s\narchitecture=amd64\n' "$local_tag" "$revision" "$source_url"
