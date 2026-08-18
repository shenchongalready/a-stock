#!/usr/bin/env bash
set -euo pipefail

output_file="${GITHUB_OUTPUT:-}"
impact="docs"
changed_count=0

die() {
  printf 'frontend impact selection: %s\n' "$1" >&2
  exit 1
}

require_commit() {
  local name="$1"
  local sha="$2"
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || die "invalid ${name} SHA"
  git cat-file -e "${sha}^{commit}" 2>/dev/null || die "${name} commit missing"
}

emit() {
  printf '%s=%s\n' "$1" "$2"
  if [[ -n "$output_file" ]]; then
    printf '%s=%s\n' "$1" "$2" >>"$output_file"
  fi
}

raise_impact() {
  local file="$1"
  local candidate
  case "$file" in
    docs/CODE-STANDARDS.md|AGENTS.md|README.md|agents/*|\
      .gitea/issue_template/*|.gitea/pull_request_template.md)
      candidate="governance"
      ;;
    docs/*|LICENSE|NOTICE)
      candidate="docs"
      ;;
    *)
      candidate="application"
      ;;
  esac
  if [[ "$candidate" == "application" || "$impact" == "application" ]]; then
    impact="application"
  elif [[ "$candidate" == "governance" ]]; then
    impact="governance"
  fi
}

record_path() {
  changed_count=$((changed_count + 1))
  raise_impact "$1"
}

validate_path() {
  local file="$1"

  if [[ -z "$file" || "$file" == /* || "$file" == "." || "$file" == ".." ||
        "$file" == ../* || "$file" == */../* || "$file" == */.. ||
        "$file" =~ [[:cntrl:]] ]]; then
    die "diff contains an unsafe path"
  fi
}

if [[ "${1:-}" == "--workflow-dispatch" ]]; then
  [[ $# == 2 ]] || die "workflow dispatch arguments invalid"
  head_sha="$2"
  require_commit "head" "$head_sha"
  emit "impact" "application"
  emit "changed_count" "0"
  emit "base_sha" "$head_sha"
  emit "source_sha" "$head_sha"
  exit 0
fi

[[ $# == 2 ]] || die "expected base and head SHA"
base_sha="$1"
head_sha="$2"
require_commit "base" "$base_sha"
require_commit "head" "$head_sha"
git merge-base --is-ancestor "$base_sha" "$head_sha" 2>/dev/null \
  || die "base is not an ancestor of head"

diff_file="$(mktemp "${TMPDIR:-/tmp}/astock-frontend-impact.XXXXXX")" \
  || die "temporary file creation failed"
trap 'rm -f "$diff_file"' EXIT
chmod 600 "$diff_file"
if ! git diff --name-status -z --find-renames --find-copies-harder \
  "$base_sha" "$head_sha" >"$diff_file"; then
  die "Git diff query failed"
fi

while IFS= read -r -d '' status <&3; do
  case "$status" in
    A|M|D|U|X|B)
      IFS= read -r -d '' file <&3 || die "diff entry truncated"
      validate_path "$file"
      record_path "$file"
      ;;
    T)
      IFS= read -r -d '' file <&3 || die "type-change entry truncated"
      validate_path "$file"
      changed_count=$((changed_count + 1))
      impact="application"
      ;;
    R[0-9]*|C[0-9]*)
      [[ "$status" =~ ^[RC][0-9]{1,3}$ ]] \
        || die "unsupported rename/copy status"
      IFS= read -r -d '' old_file <&3 || die "rename source missing"
      IFS= read -r -d '' new_file <&3 || die "rename target missing"
      validate_path "$old_file"
      validate_path "$new_file"
      record_path "$old_file"
      record_path "$new_file"
      ;;
    *)
      die "unsupported Git diff status"
      ;;
  esac
done 3<"$diff_file"

((changed_count > 0)) || die "empty change range"
emit "impact" "$impact"
emit "changed_count" "$changed_count"
emit "base_sha" "$base_sha"
emit "source_sha" "$head_sha"
