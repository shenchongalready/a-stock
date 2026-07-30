#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 4 ]]; then
  echo "usage: $0 EVENT BASE_SHA HEAD_SHA OUTPUT_FILE" >&2
  exit 2
fi

event_name="$1"
base_sha="$2"
head_sha="$3"
output_file="$4"

emit_impact() {
  local impact="$1"

  printf 'impact=%s\n' "$impact" >>"$output_file"
  printf 'backend_impact=%s\n' "$impact"
}

if [[ "$event_name" == "workflow_dispatch" ]]; then
  emit_impact application
  exit 0
fi
if [[ "$event_name" != "pull_request" && "$event_name" != "push" ]]; then
  echo "unsupported backend CI event" >&2
  exit 2
fi
if [[ ! "$head_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "backend CI head must be a full lowercase commit SHA" >&2
  exit 2
fi
if [[ ! "$base_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "backend CI base must be a full lowercase commit SHA" >&2
  exit 2
fi
git cat-file -e "$head_sha^{commit}" 2>/dev/null || {
  echo "backend CI head commit is unavailable" >&2
  exit 2
}
git cat-file -e "$base_sha^{commit}" 2>/dev/null || {
  echo "backend CI base commit is unavailable" >&2
  exit 2
}
git merge-base --is-ancestor "$base_sha" "$head_sha" 2>/dev/null || {
  echo "backend CI base is not an ancestor of head" >&2
  exit 2
}

diff_file="$(mktemp "${TMPDIR:-/tmp}/a-stock-backend-impact.XXXXXX")"
trap 'rm -f -- "$diff_file"' EXIT
if ! git diff --name-status -z --find-renames --find-copies-harder \
  "$base_sha" "$head_sha" -- >"$diff_file"; then
  echo "backend CI diff query failed" >&2
  exit 2
fi

path_rank() {
  local path="$1"

  case "$path" in
    docs/CONTRACT-FINAL.md|docs/*[Hh][Aa][Nn][Dd][Oo][Ff][Ff]*)
      printf '3\n'
      ;;
    AGENTS.md|agents/*|README.md|.gitea/issue_template/*.md|\
      .gitea/issue_template/*.yml|.gitea/issue_template/*.yaml|\
      .gitea/pull_request_template.md|docs/CODE-STANDARDS.md|\
      scripts/check_repository_policy.py|tests/unit/test_repository_policy.py)
      printf '2\n'
      ;;
    docs/*|LICENSE|LICENSE.*|NOTICE)
      printf '1\n'
      ;;
    *)
      # This repository is backend-only. Unknown paths and every CI/build
      # control surface are application impact by default.
      printf '3\n'
      ;;
  esac
}

deleted_path_rank() {
  local path="$1"

  case "$path" in
    docs/FE-HANDOFF-026-contract-snapshot.md|\
      docs/FRONTEND_BACKEND_HANDOFF.md)
      # These two retired compatibility documents cross only the governance
      # boundary when their exact tracked paths are deleted. Every other
      # status continues through path_rank() and remains application impact.
      printf '2\n'
      ;;
    *)
      path_rank "$path"
      ;;
  esac
}

validate_path() {
  local path="$1"

  if [[ -z "$path" || "$path" == /* || "$path" == "." || "$path" == ".." ||
        "$path" == ../* || "$path" == */../* || "$path" == */.. ||
        "$path" =~ [[:cntrl:]] ]]; then
    echo "backend CI diff contains an unsafe path" >&2
    exit 2
  fi
}

highest_rank=0
changed_count=0
exec 3<"$diff_file"
while IFS= read -r -d '' status <&3; do
  case "$status" in
    A|M)
      if ! IFS= read -r -d '' path <&3; then
        echo "backend CI diff record is incomplete" >&2
        exit 2
      fi
      validate_path "$path"
      rank="$(path_rank "$path")"
      (( rank > highest_rank )) && highest_rank="$rank"
      changed_count=$((changed_count + 1))
      ;;
    D)
      if ! IFS= read -r -d '' path <&3; then
        echo "backend CI diff record is incomplete" >&2
        exit 2
      fi
      validate_path "$path"
      rank="$(deleted_path_rank "$path")"
      (( rank > highest_rank )) && highest_rank="$rank"
      changed_count=$((changed_count + 1))
      ;;
    T)
      if ! IFS= read -r -d '' path <&3; then
        echo "backend CI type-change record is incomplete" >&2
        exit 2
      fi
      validate_path "$path"
      # A live file-type change can replace reviewed source or governance
      # content with a symlink or another non-regular object. It must always
      # cross the full application trust boundary, regardless of its path.
      highest_rank=3
      changed_count=$((changed_count + 1))
      ;;
    R*|C*)
      if [[ ! "$status" =~ ^[RC][0-9]{1,3}$ ]]; then
        echo "backend CI diff contains an unsupported rename/copy status" >&2
        exit 2
      fi
      if ! IFS= read -r -d '' old_path <&3 ||
        ! IFS= read -r -d '' new_path <&3; then
        echo "backend CI rename/copy record is incomplete" >&2
        exit 2
      fi
      validate_path "$old_path"
      validate_path "$new_path"
      old_rank="$(path_rank "$old_path")"
      new_rank="$(path_rank "$new_path")"
      (( old_rank > highest_rank )) && highest_rank="$old_rank"
      (( new_rank > highest_rank )) && highest_rank="$new_rank"
      changed_count=$((changed_count + 2))
      ;;
    *)
      echo "backend CI diff contains an unsupported status" >&2
      exit 2
      ;;
  esac
done
exec 3<&-

if [[ "$changed_count" -eq 0 ]]; then
  echo "backend CI diff range is empty" >&2
  exit 2
fi

case "$highest_rank" in
  1) emit_impact docs ;;
  2) emit_impact governance ;;
  3) emit_impact application ;;
  *)
    echo "backend CI impact classification failed" >&2
    exit 2
    ;;
esac
