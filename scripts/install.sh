#!/usr/bin/env bash
# FlexVPN guided installer. Run it from a clone of the repository:
#   sudo bash scripts/install.sh            (interactive, recommended)
#   sudo bash scripts/install.sh --help     (options, including --resume)
# It shows every proposed change and asks before modifying the server.
set -euo pipefail
umask 027

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "FlexVPN installs on Linux servers only (Ubuntu 22.04 or 24.04 LTS)." >&2
  exit 2
fi
if [[ "$(id -u)" -ne 0 ]]; then
  echo "The installer needs root privileges. Run: sudo bash scripts/install.sh" >&2
  exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required by the installer and is missing." >&2
  echo "Install it with: sudo apt-get update && sudo apt-get install -y python3" >&2
  exit 2
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 3.10 or newer is required (Ubuntu 22.04+ provides it)." >&2
  exit 2
fi

exec python3 -I "$here/installer/main.py" install "$@"
