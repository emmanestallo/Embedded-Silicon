"""
viewer.py -- the results viewer as a program of its own (emirview.py): main(argv) -> exit code.

    emirview.py [DIR] [--depth N] [--prefix NAME] [--theme dark|light] [--version]

The window (viewerwindow.py) shows the result tables of DIR and its subfolders. It needs no setup file, no work area
and no tool, and writes no file; only --theme and the theme button are remembered, in the settings of the user, shared
with EMIRTool. Exit codes: 0 the window was closed, 1 a release of PyQt5 that cannot be used, 2 usage error, DIR is not
a folder, or PyQt5 cannot be loaded.
"""
import argparse
import os
import sys

from .. import __version__
from ..blockfiles import printable
from ..results import DEPTH, LIMIT
from . import app

__all__ = ["main", "build_parser"]


def _depth(text):
    if not (text.isascii() and text.isdigit()):
        raise argparse.ArgumentTypeError("%r is not a number of levels, 0 or more" % text)
    return int(text)


def _prefix(text):
    if not text:
        raise argparse.ArgumentTypeError("the name is empty")
    return text


def build_parser():
    p = argparse.ArgumentParser(
        prog="emirview.py", allow_abbrev=False,
        description="Viewer of the result tables of PrimeSim XA EM/IR runs (<prefix>-<net>_<analysis>.ascii). It lists "
                    "the tables of a folder and its subfolders and draws them as a map. It writes no file there.",
        epilog="Exit codes: 0 the window was closed, 1 this release of PyQt5 cannot be used, 2 usage error or no "
               "window.")
    p.add_argument("dir", nargs="?", default=os.curdir, metavar="DIR",
                   help="folder to search (default: the current directory)")
    p.add_argument("--depth", type=_depth, default=DEPTH, metavar="N",
                   help="levels of subfolders to search, 0 for DIR alone (default: %d); at most %d folders are "
                        "searched" % (DEPTH, LIMIT))
    p.add_argument("--prefix", type=_prefix, metavar="NAME",
                   help="only the tables of runs with this output prefix; needed when the prefix holds a '-', because "
                        "without this option it ends at the first '-' of a file name")
    p.add_argument("--theme", choices=("dark", "light"), help="colour theme (default: the last one used)")
    p.add_argument("--version", action="version", version="EMIRTool %s, results viewer" % __version__)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not os.path.isdir(args.dir):
        print("error: %s is not a folder" % printable(args.dir), file=sys.stderr)
        return 2
    if not app.ready():
        return 1

    def window():
        from .viewerwindow import ViewerWindow
        return ViewerWindow(args.dir, args.depth, args.prefix)
    return app.run(window, args.theme)
