#!/usr/bin/env python3
"""Viewer of EM/IR result tables: python3 emirview.py [DIR] [--depth N] [--prefix NAME] (see --help)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # works from any cwd, spaces in paths

from emirtool.gui.viewer import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
