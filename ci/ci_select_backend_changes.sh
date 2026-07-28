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

emit_selection() {
  local backend="$1"
  local docs_only="$2"

  {
    printf 'backend=%s\n' "$backend"
    printf 'docs_only=%s\n' "$docs_only"
  } >>"$output_file"
  printf 'backend_selection=backend:%s,docs_only:%s\n' \
    "$backend" "$docs_only"
}

if [[ "$event_name" == "workflow_dispatch" ]]; then
  emit_selection true false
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
git cat-file -e "$head_sha^{commit}" 2>/dev/null || {
  echo "backend CI head commit is unavailable" >&2
  exit 2
}

if [[ "$event_name" == "push" && "$base_sha" =~ ^0{40}$ ]]; then
  if base_sha="$(git rev-parse "$head_sha^" 2>/dev/null)"; then
    :
  else
    base_sha="$(git hash-object -t tree /dev/null)"
  fi
fi
if [[ ! "$base_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "backend CI base must be a full lowercase commit SHA" >&2
  exit 2
fi
git cat-file -e "$base_sha^{commit}" 2>/dev/null ||
  git cat-file -e "$base_sha^{tree}" 2>/dev/null || {
    echo "backend CI base object is unavailable" >&2
    exit 2
  }

backend=false
changed_count=0

while IFS= read -r -d '' path; do
  changed_count=$((changed_count + 1))
  case "$path" in
    docs/CONTRACT-FINAL.md)
      # The canonical HTTP contract is a backend release input, not ordinary
      # documentation.  A contract-only commit must publish fresh handoff
      # artifacts even when no Python source changed.
      backend=true
      ;;
    docs/*|AGENTS.md|README.md|LICENSE|LICENSE.*|NOTICE)
      ;;
    *)
      # This repository is backend-only. Unknown roots are therefore backend
      # impact by default rather than an opportunity to skip validation.
      backend=true
      ;;
  esac
done < <(git diff --name-only --diff-filter=ACMRD -z "$base_sha" "$head_sha" --)

docs_only=false
if [[ "$changed_count" -eq 0 || "$backend" == "false" ]]; then
  docs_only=true
fi
emit_selection "$backend" "$docs_only"
