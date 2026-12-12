#!/usr/bin/env python3
"""
check_refs.py -- which subcircuits and models does a netlist use without defining them?

Use it when HSPICE stops with "definition ... is used but contains an unresolved instance definition" or
"missing model, subckt, or definition": HSPICE does not say which name is missing, this script does.

    python3 check_refs.py NETLIST.sp                      list the names the netlist does not define itself
    python3 check_refs.py NETLIST.sp --lib FILE [FILE..]  also look for each name in these model/library files

Place this file in the HSPICETool folder (it uses the tool's netlist reader, hspicetool/netlist.py).
The netlist is read as the tool reads it (its .INCLUDE files are followed). A file given with --lib is only
searched for `.SUBCKT`, `.MACRO` and `.MODEL` names and for the `.LIB <section>` they stand in; `.LIB 'file'
section` and `.INCLUDE` lines inside it are followed. Nothing is written.

Result line and exit code:
    PASS (0)   every name is defined in the netlist or found in the --lib files
    CHECK (0)  no --lib given: the listed names must come from the model files of the setup
    FAIL (1)   at least one name is defined nowhere, or a file the netlist includes does not exist
    usage error (2)
A name found in a library is reported with its section(s): compare them with the section the corner selects.
Names inside an encrypted block (.PROT ... .UNPROT) cannot be seen; the script says when a file has such blocks.
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hspicetool import netlist as N  # noqa: E402


def undefined_names(nl):
    """{(element letter, lower name): [owner subcircuit or 'top level', ...]} of the names that instances call
    and that the netlist defines neither as a subcircuit nor as a .MODEL, in order of first use."""
    defs = set(nl.subckts)
    models = set(m.lower() for m in nl.models)
    miss = collections.OrderedDict()

    def walk(insts, owner):
        for i in insts:
            m = (i.model or "").lower()
            if m and m not in defs and m not in models:
                miss.setdefault((i.letter.upper(), m), []).append(owner or "top level")

    walk(nl.instances, "")
    for d in nl.subckts.values():
        walk(d.instances, d.name)
    return miss


def library_names(paths):
    """({lower name: set of 'file:section'}, notes) of every .SUBCKT/.MACRO/.MODEL name in the files, following
    `.LIB 'file' section` and `.INCLUDE 'file'` lines (relative to the file that holds them); streamed."""
    found, notes, seen = {}, [], set()
    todo = [os.path.abspath(p) for p in paths]
    while todo:
        path = todo.pop(0)
        if path in seen:
            continue
        seen.add(path)
        section, prot, base = "", 0, os.path.basename(path)
        try:
            fh = open(path, "r", encoding="latin-1")
        except OSError as e:
            notes.append("cannot read %s: %s" % (path, e.strerror or e))
            continue
        with fh:
            for line in fh:
                s = line.strip()
                if not s.startswith("."):
                    continue
                t = s.split()
                kw = t[0].lower()
                if kw in (".prot", ".protect"):
                    prot += 1
                elif kw in (".subckt", ".macro", ".model") and len(t) > 1:
                    found.setdefault(t[1].lower(), set()).add("%s:%s" % (base, section or "-"))
                elif kw == ".lib" and len(t) == 2:
                    section = t[1].strip("'\"")
                elif kw == ".endl":
                    section = ""
                elif (kw == ".lib" and len(t) > 2) or kw in (".include", ".inc"):
                    ref = t[1].strip("'\"")
                    if len(t) > 1 and ref:
                        todo.append(os.path.normpath(os.path.join(os.path.dirname(path), ref)))
        if prot:
            notes.append("%s has %d encrypted block(s): names defined inside them cannot be seen" % (base, prot))
    return found, notes


def main(argv=None):
    p = argparse.ArgumentParser(description="List the subcircuit and model names a netlist uses without defining "
                                            "them, and look for them in model/library files.")
    p.add_argument("netlist", help="netlist or testbench (.sp)")
    p.add_argument("--lib", nargs="+", default=[], metavar="FILE", help="model/library files to search")
    args = p.parse_args(argv)
    if not os.path.isfile(args.netlist):
        print("error: netlist not found: %s" % args.netlist, file=sys.stderr)
        return 2
    nl = N.scan(args.netlist)
    miss = undefined_names(nl)
    print("netlist %s: %d subcircuit(s) and %d model(s) defined, %d file(s) read"
          % (os.path.basename(args.netlist), len(nl.subckts), len(nl.models), len(nl.files)))
    bad_files = [r for r in nl.refs if not r.exists]
    for r in bad_files:
        print("  FILE NOT FOUND: .%s %s (line %d)" % (r.kind, r.text, r.line))
    if nl.after_end:
        print("  note: %d line(s) with content after .END are ignored by the tool and by HSPICE" % len(nl.after_end))
    for _f, ln, text in nl.warnings[:10]:
        print("  netlist warning, line %s: %s" % (ln, text))
    found, notes = library_names(args.lib) if args.lib else ({}, [])
    for n in notes:
        print("  note: %s" % n)
    print("names used but not defined in the netlist: %d" % len(miss))
    nowhere = 0
    for (letter, name), owners in miss.items():
        kind = "subcircuit call" if letter == "X" else "model of %s element" % letter
        where = ""
        if args.lib:
            hit = found.get(name)
            nowhere += 0 if hit else 1
            where = "  FOUND in %s" % ", ".join(sorted(hit)[:4]) if hit else "  NOT FOUND in the --lib files"
        print("  %-26s %-20s %4d use(s), in: %s%s" % (name, kind, len(owners),
                                                      ", ".join(sorted(set(owners))[:4]), where))
    if bad_files or nowhere:
        print("FAIL: %d name(s) defined nowhere, %d included file(s) missing" % (nowhere, len(bad_files)))
        return 1
    if miss and not args.lib:
        print("CHECK: these %d name(s) must come from the model files of the setup; rerun with --lib FILE to "
              "look for them" % len(miss))
        return 0
    print("PASS: every name is defined in the netlist%s" % (" or found in the --lib files (compare the sections "
                                                             "with the corner's section)" if miss else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
