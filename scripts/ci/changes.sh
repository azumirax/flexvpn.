#!/usr/bin/env bash
set -euo pipefail

# Classifies a pull request's changed paths so CI runs only the checks related to the change.
# A manual run (workflow_dispatch) or a diff that cannot be computed selects everything.
# Outputs (true/false unless noted):
#   backend       backend lint, format and types
#   backend_full  complete backend suite (shared fixtures, dependencies, packaging)
#   backend_tests changed backend test files, space-separated, relative to backend/
#   migrations    migration consistency and a round trip on a disposable database
#   web           web lint, typecheck, build and tests
#   containers    Compose image build and health checks
#   installer     server-tool lint and tests
#   install_e2e   disposable real installation, backup/restore, removal and purge
#   docs          Markdown links, images and anchors
names=(backend backend_full migrations web containers installer install_e2e docs)
declare -A out
for name in "${names[@]}"; do out[$name]=false; done
tests=()

range=""
if [[ "${GITHUB_EVENT_NAME:-}" == pull_request && -n "${CI_BASE_SHA:-}" && -n "${CI_HEAD_SHA:-}" ]]; then
  range="$CI_BASE_SHA...$CI_HEAD_SHA"
fi

if [[ -z "$range" ]]; then
  for name in "${names[@]}"; do out[$name]=true; done
else
  paths=$(mktemp)
  trap 'rm -f "$paths"' EXIT
  # --no-renames: a renamed file counts as both its old and its new path.
  git diff --no-renames --name-only -z "$range" > "$paths"
  while IFS= read -r -d '' path; do
    case "$path" in
      *.md | docs/*) out[docs]=true ;;
    esac
    case "$path" in
      backend/*.md) ;;
      backend/tests/test_*.py)
        out[backend]=true
        if [[ "$path" =~ ^backend/tests/test_[A-Za-z0-9_]+\.py$ ]]; then
          if [[ -f "$path" ]]; then tests+=("${path#backend/}"); fi
        else
          out[backend_full]=true
        fi
        ;;
      backend/tests/bench_*.py) out[backend]=true ;;
      # Shared fixtures, helpers and data: their impact is not known, so run the whole suite.
      backend/tests/*) out[backend]=true; out[backend_full]=true ;;
      backend/src/flexvpn/migrations/* | backend/src/flexvpn/models.py | backend/alembic.ini)
        out[backend]=true; out[migrations]=true ;;
      backend/pyproject.toml | backend/uv.lock)
        out[backend]=true; out[backend_full]=true; out[containers]=true ;;
      backend/Dockerfile) out[containers]=true; out[install_e2e]=true ;;
      backend/*) out[backend]=true ;;
      apps/Dockerfile) out[containers]=true; out[install_e2e]=true ;;
      apps/*.md) ;;
      apps/* | package.json | eslint.config.mjs | .node-version) out[web]=true ;;
      package-lock.json) out[web]=true; out[containers]=true ;;
      compose.yaml | .dockerignore) out[containers]=true; out[install_e2e]=true ;;
      scripts/installer/tests/e2e/*) out[installer]=true; out[install_e2e]=true ;;
      scripts/installer/tests/*) out[installer]=true ;;
      scripts/install.sh | scripts/preflight.sh | scripts/installer/*)
        out[installer]=true; out[install_e2e]=true ;;
      scripts/docs/*) out[installer]=true; out[docs]=true ;;
    esac
  done < "$paths"
fi

if [[ "${out[backend_full]}" == true ]]; then tests=(); fi
{
  for name in "${names[@]}"; do printf '%s=%s\n' "$name" "${out[$name]}"; done
  printf 'backend_tests=%s\n' "${tests[*]}"
} | tee -a "${GITHUB_OUTPUT:-/dev/null}"
