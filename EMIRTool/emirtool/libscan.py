"""
libscan.py -- libraries, cells and views of the libraries folder, for the lists of the window, the modes --libs and
--cells and the warnings of the selection (no Qt).

Only folder names are read: one os.scandir per list, no recursion, no file is opened. Assumed layout, from public
knowledge of the library format on disk and not confirmed (unchecked_report):
    <libraries folder>/<library>/<cell>/<view>
Every folder is an entry, also a link to one; files and names that begin with a dot are not.

    libraries(ex), cells(ex)    -> Listing: the names in order, or none and `why`; no OSError leaves this module
    library(ex), find(...)      one name, looked up without reading the list of its folder where possible
    check_selection(ex, steps, warnings)
"""
import os
import re
from dataclasses import dataclass, field

from .core import Issue, join

__all__ = ["Listing", "decode", "natural_order", "folder", "listing", "find", "libraries", "library", "cells",
           "check_selection", "unchecked_report"]

_ASSUMED = (
    "every folder in the libraries folder is a library, every folder in it a cell, every folder in that a view",
    "files and names that begin with a dot are none of these; a link to a folder is one",
    "#hh in a folder name stands for the character of that hexadecimal code: my#2dcell is the cell my-cell",
)


@dataclass(frozen=True)
class Listing:
    path: str                                         # the folder that was read
    names: tuple = ()                                 # as the tools name them, in display order
    paths: dict = field(default_factory=dict)         # name -> its folder
    why: str = ""                                     # why there is no list; '' for a folder that was read


def decode(name):
    """The name of a library, cell or view from the name of its folder. Unchecked: see _ASSUMED."""
    return re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), name)


def natural_order(name):
    """Natural order without case (c2 before c10), then the exact name."""
    return [int(t) if k % 2 else t for k, t in enumerate(re.split(r"([0-9]+)", name.lower()))], name


def listing(path):
    """The folders in a folder: O(n log n), one stat per link only. A name that cannot be printed is left out."""
    found = []
    try:
        with os.scandir(path) as entries:
            for e in entries:
                try:
                    if not e.name.startswith(".") and e.is_dir():
                        found.append(e.name)
                except OSError:                       # a link in a circle or into a closed folder
                    pass
    except FileNotFoundError:
        return Listing(path, why="folder does not exist")
    except NotADirectoryError:
        return Listing(path, why="not a folder")
    except (OSError, ValueError) as e:
        return Listing(path, why="folder cannot be read: %s" % (getattr(e, "strerror", "") or e))
    paths = {}
    for disk in sorted(found, key=lambda n: (decode(n) != n, n)):      # two folders of one name: the plain one
        name = decode(disk)
        if name.isprintable():
            paths.setdefault(name, os.path.join(path, disk))
    return Listing(path, tuple(sorted(paths, key=natural_order)), paths)


def find(path, name):
    """The folder of one name in a folder, '' when there is none. The list is read only for a name with a character
    that may be coded on disk."""
    if not path or not name or name.startswith(".") or "/" in name:
        return ""
    direct = os.path.join(path, name)
    if decode(name) == name and os.path.isdir(direct):
        return direct
    return "" if re.fullmatch(r"[A-Za-z0-9_]+", name) else listing(path).paths.get(name, "")


def folder(ex):
    """The libraries folder, absolute; '' when the field is empty (no scan)."""
    return join(ex.workdir, os.path.expanduser(ex.lib_dir)) if ex.lib_dir.strip() else ""


def libraries(ex):
    path = folder(ex)
    return listing(path) if path else Listing("", why="no libraries folder is named")


def library(ex):
    """The folder of the library of the setup, '' when it is not in the libraries folder."""
    return find(folder(ex), ex.lib)


def cells(ex):
    """The cells of the library of the setup."""
    top, path = folder(ex), library(ex)
    if path:
        return listing(path)
    return Listing("", why="no libraries folder is named" if not top else "no libraries folder" if not
                   os.path.isdir(top) else "no library is entered" if not ex.lib else "library not found")


def _readable(path):
    try:
        with os.scandir(path):
            return True
    except OSError:
        return False


def check_selection(ex, steps, warnings):
    """Warnings for a library, cell or view that is not there. Nothing is said when the libraries folder is missing,
    holds no library or cannot be read: the layout on disk is an assumption, and the wrapper has the last word."""
    top = folder(ex)
    if not ex.lib or not top or not os.path.isdir(top):
        return
    lib = library(ex)
    if not lib:
        if libraries(ex).names:
            warnings.append(Issue("lib", "lib: there is no library %s in %s" % (ex.lib, top)))
        return
    if not ex.cell or not _readable(lib):
        return
    cell = find(lib, ex.cell)
    if not cell:
        warnings.append(Issue("cell", "cell: there is no cell %s in the library %s (%s)" % (ex.cell, ex.lib, lib)))
        return
    for step, name in (("cdl", "schematic_view"), ("gds", "layout_view")):
        view = getattr(ex, name)
        if step in steps and view and _readable(cell) and not find(cell, view):
            warnings.append(Issue(name, "%s: the cell %s of the library %s has no view %s (%s)"
                                  % (name, ex.cell, ex.lib, view, cell)))


def unchecked_report():
    """Text lines for --unchecked."""
    return ["Assumed about the libraries folder (public knowledge of the library format, not confirmed):"] + [
        "  " + t for t in _ASSUMED]
