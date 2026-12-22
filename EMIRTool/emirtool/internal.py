"""
internal.py -- the preprocessing steps this tool does itself, as commands of their own:

  emir.py make-subckt --cell NAME --cdl FILE --spf PATTERN [--instance NAME] [--out FILE] [--force]
  emir.py make-sig --raw FILE --out FILE --vih V --voh V --scope PATH [--supply NET ...] [...] [--force]

A preprocessing chain starts them as child processes (console log and stop as for every other step) with --report
FILE: the checks go to that JSON file and the console shows the notes only. By hand they print the checks and a final
line `STEP PASS` or `STEP FAIL`. Relative paths are seen from the current directory. Exit code 0 pass, 1 fail,
2 usage error.
"""
import argparse
import json
import os
import sys

from . import signals, subckt
from . import vcd2vec as V
from .core import Check, FlowError, verdict
from .setup import atomic_write_text

COMMANDS = ("make-subckt", "make-sig")
_LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "emir.py")


def command(name, options, flags=()):
    """Argument list that starts an internal step: options [(name, value), ...] as --name=value."""
    return [sys.executable, _LAUNCHER, name] + ["--%s=%s" % o for o in options] + ["--" + f for f in flags]


def build_parser():
    p = argparse.ArgumentParser(prog="emir.py", allow_abbrev=False, description="Internal preprocessing steps.")
    sub = p.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True
    s = sub.add_parser(COMMANDS[0], allow_abbrev=False, help="write the instance file of a cell")
    s.add_argument("--cell", required=True)
    s.add_argument("--cdl", required=True, help="CDL netlist that defines the cell")
    s.add_argument("--spf", required=True,
                   help="power SPF file (path or pattern; of several matches the one modified last)")
    s.add_argument("--instance", default="XI0")
    s.add_argument("--out", default="I0.subckt")
    g = sub.add_parser(COMMANDS[1], allow_abbrev=False, help="write the signal file from the raw pin list")
    g.add_argument("--raw", required=True, help="file written by the SKILL script")
    g.add_argument("--out", required=True)
    for d in V.parameters():
        g.add_argument("--" + d.field, required=not d.default, default=d.default or None, help=d.note)
    g.add_argument("--supply", action="append", default=[], metavar="NET", help="supply net to remove (repeatable)")
    for q in (s, g):
        q.add_argument("--force", action="store_true", help="replace a file this tool did not write")
        q.add_argument("--report", metavar="FILE", help=argparse.SUPPRESS)
    return p


def main(argv):
    a = build_parser().parse_args(argv)
    if a.command == COMMANDS[0]:
        checks, notes = subckt.make(a.cell, a.cdl, a.spf, a.instance, a.out, a.force)
    else:
        checks, notes = signals.make(a.raw, a.out, dict((d.field, getattr(a, d.field)) for d in V.parameters()),
                                     a.supply, a.force)
    for line in notes:
        print(line)
    status, why, _ = verdict(checks)
    if a.report:
        atomic_write_text(a.report, json.dumps([[c.name, c.state, c.got, c.expected] for c in checks]) + "\n")
    else:
        for c in checks:
            print(c.line())
        print("STEP PASS: %s" % a.out if status == "ok" else "STEP FAIL: %s" % why)
    return 0 if status == "ok" else 1


def read_report(path):
    """Checks of a report file; FlowError when there is none."""
    try:
        with open(path, encoding="utf-8") as fh:
            return [Check(*row) for row in json.load(fh)]
    except (OSError, ValueError, TypeError) as e:
        raise FlowError("no report of the step: %s" % e)
