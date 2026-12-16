#!/usr/bin/env python3
"""BlastRadius command-line entry point.

Usage: python3 -I <skill-dir>/scripts/blast_radius.py <command> [options]
Run with --help for commands. Standard library only; Python 3.10 or newer.
"""

import os
import sys

if sys.version_info < (3, 10):
    sys.stderr.write("blast-radius requires Python 3.10 or newer\n")
    sys.exit(4)

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from blast_radius_lib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
