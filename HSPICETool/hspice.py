#!/usr/bin/env python3
"""HSPICETool launcher: python3 hspice.py <netlist.sp> [--deck | --run [-j N]] (see --help)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # works from any cwd, spaces in paths

from hspicetool.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
