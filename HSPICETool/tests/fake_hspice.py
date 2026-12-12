#!/usr/bin/env python3
"""
fake_hspice.py -- simulator stub for the HSPICETool tests (never a real simulator).

Usage like HSPICE:  fake_hspice.py -i <deck>.sp -o <root> [-mt N] [other args ignored]

Behaviour is set by comment lines in the deck:
  * FAKE: sleep <s>        sleep s seconds before finishing
  * FAKE: fail             write a .lis with an **error** line (exit code 0)
  * FAKE: fail-deck <name> as fail, but only for the deck file named <name> (e.g. amp__p2.sp: one part
                           of a run whose decks share the extra lines)
  * FAKE: exit <n>         exit with code n (a normal .lis is still written)
  * FAKE: exit <n> no-lis  exit with code n and write no .lis
  * FAKE: no-lis           write no .lis (exit 0)
  * FAKE: no-concluded     .lis without the 'job concluded' line
  * FAKE: warn <n>         n **warning** lines
  * FAKE: spawn-child      start a child process (sleep 60) in the same process group and
                           write its pid to <root>.child.pid
  * FAKE: demo [seed]      also write the synthetic result set of
                           hspicetool.results.synth.demo_run(<run dir>, <stem>, seed, deck=False),
                           seed an integer (default 0): ASCII waveform files <stem>.tr0 (RC step),
                           .tr1 (30-sample Monte Carlo), .ac0, .sw0, .hb0, .pn0, measure files
                           <stem>.mt0/.mt1/.ma0/.ms0 and a listing, all closed-form synthetic data
                           (for GUI tests, demos and screenshots). Result files only: the deck
                           <stem>.sp of the run directory is left as it is, and the .lis it writes
                           is then replaced by the stub's own listing below.
  * FAKE: ignore-term      ignore SIGTERM (only SIGKILL ends the stub; for the stop tests)
Without `demo` the stub writes no waveform or measure file, only the .lis (and the child pid file).
Environment FAKE_HSPICE_TRACE=<file>: append "start <pid> <time>" / "end <pid> <time>" lines
(for the parallel-limit test).
"""
import os
import signal
import subprocess
import sys
import time


def trace(what):
    path = os.environ.get("FAKE_HSPICE_TRACE")
    if path:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, ("%s %d %.6f\n" % (what, os.getpid(), time.time())).encode())
        finally:
            os.close(fd)


def main(argv):
    deck, root, mt = None, None, None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "-i" and i + 1 < len(argv):
            deck = argv[i + 1]
            i += 2
        elif a == "-o" and i + 1 < len(argv):
            root = argv[i + 1]
            i += 2
        elif a == "-mt" and i + 1 < len(argv):
            mt = argv[i + 1]
            i += 2
        else:
            i += 1
    if deck is None:
        print("fake_hspice: no input file (-i)", file=sys.stderr)
        return 1
    if root is None:
        root = os.path.splitext(deck)[0]
    if root.endswith(".lis"):
        root = root[:-4]
    try:
        with open(deck, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as e:
        print("fake_hspice: cannot open %s: %s" % (deck, e), file=sys.stderr)
        return 1
    directives = []
    for line in text.splitlines():
        s = line.strip()
        if s.upper().startswith("* FAKE:"):
            directives.append(s[7:].split())
    trace("start")
    print("fake_hspice: input %s output %s threads %s" % (deck, root, mt))
    sys.stdout.flush()
    sleep, fail, exit_code, lis, concluded, warns, child = 0.0, False, 0, True, True, 0, False
    demo = None
    for d in directives:
        if not d:
            continue
        k = d[0].lower()
        if k == "sleep":
            sleep = float(d[1])
        elif k == "fail":
            fail = True
        elif k == "fail-deck":
            fail = fail or (len(d) > 1 and os.path.basename(deck) == d[1])
        elif k == "exit":
            exit_code = int(d[1])
            if "no-lis" in d[2:]:
                lis = False
        elif k == "no-lis":
            lis = False
        elif k == "no-concluded":
            concluded = False
        elif k == "warn":
            warns = int(d[1])
        elif k == "spawn-child":
            child = True
        elif k == "demo":
            demo = int(d[1]) if len(d) > 1 else 0
        elif k == "ignore-term":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if child:
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        with open(root + ".child.pid", "w") as fh:
            fh.write(str(p.pid))
    if sleep:
        t_end = time.time() + sleep
        while time.time() < t_end:
            time.sleep(0.05)
    if demo is not None:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from hspicetool.results.synth import demo_run
        demo_run(os.path.dirname(os.path.abspath(root)), os.path.basename(root), demo, deck=False)
    if lis:
        with open(root + ".lis", "w") as fh:
            fh.write(" ****** fake HSPICE -- not a simulator ******\n")
            fh.write(" Input File: %s\n" % deck)
            for n in range(warns):
                fh.write(" **warning** fake warning %d\n" % (n + 1))
            if fail:
                fh.write(" **error** fake failure requested by the deck\n")
            if concluded:
                fh.write("          ***** job concluded\n")
    print("fake_hspice: done")
    trace("end")
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
