#!/usr/bin/env bash
set -euo pipefail

base_sha="${1:-}"
head_sha="${2:-}"
output_file="${GITHUB_OUTPUT:-}"

die() {
  printf 'frontend change selection: %s\n' "$1" >&2
  exit 1
}

[[ "$base_sha" =~ ^[0-9a-f]{40}$ ]] || die "invalid base SHA"
[[ "$head_sha" =~ ^[0-9a-f]{40}$ ]] || die "invalid head SHA"
git cat-file -e "${base_sha}^{commit}" 2>/dev/null || die "base commit missing"
git cat-file -e "${head_sha}^{commit}" 2>/dev/null || die "head commit missing"
git merge-base --is-ancestor "$base_sha" "$head_sha" 2>/dev/null \
  || die "base is not an ancestor of head"

changed=()
while IFS= read -r -d '' file; do
  changed[${#changed[@]}]="$file"
done < <(git diff --name-only -z "$base_sha" "$head_sha")
docs_only=true
frontend=false

for file in "${changed[@]}"; do
  case "$file" in
    docs/*|AGENTS.md|README.md|LICENSE|LICENSE.*|NOTICE)
      ;;
    *)
      docs_only=false
      frontend=true
      ;;
  esac
done

if ((${#changed[@]} == 0)); then
  docs_only=false
fi

emit() {
  printf '%s=%s\n' "$1" "$2"
  if [[ -n "$output_file" ]]; then
    printf '%s=%s\n' "$1" "$2" >>"$output_file"
  fi
}

emit "docs_only" "$docs_only"
emit "frontend" "$frontend"
emit "changed_count" "${#changed[@]}"
emit "source_sha" "$head_sha"
