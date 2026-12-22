#!/usr/bin/env python3
"""EMIRTool launcher: python3 emir.py [SETUP] [--print | --prep | --print-run | --run] (see --help)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # works from any cwd, spaces in paths

from emirtool.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
