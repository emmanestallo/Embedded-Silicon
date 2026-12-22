"""
subckt.py -- the instance file: one line that instantiates the cell at the top level of the simulation (no Qt).

The simulator binds the instance to the definition in the CDL netlist by position, so the line takes the pin order of
the `.SUBCKT <cell>` line of the CDL file. Back-annotation needs the same pins in the same order on the `.SUBCKT`
line of the power SPF file; make() compares the two and writes nothing when they differ.

Readers: streaming, O(file size) for the CDL file (whole file, to see a second definition), the SPF file is read up
to its first .SUBCKT line only. Memory is bounded by the longest .SUBCKT statement. Gzip is detected by its magic
bytes; `+` continuation lines are joined, also across comment lines between them.
"""
import io
import os
import re

from . import core
from .core import FlowError, check
from .xcalibre import POWER_KEY, SPF_EXACT

__all__ = ["cdl_pins", "spf_definition", "spf_quick", "compare_pins", "instance_text", "instance_words", "make",
           "preview"]

INSTANCE = re.compile(r"[Xx][^\s'\"=().]*")
INSTANCE_RULE = "subckt.instance must start with X and hold no blank, quote, dot or bracket: %r"
WIDTH = 120                                   # columns of the instance file
QUICK = 4 << 20                               # bytes of an SPF file that a validation looks at
_START = re.compile(rb"^[ \t]*\.subckt[ \t\r\n]", re.I | re.M)


def _definition(raw):
    """(name, [pins]) of a joined .SUBCKT statement. Pins end at the first parameter or `$` comment."""
    words = re.sub(r"\s*=\s*", "=", raw.decode("utf-8", "backslashreplace")).split()[1:]
    end = next((k for k, w in enumerate(words) if "=" in w or w.startswith("$")), len(words))
    words = words[:end]
    return (words[0] if words else ""), words[1:]


def definitions(fh):
    """(name, pins) of every .SUBCKT statement of a binary stream, in file order. Lazily: after an item the stream
    stands one line behind its statement."""
    parts, inside, at_start = None, False, True           # inside: the physical line belongs to the open statement
    while True:
        chunk = fh.readline(core.CHUNK)
        if at_start or not chunk:
            text, inside = chunk.lstrip(), False
            comment = not text or (text[:1] == b"*" and text[:2] != b"*|")
            if chunk and parts is not None and text[:1] == b"+":
                parts.append(b" " + text[1:])
                inside = True
            elif not (chunk and parts is not None and comment):
                if parts is not None:
                    yield _definition(b"".join(parts))
                    parts = None
                if not chunk:
                    return
                if text[:7].lower() == b".subckt" and text.split(None, 1)[0].lower() == b".subckt":
                    parts, inside = [text], True
        elif inside:
            parts.append(chunk)
        at_start = chunk.endswith(b"\n")


def cdl_pins(path, cell):
    """Pins of the definition of `cell` in a CDL file; FlowError when there is none or more than one. The file is
    read once until it changes."""
    return list(core.once(_cdl_pins, path, cell))


def _cdl_pins(path, cell):
    found, other_case = [], []
    try:
        with core.open_plain(path) as fh:
            for name, pins in definitions(fh):
                if name == cell:
                    found.append(pins)
                elif name.lower() == cell.lower():
                    other_case.append(name)
    except (OSError, EOFError) as e:
        raise FlowError("%s cannot be read: %s" % (path, getattr(e, "strerror", None) or e))
    if len(found) != 1:
        raise FlowError("%s definitions of %s in %s%s" % (
            len(found) or "no", cell, path,
            " (%s differs only in case)" % other_case[0] if other_case and not found else ""))
    return found[0]


def spf_definition(path):
    """(name, pins) of the first .SUBCKT statement of an SPF file; nothing behind it is read."""
    try:
        with core.open_plain(path) as fh:
            first = next(definitions(fh), None)
    except (OSError, EOFError) as e:
        raise FlowError("%s cannot be read: %s" % (path, getattr(e, "strerror", None) or e))
    if first is None:
        raise FlowError("no .SUBCKT line in %s" % path)
    return first


def spf_quick(path):
    """spf_definition() for a validation: only the first QUICK bytes are searched, once until the file changes."""
    return core.once(_spf_quick, path)


def _spf_quick(path):
    try:
        with core.open_plain(path) as fh:
            data = fh.read(QUICK)
            more = bool(fh.read(1))
    except (OSError, EOFError) as e:
        raise FlowError("%s cannot be read: %s" % (path, getattr(e, "strerror", None) or e))
    start = _START.search(data)
    if start:
        fh = io.BytesIO(data[start.start():])
        first = next(definitions(fh), None)
        if first is not None and (not more or fh.read(1)):    # else the statement may go on behind the limit
            return first
    raise FlowError("no complete .SUBCKT line in %s%s" % (
        "the first %d MiB of " % (QUICK >> 20) if more else "", path))


