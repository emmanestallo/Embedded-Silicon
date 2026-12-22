#!/usr/bin/env python3
"""
fake_vcd2vec.py -- stub of the vector conversion for the EMIRTool tests (never a real tool).

fake_vcd2vec.py -nvcd FILE -nsig FILE -nvec FILE: both inputs must exist; writes a small text file at -nvec.
Environment FAKE_VCD2VEC, comma-separated: exit=<n>, no-output, empty. FAKE_VCD2VEC_TRACE=<file>: one JSON line per
call with argv, cwd, env (the whole environment) and the text of the signal file.
"""
import json
import os
import sys


def main(argv):
    def value(name):
        return argv[argv.index(name) + 1] if name in argv else ""
    do = dict(d.partition("=")[::2] for d in os.environ.get("FAKE_VCD2VEC", "").split(","))
    try:
        with open(value("-nsig")) as fh:
            sig = fh.read()
        open(value("-nvcd")).close()
    except OSError as e:
        print("fake_vcd2vec: %s" % e, file=sys.stderr)
        return 1
    trace = os.environ.get("FAKE_VCD2VEC_TRACE")
    if trace:
        with open(trace, "a") as fh:
            fh.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "env": dict(os.environ), "sig": sig}) + "\n")
    print("fake_vcd2vec: converted")
    if "no-output" not in do:
        with open(value("-nvec"), "w") as fh:
            fh.write("" if "empty" in do else "; fake vector file\n")
    return int(do.get("exit") or 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
