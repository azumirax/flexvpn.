"""Entry point for scripts/install.sh, scripts/preflight.sh and the installed `flexvpn` command."""

import os
import sys

if sys.version_info < (3, 10):  # noqa: UP036 - runs on the host's system Python
    sys.stderr.write("FlexVPN tools need Python 3.10 or newer (Ubuntu 22.04+ provides it).\n")
    sys.exit(2)

# Read-only commands must not leave bytecode caches behind.
sys.dont_write_bytecode = True
# Run with `python3 -I`: the script directory is added explicitly, nothing from the environment.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from flexvpn_ops.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
