"""
signals.py -- the signal file (.sig) of the vector conversion and the scope reader for VCD files (no Qt).

The raw file comes from the engineer's SKILL script, started by hand in the CIW (ciw_lines() gives the two lines to
type; this tool never starts Virtuoso). transform() makes the finished file from it: parameter block first, supply
pins removed, bus ranges <H:L> rewritten as [[H:L]], every other line kept as it is. transform() applied to its own
result gives the same text.
"""
import re
from collections import OrderedDict
from dataclasses import dataclass

from . import core
from . import vcd2vec as V
from .core import FlowError, check

__all__ = ["ciw_lines", "parameter_block", "transform", "make", "vcd_scopes", "read_scopes"]

_BUS = re.compile(r"<([0-9]+):([0-9]+)>")
_INDEX = re.compile(r"<[0-9]+>")
_PARAMETER_NAMES = tuple(d.name for d in V.parameters())
_PIN_NAMES = tuple(d.name for d in V.PINS)


def _skill(text):
    """A SKILL string."""
    return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')


def ciw_lines(script, lib, cell, raw_path):
    """The two lines to type in the CIW to get the raw file."""
    return ["%s(%s)" % (V.SKILL_LOAD, _skill(script)),
            "%s(%s)" % (V.SKILL_PINS, " ".join(_skill(t) for t in (lib, cell, raw_path)))]


def parameter_block(values):
    """The parameter lines of {field: value}, one blank line after each block."""
    out = []
    for block in V.PARAMETERS:
        out += ["%s %s" % (d.name, values[d.field]) for d in block] + [""]
    return out


@dataclass
class Transformed:
    text: str
    pins: int = 0                     # pin lines of the raw file
    kept: int = 0
    supplies: int = 0                 # pin lines of supply nets, removed
    buses: int = 0                    # pin lines with a rewritten range
    single: int = 0                   # pin lines with a single index <n>, left as they are
    other: int = 0                    # further lines that are neither blank nor a parameter, left as they are


def transform(raw, values, supplies):
    """The finished signal file from the raw text."""
    res, rest = Transformed(""), []
    for line in raw.replace("\r\n", "\n").split("\n"):
        words = line.split()
        if words and words[0] in _PARAMETER_NAMES:
            continue
        if words and words[0] in _PIN_NAMES and len(words) == 2:
            res.pins += 1
            if words[1] in supplies:
                res.supplies += 1
                continue
            res.kept += 1
            new = _BUS.sub(r"[[\1:\2]]", line)
            res.buses += new != line
            res.single += bool(_INDEX.search(new))
            line = new
        elif words:
            res.other += 1
        rest.append(line)
    while rest and not rest[0].strip():                       # blank lines around the old parameter lines
        rest.pop(0)
    while rest and not rest[-1].strip():
        rest.pop()
    res.text = "\n".join(parameter_block(values) + rest) + "\n"
    return res


def read_raw(path):
    """Text of the raw pin file, read once until it changes."""
    return core.once(_read_raw, path)


def _read_raw(path):
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8")
    except OSError as e:
        raise FlowError("%s: %s" % (path, e.strerror or e))
    except UnicodeDecodeError as e:
        raise FlowError("%s is not a text file: %s" % (path, e))


def make(raw, out, values, supplies, force=False, base="."):
    """Write the finished signal file: (checks, note lines). Relative paths are seen from base."""
    checks, notes = [], []
    want_file = "signal file written"
    try:
        res = transform(read_raw(core.join(base, raw)), values, set(supplies))
        checks.append(check("sig.raw", res.pins > 0, "%d pin lines" % res.pins, "pin lines"))
    except FlowError as e:
        return [check("sig.raw", False, e, "pin lines"), check("sig.pins", "SKIP", "no raw file", "a pin kept"),
                check("sig.file", "SKIP", "not written", want_file)], notes
    checks.append(check("sig.pins", res.kept > 0, "%d kept, %d supplies removed, %d buses converted"
                        % (res.kept, res.supplies, res.buses), "a pin kept"))
    if res.single:
        notes.append("note: %d pin line(s) with a single index <n> left as they are" % res.single)
    if res.other:
        notes.append("note: %d other line(s) left as they are" % res.other)
    if any(c.state != "PASS" for c in checks):
        return checks + [check("sig.file", "SKIP", "not written", want_file)], notes
    try:
        data = res.text.encode("utf-8")
        core.write_owned(base, core.join(base, out), data, force)
        checks.append(check("sig.file", True, "%s, %d bytes" % (out, len(data)), want_file))
    except FlowError as e:
        checks.append(check("sig.file", False, "%s (--force replaces it)" % e, want_file))
    except OSError as e:
        checks.append(check("sig.file", False, "%s: %s" % (out, e.strerror or e), want_file))
    return checks, notes


# ======================================================================== VCD header
def _tokens(fh):
    """Blank-separated words of a binary stream, one readline() at a time; a word cut by the chunk limit is joined."""
    rest = b""
    while True:
        chunk = fh.readline(core.CHUNK)
        words = (rest + chunk).split()
        rest = words.pop() if words and chunk and not chunk[-1:].isspace() else b""
        for w in words:
            yield w
        if not chunk:
            return


def read_scopes(fh):
    """[(dotted path, scope type), ...] in file order from the header of a VCD stream. Reads line by line and stops
    at $enddefinitions: the body of the file can be gigabytes. Memory: the scopes and the open statement."""
    scopes, stack, seen = OrderedDict(), [], False
    words = _tokens(fh)
    for word in words:
        if word == b"$enddefinitions":
            return list(scopes.items())
        if not word.startswith(b"$"):
            raise FlowError("not a VCD header: %r where a $ keyword is expected" % word[:40].decode("latin-1"))
        seen, args = True, []
        for w in words:
            if w == b"$end":
                break
            if word == b"$scope":                             # the text of other statements is not kept
                args.append(w.decode("utf-8", "replace"))
        else:
            raise FlowError("the VCD header ends inside %s" % word.decode("latin-1"))
        if word == b"$scope":
            if len(args) != 2:
                raise FlowError("$scope wants a type and a name, got %r" % " ".join(args))
            stack.append(args[1])
            scopes.setdefault(".".join(stack), args[0])
        elif word == b"$upscope":
            if not stack:
                raise FlowError("$upscope without an open scope")
            stack.pop()
    raise FlowError("the file ends before $enddefinitions" if seen else "the file is empty")


def vcd_scopes(path):
    """read_scopes() of a file, plain or gzip."""
    try:
        with core.open_plain(path) as fh:
            return read_scopes(fh)
    except (OSError, EOFError) as e:
        raise FlowError("%s cannot be read: %s" % (path, getattr(e, "strerror", None) or e))
    except FlowError as e:
        raise FlowError("%s: %s" % (path, e))
