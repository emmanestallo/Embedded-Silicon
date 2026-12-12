"""
cli.py -- command line of HSPICETool (argparse); the GUI is imported only when it is opened.

  hspice.py <netlist.sp> [--restore]     open the GUI (with an empty setup; --restore loads the saved one)
  hspice.py <netlist.sp> --deck          write the decks of all runs, print paths and problems
  hspice.py <netlist.sp> --run [-j N]    write the decks and run them without the GUI (a run whose setup
                                         repeats an analysis type has one deck and one job per part; the
                                         run passes only when all its parts pass)
  hspice.py --view <file-or-dir>...      open only the waveform viewer
  hspice.py --unchecked                  list the syntax not confirmed by the HSPICE reference
  hspice.py --selfcheck [--hspice "<command>"] [--workdir DIR] [-j N] [--mc] [--rf] [--pn] [--keep]
                                         run the generic RC check on the installed HSPICE and compare
                                         what the tool reads back with closed-form answers (PASS/FAIL)
Options: --setup <file.json> (default <netlist>.hspicetool.json; loaded at start), --restore (setup window: load
the saved setup file at start; without it the window starts with an empty setup), --theme dark|light, --version
Exit codes: 0 success, 1 problems or failed runs, 2 usage error, missing component or a netlist that is a deck
written by HSPICETool (deck.generated_deck_info; refused in every mode, nothing is written).
Output into a pipe whose reader has gone (`... | head -3`) is discarded from then on without a traceback; the
command itself goes on: --run waits for its simulations and keeps its own exit code (see _PipeGuard).
"""
import argparse
import os
import shlex
import sys

from . import __version__

__all__ = ["main", "build_parser"]


def build_parser():
    p = argparse.ArgumentParser(
        prog="hspice.py",
        description="HSPICETool: set up, run and view HSPICE simulations of a schematic-only netlist.",
        epilog="Without --deck/--run the GUI opens. The setup is stored beside the netlist as "
               "<netlist file>.hspicetool.json; decks and results go to <netlist dir>/output/<run>/.")
    p.add_argument("netlist", nargs="?", help="schematic netlist (.sp)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--deck", action="store_true", help="write the decks of all runs and print their paths")
    mode.add_argument("--run", action="store_true", help="write the decks and run them without the GUI")
    mode.add_argument("--view", nargs="+", metavar="FILE_OR_DIR", help="open only the waveform viewer")
    mode.add_argument("--unchecked", action="store_true",
                      help="print the analyses and templates whose syntax is not confirmed by the reference")
    mode.add_argument("--selfcheck", action="store_true",
                      help="hand-over check: simulate the generic RC example (no PDK) with HSPICE and compare "
                           "everything the tool reads back with closed-form answers; exit 0 PASS, 1 FAIL")
    p.add_argument("-j", "--jobs", type=int, default=0,
                   help="parallel simulator jobs for --run (default: the setup's parallel_jobs); "
                        "each job takes a licence")
    p.add_argument("--setup", metavar="FILE", help="setup file (default <netlist>.hspicetool.json)")
    p.add_argument("--restore", action="store_true",
                   help="setup window: load the saved setup file at start (without it the window starts empty; "
                        "Setup > Load Saved Setup loads it later)")
    p.add_argument("--theme", choices=("dark", "light"), help="GUI colour theme (default: the last one used)")
    p.add_argument("--version", action="version", version="HSPICETool %s" % __version__)
    sc = p.add_argument_group("selfcheck options")
    sc.add_argument("--hspice", metavar="COMMAND", default="hspice",
                    help="simulator command for --selfcheck (default: hspice); may be a full path or a wrapper")
    sc.add_argument("--workdir", metavar="DIR", default="hspicetool_selfcheck",
                    help="work directory of --selfcheck (default ./hspicetool_selfcheck); an existing directory "
                         "is used only when empty or made by an earlier selfcheck")
    sc.add_argument("--mc", action="store_true", help="--selfcheck: add the Monte Carlo check (30 samples)")
    sc.add_argument("--rf", action="store_true",
                    help="--selfcheck: add the HB and .LIN checks (needs the HSPICE RF licence)")
    sc.add_argument("--pn", action="store_true",
                    help="--selfcheck: add the phase-noise check (.HBOSC + .PHASENOISE of a van der Pol LC "
                         "oscillator at 27 and 125 C; needs the HSPICE RF licence)")
    sc.add_argument("--keep", action="store_true",
                    help="--selfcheck: keep the waveform and measure files after a PASS (always kept after a FAIL)")
    return p


