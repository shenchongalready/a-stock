#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 CACHE_DIR MANIFEST_SHA256" >&2
  exit 2
fi

cache_dir="$1"
expected_manifest_sha="$2"
manifest="$cache_dir/MANIFEST.sha256"
symlink_manifest="$cache_dir/SYMLINKS.txt"

if [[ "$cache_dir" != /* ]] \
  || [[ ! -d "$cache_dir" ]] \
  || [[ -L "$cache_dir" ]] \
  || [[ ! -f "$manifest" ]] \
  || [[ -L "$manifest" ]] \
  || [[ ! -f "$symlink_manifest" ]] \
  || [[ -L "$symlink_manifest" ]]; then
  echo "backend uv cache must be an absolute existing cache with manifests" >&2
  exit 2
fi
if [[ ! "$expected_manifest_sha" =~ ^[0-9a-f]{64}$ ]]; then
  echo "backend uv cache manifest SHA must be 64 lowercase hex characters" >&2
  exit 2
fi

actual_manifest_sha="$(sha256sum "$manifest" | awk '{print $1}')"
if [[ "$actual_manifest_sha" != "$expected_manifest_sha" ]]; then
  echo "backend uv cache manifest checksum mismatch" >&2
  exit 4
fi
if find "$cache_dir" \
  -mindepth 1 \
  -maxdepth 1 \
  \( -name '.tmp*' -o -name '.lock' \) \
  -print -quit | grep -q .; then
  echo "backend uv cache contains transient build state" >&2
  exit 4
fi

verification_dir="$(mktemp -d)"
cleanup_verification() {
  rm -rf "$verification_dir"
}
trap cleanup_verification EXIT

(
  cd "$cache_dir"
  {
    find ./archive-v0 -type f -print
    printf '%s\n' "./SYMLINKS.txt"
  } | LC_ALL=C sort >"$verification_dir/actual-files.txt"
  cut -c67- MANIFEST.sha256 \
    | LC_ALL=C sort >"$verification_dir/manifest-files.txt"
  if ! cmp -s \
    "$verification_dir/actual-files.txt" \
    "$verification_dir/manifest-files.txt"; then
    echo "backend uv cache regular-file inventory mismatch" >&2
    exit 4
  fi

  while IFS= read -r link; do
    target="$(readlink "$link")"
    case "$target" in
      /opt/a-stock-uv-cache/archive-v0/*) ;;
      *)
        echo "backend uv cache contains an unexpected symlink target" >&2
        exit 4
        ;;
    esac
    printf '%s\t%s\n' "$link" "$target"
  done < <(find . -type l -print | LC_ALL=C sort) \
    >"$verification_dir/actual-symlinks.txt"
  if ! cmp -s SYMLINKS.txt "$verification_dir/actual-symlinks.txt"; then
    echo "backend uv cache symlink inventory mismatch" >&2
    exit 4
  fi

  sha256sum --check --strict --quiet MANIFEST.sha256
)

printf 'backend_uv_cache=PASS\n'
printf 'backend_uv_cache_manifest_sha256=%s\n' "$actual_manifest_sha"
