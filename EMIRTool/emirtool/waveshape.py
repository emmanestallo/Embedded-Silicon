"""
waveshape.py -- Describe file: the shape of the first lines of a file, to report an unexpected layout (no Qt, no numpy).

The layout of the text waveform file is not confirmed. When it differs from the expected one, the engineer reports what
this module prints. It works on a file of any layout. In full it shows the keyword lines with one number, and of other
keyword lines the keyword; of everything else only kinds of words and counts. A name of the design that looks like a
keyword (.net 5) is therefore shown, so the engineer reads the text before passing it on; the first line says so.

    describe(path)    list of lines: text or binary, size, one line per run of lines of equal shape, at the end the
                      keyword lines with one number in full, which are constants of the format

A line is told by the kinds of its words: number, integer, letter, text, and by its first word when that is a keyword, a
'.' with lower-case letters and '_'. The name of the file is not shown, it may be that of the cell.
"""
import gzip
import os
import re
import zlib
from collections import OrderedDict

from . import core
from .core import FlowError

__all__ = ["describe", "LINES", "SHOWN"]

SHOWN = ("Shown in full: keyword lines with one number (.word 0.001); of other keyword lines the keyword. Nothing else of "
         "the text, only kinds of words and counts. Read it before you pass it on: a name that looks like a keyword is "
         "shown too.")

LINES = 2000                                  # lines that are looked at
RUNS = 60                                     # runs that are listed one by one
MAX_LINE = 1 << 16
_HEAD = 4096                                  # bytes that decide between text and binary
_KEYWORD = re.compile(r"\.[a-z][a-z_]{1,30}")
_NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
_COMMENTS = (";", "#", "*", "$", "!", "//")


def _word(w):
    if re.fullmatch(r"[+-]?[0-9]+", w):
        return "integer"
    if _NUMBER.fullmatch(w):
        return "number"
    if re.fullmatch(r"[+-]?[0-9][0-9.]*(e[+-]?[0-9]+)?[A-Za-z]+", w):
        return "number with letters"
    return "letter" if re.fullmatch(r"[A-Za-z]", w) else "text"


def _shape(line):
    """(shape, the line when it is a constant of the format or '')."""
    words = line.split()
    if not words:
        return "empty line", ""
    for mark in _COMMENTS:
        if words[0].startswith(mark):
            return "comment (%s)" % mark, ""
    keyword = words[0] if _KEYWORD.fullmatch(words[0]) else ""
    kinds = [_word(w) for w in words[1 if keyword else 0:]]
    numbers = all(k in ("integer", "number") for k in kinds)
    if numbers and (not keyword or len(kinds) == 1):
        text = "%d number%s" % (len(kinds), "" if len(kinds) == 1 else "s")
        return ("keyword %s + %s" % (keyword, text), " ".join(words)) if keyword else (text, "")
    parts = []                                # equal words behind each other are counted
    for k in kinds:
        if parts and parts[-1][0] == k:
            parts[-1][1] += 1
        else:
            parts.append([k, 1])
    texts = ["keyword " + keyword] if keyword else []
    return " + ".join(texts + [k if n == 1 else "%d x %s" % (n, k) for k, n in parts]), ""


def _lines(fh):
    """(lines without their ends, why it stopped early or ''). A damaged packed file ends the list, not the program."""
    out = []
    try:
        while len(out) < LINES:
            raw = fh.readline(MAX_LINE)
            if not raw:
                break
            out.append(raw)
    except (OSError, EOFError, zlib.error):
        return out, "the packed data cannot be read further"
    return out, ""


def _binary(data):
    """A zero byte, or more than one control character in 20."""
    odd = sum(1 for c in data if c < 32 and c not in (9, 10, 12, 13) or c == 127)
    return b"\0" in data or odd * 20 > len(data)


def describe(path):
    """Lines of text about a file; FlowError only when it cannot be opened."""
    path = os.path.abspath(path)
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            packed = fh.read(2) == core.GZIP_MAGIC
            fh.seek(0)
            raw, stopped = _lines(gzip.GzipFile(fileobj=fh) if packed else fh)
    except OSError as e:
        raise FlowError("the file cannot be read: %s" % (e.strerror or e))
    out = ["Shape of the file. " + SHOWN,
           "size: %d bytes%s" % (size, ", packed (gzip), described unpacked" if packed else "")]
    head = b"".join(raw)[:_HEAD]
    if not head:
        return out + ["content: none" + ("; " + stopped if stopped else "")]
    if _binary(head):
        return out + ["content: binary"]
    try:
        head.decode("ascii")
        out.append("content: text, ASCII")
    except UnicodeDecodeError:
        out.append("content: text with bytes that are not ASCII")
    ends = sum(1 for x in raw if x.endswith(b"\r\n"))
    runs, totals, constants = [], OrderedDict(), OrderedDict()
    for x in raw:
        shape, constant = _shape(x.decode("latin-1"))
        if runs and runs[-1][0] == shape:
            runs[-1][1] += 1
        else:
            runs.append([shape, 1])
        totals[shape] = totals.get(shape, 0) + 1
        if constant:
            constants[constant] = None
    out.append("lines looked at: %d%s%s" % (len(raw), " (the first ones)" if len(raw) == LINES else ", all of the file"
                                            if not stopped else "; " + stopped,
                                            ", with CR LF at the end: %d" % ends if ends else ""))
    out += ["%d x %s" % (n, shape) for shape, n in runs[:RUNS]]
    if len(runs) > RUNS:
        out.append("... %d more runs; all lines by shape:" % (len(runs) - RUNS))
        out += ["  %d x %s" % (n, shape) for shape, n in totals.items()]
    if constants:
        out.append("constants of the format:")
        out += ["  " + c for c in constants]
    return out
