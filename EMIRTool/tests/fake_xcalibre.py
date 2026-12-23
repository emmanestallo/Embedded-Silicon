#!/usr/bin/env python3
"""
fake_xcalibre.py -- stub of the extraction wrapper for the EMIRTool tests (never a real tool).

Started like the wrapper: fake_xcalibre.py -cdl|-gds|-lpe [switch value ...].
Without a scenario it writes
  -cdl  a small CDL with `.SUBCKT <cell> A B VDD VSS` at the path of -s
  -gds  a file starting with a GDSII HEADER record at the path of -l
  -lpe  a small SPF file with the same .SUBCKT line. With FAKE_XCALIBRE_LPE_DATE=<yyyymmdd> it lies in the folder
           LPE_RUNS/<cell>_<yyyymmdd> of the current directory, which the stub makes, as the engineer describes the
           wrapper; its name is <cell>_<corner>_<temp>C.pwr.spf with -cfg and <cell>_<corner>_<temp>C.spf without
           it (a temperature of -40 is written m40), or FAKE_XCALIBRE_LPE_OUT. Without a date it is the path
           FAKE_XCALIBRE_LPE_OUT (none when unset)
Like the wrapper, it leaves an output file that exists already as it is and ends with exit code 0 (engineer's statement
of 2026-12-23).
It creates no other directory: when the one of its output file is missing it ends with a message and exit code 1.

Environment FAKE_XCALIBRE, comma-separated directives (<step> is cdl, gds or lpe):
  rewrite             write the output file also when it exists
  exit-<step>=<n>     exit code n of that step (the files are written as usual)
  no-output-<step>    write no output file
  empty-<step>        write an empty output file
  wrong-subckt        the CDL holds another cell only
  swap-pins           the SPF file has the pins A and B exchanged
  bad-header          the GDS file does not start with a HEADER record
  compressed-gds      the GDS file is gzip-compressed
  edit-cfg[=<step>]   the LPE step, or the given one, appends a line to emir.cfg in the folder of the config file
                      after its start (somebody edits the file during the run)
  remove-cfg[=<step>] the same, but the file is deleted
  sleep=<s>           sleep s seconds before writing
  ignore-term         ignore SIGTERM (only SIGKILL ends the stub)
  spawn-child         start a child process (sleep 60) in the same process group; its pid goes to the trace
  linger              start a child (sleep 30) in a session of its own that keeps the inherited output open and
                      outlives the stub; its pid goes to the trace
Environment FAKE_XCALIBRE_TRACE=<file>: one JSON line per call with step, argv, cwd, pid, child, env (the whole
environment) and, for -lpe, cfg (the text of the -cfg file as latin-1, null when it cannot be read).
Environment FAKE_XCALIBRE_CFG_DIR=<folder>: the -cfg file is looked for from this folder, not from the current directory
(which it is when the variable is unset). This is a MODEL of the engineer's statement that `-cfg emir.cfg`, typed in the
verification folder, takes the emir.cfg at the top of the work area. How the wrapper finds it there is not known.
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
    if step not in ("cdl", "gds", "lpe"):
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
    cfg_dir = os.environ.get("FAKE_XCALIBRE_CFG_DIR", "")
    if step == "lpe":
        try:
            with open(os.path.join(cfg_dir, value("-cfg")), "rb") as fh:
                rec["cfg"] = fh.read().decode("latin-1")
        except OSError:
            rec["cfg"] = None
    trace = os.environ.get("FAKE_XCALIBRE_TRACE")
    if trace:
        with open(trace, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
    if do.get("edit-cfg", "-") == step or (step == "lpe" and do.get("edit-cfg") == ""):
        with open(os.path.join(cfg_dir, "emir.cfg"), "a") as fh:
            fh.write("EDITED: YES\n")
    if do.get("remove-cfg", "-") == step or (step == "lpe" and do.get("remove-cfg") == ""):
        os.unlink(os.path.join(cfg_dir, "emir.cfg"))
    print("fake_xcalibre: step %s" % step)
    print("fake_xcalibre: a line on stderr", file=sys.stderr)
    sys.stdout.flush()
    t_end = time.monotonic() + float(do.get("sleep") or 0)
    while time.monotonic() < t_end:
        time.sleep(0.02)

    cell = value("-cell")
    if step == "cdl":
        path = value("-s")
        data = ("* fake netlist\n.SUBCKT %s A B VDD VSS\nR1 A B 1\n.ENDS\n"
                % ("other_cell" if "wrong-subckt" in do else cell)).encode()
    elif step == "gds":
        path = value("-l")
        data = b"not a GDS file" if "bad-header" in do else HEADER + b"\x00\x04\x04\x00"
        if "compressed-gds" in do:
            data = gzip.compress(data)
    else:
        path, date = os.environ.get("FAKE_XCALIBRE_LPE_OUT", ""), os.environ.get("FAKE_XCALIBRE_LPE_DATE", "")
        if date:
            folder = os.path.join("LPE_RUNS", "%s_%s" % (cell, date))
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, path or "%s_%s_%sC%s.spf" % (
                cell, value("-corner"), value("-temp").replace("-", "m"), ".pwr" if "-cfg" in argv else ""))
        data = ("* fake extracted netlist\n.SUBCKT %s %s VDD VSS\n.ENDS\n"
                % (cell, "B A" if "swap-pins" in do else "A B")).encode()
    if path and os.path.exists(path) and "rewrite" not in do:
        print("fake_xcalibre: %s exists" % path)
    elif path and "no-output-" + step not in do:
        try:
            with open(path, "wb") as fh:
                fh.write(b"" if "empty-" + step in do else data)
        except OSError as e:
            print("fake_xcalibre: %s" % e, file=sys.stderr)
            return 1
    return int(do.get("exit-" + step) or 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
