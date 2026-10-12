#!/usr/bin/env bash
# Read-only FlexVPN server check. It never installs, writes, stops or reloads anything.
#   bash scripts/preflight.sh            (run with sudo for complete results)
#   bash scripts/preflight.sh --json     (machine-readable)
#   bash scripts/preflight.sh --help     (planned name, directory, domains and ports)
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 (3.10 or newer) is required: sudo apt-get install -y python3" >&2
  exit 2
fi

exec python3 -I "$here/installer/main.py" preflight "$@"