def compare_pins(cdl, spf, names=("CDL", "SPF")):
    """'' when both lists are equal, else the first difference and up to five names missing on each side."""
    if cdl == spf:
        return ""
    at = next((k for k, (a, b) in enumerate(zip(cdl, spf)) if a != b), min(len(cdl), len(spf)))
    text = "position %d: %s %s, %s %s" % (at + 1, names[0], cdl[at] if at < len(cdl) else "(none)",
                                          names[1], spf[at] if at < len(spf) else "(none)")
    if [p.lower() for p in cdl] == [p.lower() for p in spf]:
        return text + "; the names differ only in case"
    in_cdl, in_spf = set(cdl), set(spf)
    for side, missing in ((names[1], [p for p in cdl if p not in in_spf]),
                          (names[0], [p for p in spf if p not in in_cdl])):
        if missing:
            text += "; missing in %s: %s" % (side, core.some(missing))
    return text


def instance_text(instance, pins, cell):
    """The instance line, wrapped with `+` at WIDTH columns."""
    lines, line = [], ""
    for word in [instance] + list(pins) + [cell]:
        if line and len(line) + 1 + len(word) > WIDTH:
            lines.append(line)
            line = "+"
        line += (" " if line else "") + word
    return "\n".join(lines + [line]) + "\n"


def instance_words(text):
    """[instance, pin, ..., cell] of the first statement of an instance file, without parameters; [] when empty."""
    text = re.sub(r"(?m)^[ \t]*(\*.*)?(\n|$)", "", text)
    text = re.sub(r"\n[ \t]*\+", " ", text).split("\n")[0]
    words = re.sub(r"\s*=\s*", "=", text).split()
    return words[:next((k for k, w in enumerate(words) if "=" in w or w.startswith("$")), len(words))]


def preview(cdl, cell, instance):
    """Text of the instance file as the CDL file gives it now; FlowError when it cannot be made."""
    return instance_text(instance, cdl_pins(cdl, cell), cell)


def make(cell, cdl, spf, instance, out, force=False, base="."):
    """Check both files and write the instance file: (checks, note lines). `spf` is a glob pattern, core.newest()
    chooses among several matches; relative paths are seen from base."""
    checks, notes, pins, other = [], [], None, None
    want = ".SUBCKT %s" % cell
    try:
        pins = cdl_pins(core.join(base, cdl), cell)
        checks.append(check("subckt.cdl", True, "%d pins" % len(pins), "one definition %s" % want))
    except FlowError as e:
        checks.append(check("subckt.cdl", False, e, "one definition %s" % want))
    try:
        chosen = core.pick(base, spf, "power SPF file", "the step Parasitic extraction writes it with %s "
                                                              "set to YES in the config table" % POWER_KEY)
        notes.append("power SPF file: %s" % chosen.text())
        if chosen.beside:
            notes.append("warning: power SPF file: %s. %s" % (chosen.warning(base), SPF_EXACT % "Power SPF file"))
        name, other = spf_definition(chosen.path)
        same = name == cell
        got = "%s, %d pins" % (name, len(other)) if same else "%s%s" % (
            name or "no name", ", differs only in case" if name.lower() == cell.lower() else "")
        got += " in %s, modified %s" % (core.seen_from(base, chosen.path), core.stamp(chosen.signature))
        if chosen.beside:
            got += ", the newest of %d matches in its folder" % (len(chosen.beside) + 1)
        checks.append(check("subckt.spf", same, got, want))
        other = other if same else None
    except FlowError as e:
        checks.append(check("subckt.spf", False, e, want))
    want = "the pins of the CDL definition in the same order"
    if pins is None or other is None:
        checks.append(check("subckt.pins", "SKIP", "not compared", want))
    else:
        why = compare_pins(pins, other)
        checks.append(check("subckt.pins", not why, why or "%d pins" % len(pins), want))
    want = "instance of %s written" % cell
    if any(c.state != "PASS" for c in checks):
        checks.append(check("subckt.file", "SKIP", "not written", want))
        return checks, notes
    text = instance_text(instance, pins, cell)
    try:
        path = core.join(base, out)
        core.write_owned(base, path, text.encode("utf-8"), force)
        checks.append(check("subckt.file", True, "%s, %d bytes" % (out, os.path.getsize(path)), want))
        notes += text.splitlines()
    except FlowError as e:
        checks.append(check("subckt.file", False, "%s (--force replaces it)" % e, want))
    except OSError as e:
        checks.append(check("subckt.file", False, "%s: %s" % (out, e.strerror or e), want))
    return checks, notes
