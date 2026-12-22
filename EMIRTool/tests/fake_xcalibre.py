#!/usr/bin/env python3
"""
fake_xcalibre.py -- stub of the extraction wrapper for the EMIRTool tests (never a real tool).

Started like the wrapper: fake_xcalibre.py -config|-cdl|-gds|-lpe [switch value ...].
Without a scenario it writes
  -config  the folder `verification` in the current directory, unless it is there, and a file at the path
           FAKE_XCALIBRE_CONFIG_OUT (default `.config`); the -cdslib file must exist, seen from the current directory
           or from that folder
  -cdl  a small CDL with `.SUBCKT <cell> A B VDD VSS` at the path of -s
  -gds  a file starting with a GDSII HEADER record at the path of -l
  -lpe  a small SPF file with the same .SUBCKT line at the path FAKE_XCALIBRE_LPE_OUT (relative to the current
           directory; none when unset)
It creates no other directory: the tool has to.

Environment FAKE_XCALIBRE, comma-separated directives (<step> is config, cdl, gds or lpe):
  exit-<step>=<n>     exit code n of that step (the files are written as usual)
  no-folder           -config makes no folder
  no-output-<step>    write no output file (an existing one stays untouched)
  stale-<step>        the same, as the name of the scenario with an existing output
  empty-<step>        write an empty output file
  wrong-subckt        the CDL holds another cell only
  swap-pins           the SPF file has the pins A and B exchanged
  bad-header          the GDS file does not start with a HEADER record
  compressed-gds      the GDS file is gzip-compressed
  edit-cfg            the CDL step appends a line to ./emir.cfg (somebody edits the file during the run)
  sleep=<s>           sleep s seconds before writing
  ignore-term         ignore SIGTERM (only SIGKILL ends the stub)
  spawn-child         start a child process (sleep 60) in the same process group; its pid goes to the trace
  linger              start a child (sleep 30) in a session of its own that keeps the inherited output open and
                      outlives the stub; its pid goes to the trace
Environment FAKE_XCALIBRE_TRACE=<file>: one JSON line per call with step, argv, cwd, pid, child, env (the whole
environment) and, for -lpe, cfg (the text of the -cfg file as latin-1, null when it cannot be read).
"""
import gzip
import json
import os
import signal
import subprocess
import sys
import time

HEADER = b"\x00\x06\x00\x02\x02\x58"


def main(argv):
    step = argv[0][1:] if argv else ""
    if step not in ("config", "cdl", "gds", "lpe"):
        print("fake_xcalibre: unknown step %r" % step, file=sys.stderr)
        return 2

    def value(name):
        return argv[argv.index(name) + 1] if name in argv else ""
    do = {}
    for d in os.environ.get("FAKE_XCALIBRE", "").split(","):
        name, _, arg = d.partition("=")
        do[name.strip()] = arg
    if "ignore-term" in do:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = None
    if "spawn-child" in do:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]).pid
    if "linger" in do:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True).pid
    rec = {"step": step, "argv": argv, "cwd": os.getcwd(), "pid": os.getpid(), "child": child,
           "env": dict(os.environ)}
    if step == "lpe":
        try:
            with open(value("-cfg"), "rb") as fh:
                rec["cfg"] = fh.read().decode("latin-1")
        except OSError:
            rec["cfg"] = None
    trace = os.environ.get("FAKE_XCALIBRE_TRACE")
    if trace:
        with open(trace, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
    print("fake_xcalibre: step %s" % step)
    print("fake_xcalibre: a line on stderr", file=sys.stderr)
    sys.stdout.flush()
    t_end = time.monotonic() + float(do.get("sleep") or 0)
    while time.monotonic() < t_end:
        time.sleep(0.02)

    cell = value("-cell")
    if step == "config":
        if "no-folder" not in do and not os.path.isdir("verification"):
            os.mkdir("verification")
        if not any(os.path.isfile(os.path.normpath(os.path.join(d, value("-cdslib")))) for d in ("", "verification")):
            print("fake_xcalibre: no cds.lib", file=sys.stderr)
            return 1
        path, data = os.environ.get("FAKE_XCALIBRE_CONFIG_OUT", ".config"), ("tech %s\n" % value("-tech")).encode()
    elif step == "cdl":
        path = value("-s")
        data = ("* fake netlist\n.SUBCKT %s A B VDD VSS\nR1 A B 1\n.ENDS\n"
                % ("other_cell" if "wrong-subckt" in do else cell)).encode()
        if "edit-cfg" in do:
            with open("emir.cfg", "a") as fh:
                fh.write("EDITED: YES\n")
    elif step == "gds":
        path = value("-l")
        data = b"not a GDS file" if "bad-header" in do else HEADER + b"\x00\x04\x04\x00"
        if "compressed-gds" in do:
            data = gzip.compress(data)
    else:
        path = os.environ.get("FAKE_XCALIBRE_LPE_OUT", "")
        data = ("* fake extracted netlist\n.SUBCKT %s %s VDD VSS\n.ENDS\n"
                % (cell, "B A" if "swap-pins" in do else "A B")).encode()
    if path and "no-output-" + step not in do and "stale-" + step not in do:
        with open(path, "wb") as fh:
            fh.write(b"" if "empty-" + step in do else data)
    return int(do.get("exit-" + step) or 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
