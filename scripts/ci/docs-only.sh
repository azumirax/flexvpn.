#!/usr/bin/env bash
set -euo pipefail

# Only Markdown-only diffs use the fast path. Unknown events, empty diffs,
# missing push history, and workflow/script changes retain the complete CI.
docs_only=false
range=""
base="${CI_BASE_SHA:-}"
head="${CI_HEAD_SHA:-}"

case "${GITHUB_EVENT_NAME:-}" in
  pull_request)
    if [[ -n "$base" && -n "$head" ]]; then range="$base...$head"; fi
    ;;
  push)
    if [[ -n "$base" && -n "$head" && ! "$base" =~ ^0+$ ]]; then range="$base..$head"; fi
    ;;
esac

if [[ -n "$range" ]]; then
  paths=$(mktemp)
  trap 'rm -f "$paths"' EXIT
  # --no-renames ensures renaming source code to *.md still selects full CI.
  git diff --no-renames --name-only -z "$range" > "$paths"
  docs_only=true
  found=false
  while IFS= read -r -d '' path; do
    found=true
    case "$path" in
      *.md) ;;
      *) docs_only=false ;;
    esac
  done < "$paths"
  if [[ "$found" == false ]]; then docs_only=false; fi
fi

printf 'docs_only=%s\n' "$docs_only" >> "$GITHUB_OUTPUT"
printf 'Documentation-only change: %s\n' "$docs_only"