def _missing_gui(module, err):
    name = getattr(err, "name", "") or ""
    if name.startswith("hspicetool"):
        print("HSPICETool: the %s module is not installed yet (%s). The command-line modes --deck, --run "
              "and --unchecked work without it." % (module, err), file=sys.stderr)
    else:
        print("HSPICETool: cannot import %s: %s\nInstall the GUI requirements: python3 -m pip install "
              "-r requirements.txt" % (module, err), file=sys.stderr)
    return 2


def _load(args):
    from .netlist import scan, NetlistError
    from .setup import Setup, SetupError, default_setup_path
    nl_path = os.path.abspath(args.netlist)
    setup_path = os.path.abspath(args.setup) if args.setup else default_setup_path(nl_path)
    try:
        netlist = scan(nl_path)
    except NetlistError as e:
        print("error: %s" % e, file=sys.stderr)
        return None
    try:
        if os.path.exists(setup_path):
            setup = Setup.load(setup_path)
        else:
            print("note: no setup file %s; using defaults" % setup_path)
            setup = Setup.new(nl_path)
    except SetupError as e:
        print("error: %s" % e, file=sys.stderr)
        return None
    if setup.netlist and os.path.abspath(setup.netlist) != nl_path:
        print("note: the setup was made for %s; using %s" % (setup.netlist, nl_path))
    setup.netlist = nl_path
    for w in setup.warnings:
        print("note: %s" % w)
    return netlist, setup


def _write_decks(netlist, setup):
    """Write every run's deck(s); returns (runs, [(run, part, path)] in run and part order, problems, notes)."""
    from .deck import expand_runs, build_deck, write_run
    runs = expand_runs(setup)
    problems, notes, written = [], [], []
    if not runs:
        problems.append("no run: every corner is disabled")
    for (wf, wl, wt) in netlist.warnings:
        notes.append("%s:%d: %s" % (os.path.basename(wf), wl, wt))
    for run in runs:
        res = build_deck(setup, netlist, run)
        paths = write_run(setup, netlist, run, deck=res)
        written += [(run, part, path) for part, path in zip(res.parts, paths)]
        problems += ["%s: %s" % (run.label, p) for p in res.problems]
        notes += ["%s: %s" % (run.label, n) for n in res.notes]
    # the same message for every run is printed once
    def dedupe(items):
        seen, out = set(), []
        for it in items:
            key = it.split(": ", 1)[1] if ": " in it else it
            if key not in seen:
                seen.add(key)
                out.append(it)
        return out
    return runs, written, dedupe(problems), dedupe(notes)


def _cmd_deck(args):
    loaded = _load(args)
    if loaded is None:
        return 1
    netlist, setup = loaded
    runs, written, problems, notes = _write_decks(netlist, setup)
    for run, part, path in written:
        print(path)
    for n in notes:
        print("note: %s" % n)
    for p in problems:
        print("problem: %s" % p)
    per = "" if len(written) == len(runs) else " for %d run(s)" % len(runs)
    if problems:
        print("FAIL: %d problem(s) in %d deck(s)%s" % (len(problems), len(written), per))
        return 1
    print("PASS: %d deck(s) written%s" % (len(written), per))
    return 0


def _cmd_run(args):
    from collections import OrderedDict
    from .deck import job_label
    from .runner import JobRunner, hspice_job
    loaded = _load(args)
    if loaded is None:
        return 1
    netlist, setup = loaded
    runs, written, problems, notes = _write_decks(netlist, setup)
    for n in notes:
        print("note: %s" % n)
    if problems:
        for p in problems:
            print("problem: %s" % p)
        print("FAIL: not started, %d problem(s) in the decks (fix them or run --deck to inspect)" % len(problems))
        return 1
    try:
        jobs = [hspice_job(setup.simulator, path, job_label(run.label, part)) for run, part, path in written]
    except ValueError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    n_par = args.jobs if args.jobs and args.jobs > 0 else setup.simulator.parallel_jobs
    print("running %d deck(s), %d at a time: %s" % (len(jobs), n_par,
                                                    " ".join(shlex.quote(a) for a in jobs[0].argv) if jobs else ""))
    width = max([len(j.label) for j in jobs] + [5])

    def on_event(ev):
        if ev.kind == "finished":
            r = ev.result
            line = "%-*s  %-11s %8.1f s  errors %d  warnings %d" % (width, ev.label, r.status, r.elapsed_s,
                                                                    r.n_errors, r.n_warnings)
            if r.status != "ok" and r.first_error:
                line += "  | " + r.first_error[:160]
            print(line)
            sys.stdout.flush()

    runner = JobRunner(n_par, output_events=False)
    results = runner.run_all(jobs, on_event)
    # a run passes only when every one of its decks (parts) passed
    run_ok = OrderedDict()
    for (run, _, _), r in zip(written, results):
        run_ok[run.label] = run_ok.get(run.label, True) and r.status == "ok"
    bad = sum(1 for ok in run_ok.values() if not ok)
    extra = ""
    if len(results) != len(run_ok):
        bad_jobs = sum(1 for r in results if r.status != "ok")
        extra = " (%d of %d jobs failed)" % (bad_jobs, len(results)) if bad else " (%d jobs)" % len(results)
    if bad:
        print("FAIL: %d of %d runs failed%s" % (bad, len(run_ok), extra))
        return 1
    print("PASS: %d/%d runs ok%s" % (len(run_ok), len(run_ok), extra))
    return 0


