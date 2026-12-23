#!/usr/bin/env python3
"""
fake_xa.py -- stub of the simulator for the EMIRTool tests (never a real tool).

fake_xa.py [format switch] DECK -o PREFIX -c FILE [...]: writes PREFIX.log, ending with the line
`fake_xa: run complete`, and, when an active line of the deck selects a net, PREFIX-<net>.rasim1. When the last line of
the deck that sets the waveform format asks for text, PREFIX.out, a supply current with two peaks. Its name and layout
are a model of what EMIRTool expects (wavefiles.py), not confirmed for the real tool. It creates no
directory: the tool has to. These names and texts are inventions of this stub, not those of the real tool.
Environment FAKE_XA, comma-separated directives:
  exit=<n>     exit code n (the files are written as usual)
  no-log       write no log                    old-log    leave the log as it is
  empty-log    write an empty log              no-done    the log lacks the last line
  long-log     200 kB of text behind the last line
  no-rasim     write no result file            sleep=<s>  sleep before writing
  half-wave    PREFIX.out ends in the middle of the transient, with a line without an end
Environment FAKE_XA_TRACE=<file>: one JSON line per call with argv, cwd, pid, env (the whole environment), deck and
ratcl (texts of the deck and of ra.ratcl in the current directory).
"""
import json
import os
import re
import sys
import time


def text(path):
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("latin-1")
    except OSError:
        return None


def text_waves(deck):
    """The last active setting of the waveform format asks for the text file."""
    form = ""
    for line in deck.split("\n"):
        if re.match(r"\.opt\w*\s.*\bpost\b", line, re.I):
            form = "post"
        m = re.match(r'\.option xa_cmd="set_waveform_option -format (\w+)"', line)
        form = m.group(1) if m else form
    return form == "out"


def waves(deck):
    """The transient of the deck: its sources, probed nodes and stop time in us."""
    from wavefiles import supply_run
    stop = float(re.search(r"^\.tran \S+ ([0-9.]+)u", deck, re.M).group(1))
    supplies = [(net.lower(), float(v)) for net, v in re.findall(r"^v\w+ (\S+) 0 dc=([0-9.]+)$", deck, re.M)]
    return supply_run(int(round(stop * 1000)), 1, supplies, [n.lower() for n in re.findall(r"isub\((\S+)\)", deck)])


def main(argv):
    do = dict(d.partition("=")[::2] for d in os.environ.get("FAKE_XA", "").split(","))
    prefix = argv[argv.index("-o") + 1]
    deck = text(argv[argv.index("-o") - 1])
    trace = os.environ.get("FAKE_XA_TRACE")
    if trace:
        with open(trace, "a") as fh:
            fh.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "pid": os.getpid(), "env": dict(os.environ),
                                 "deck": deck, "ratcl": text("ra.ratcl")}) + "\n")
    print("fake_xa: started")
    sys.stdout.flush()
    time.sleep(float(do.get("sleep") or 0))
    if deck is None or text(argv[argv.index("-c") + 1]) is None:
        print("fake_xa: an input file is missing", file=sys.stderr)
        return 1
    if "no-log" not in do and "old-log" not in do:
        with open(prefix + ".log", "w") as fh:
            if "empty-log" not in do:
                fh.write("fake_xa log\n" + ("" if "no-done" in do else "fake_xa: run complete\n"))
                if "long-log" in do:
                    fh.write("x" * 79 + "\n" + ("y" * 79 + "\n") * 2500)
    if text_waves(deck):
        data = waves(deck)
        with open(prefix + ".out", "w") as fh:
            fh.write(data[:len(data) // 2] + "1" if "half-wave" in do else data)
    if "no-rasim" not in do:
        for net in re.findall(r'^\.option xa_cmd="set_ra_net -selectnet (\S+)"', deck, re.M):
            with open("%s-%s.rasim1" % (prefix, net), "w") as fh:
                fh.write("fake\n")
    return int(do.get("exit") or 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