def _cmd_selfcheck(args):
    from .selfcheck import run
    if args.netlist:
        print("hspice.py: error: --selfcheck takes no netlist (it uses examples/rc_check/rc.sp)", file=sys.stderr)
        return 2
    return run(args.workdir, command=args.hspice, jobs=args.jobs if args.jobs and args.jobs > 0 else 1,
               mc=args.mc, rf=args.rf, keep=args.keep, pn=args.pn)


class _PipeGuard(object):
    """Proxy of sys.stdout for the command line. The first BrokenPipeError (the reader of a pipe has gone, e.g.
    `hspice.py --run | head -3`) points the stdout file descriptor at os.devnull and discards the rest of the
    output, so the command goes on to its normal end and exit code (the simulations of --run finish; Ctrl-C keeps
    its own behaviour) and Python's flush at exit raises nothing either."""

    def __init__(self, stream):
        self._stream = stream
        self.broken = False

    def write(self, text):
        if not self.broken:
            try:
                return self._stream.write(text)
            except BrokenPipeError:
                self._silence()
        return len(text)

    def flush(self):
        if not self.broken:
            try:
                self._stream.flush()
            except BrokenPipeError:
                self._silence()

    def _silence(self):
        self.broken = True
        try:
            fd = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(fd, self._stream.fileno())          # the buffered rest is flushed into /dev/null
            finally:
                os.close(fd)
        except (OSError, ValueError, AttributeError):       # not a real file (tests: io.StringIO)
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


def main(argv=None):
    """Entry point: the command's exit code. stdout is guarded against a closed pipe for the whole command."""
    real = sys.stdout
    guard = _PipeGuard(real)
    sys.stdout = guard
    try:
        return _main(argv)
    finally:
        guard.flush()
        if sys.stdout is guard:
            sys.stdout = real


def _main(argv):
    args = build_parser().parse_args(argv)
    if args.selfcheck:
        return _cmd_selfcheck(args)
    if args.unchecked:
        from .analyses import unchecked_report
        for line in unchecked_report():
            print(line)
        return 0
    if args.view:
        try:
            from .gui.viewer import main as viewer_main
        except ImportError as e:
            return _missing_gui("hspicetool.gui.viewer", e)
        argv = [os.path.abspath(p) for p in args.view] + (["--theme=%s" % args.theme] if args.theme else [])
        return viewer_main(argv) or 0          # viewer main(argv): paths and --theme=<name>
    if not args.netlist:
        build_parser().print_usage(sys.stderr)
        print("hspice.py: error: a netlist is required (or --view / --unchecked / --selfcheck)", file=sys.stderr)
        return 2
    if not os.path.isfile(args.netlist):
        print("error: netlist not found: %s" % os.path.abspath(args.netlist), file=sys.stderr)
        return 2
    from .deck import generated_deck_info, generated_deck_message
    origin = generated_deck_info(os.path.abspath(args.netlist))
    if origin is not None:                     # before anything is read or written, in every mode
        print("error: %s" % generated_deck_message(origin), file=sys.stderr)
        return 2
    if args.restore and (args.deck or args.run):
        print("hspice.py: error: --restore applies to the setup window only (--deck and --run always load the "
              "setup file)", file=sys.stderr)
        return 2
    if args.deck:
        return _cmd_deck(args)
    if args.run:
        return _cmd_run(args)
    try:
        from .gui.app import main as gui_main
    except ImportError as e:
        return _missing_gui("hspicetool.gui.app", e)
    setup_path = os.path.abspath(args.setup) if args.setup else None
    return gui_main(os.path.abspath(args.netlist), args.theme, setup_path, restore=args.restore) or 0
