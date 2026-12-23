"""
cli.py -- command line of EMIRTool (argparse); the GUI is imported only when it is opened.

  emir.py [SETUP]                        open the GUI
  emir.py [SETUP] --print [--steps LIST] print the commands and file texts of the preprocessing; write nothing
  emir.py [SETUP] --write-cfg [--force]  write only the cfg file
  emir.py [SETUP] --prep [--steps LIST] [--force] [--overwrite]
                                         run the preprocessing without the GUI: each command when it starts, the
                                         check lines of each step, then one final line (PREP PASS | FAIL | UNVERIFIED);
                                         --extract is the former name
  emir.py [SETUP] --print-run            print the deck, the xa command, the window line and the values read from the
                                         XA command file; write nothing
  emir.py [SETUP] --run [--force]        the XA run, ends with RUN PASS | FAIL | UNVERIFIED
  emir.py --scopes VCD                   print the scope paths of a VCD file and their types
  emir.py [SETUP] --libs                 print the libraries of the libraries folder and their number (libscan.py)
  emir.py [SETUP] --cells LIB            print the cells of a library with their views, and their number
  emir.py [SETUP] --results [DIR]        read the EM/IR result tables of a folder (default: the output folder of the
                                         last run): columns, rows, notes and summary of each, then RESULTS PASS | FAIL
  emir.py --unchecked                    list every switch, command, key and column title that is not confirmed
  emir.py --qt-report                    why Qt starts or does not start on this machine (gui/qtreport.py)
  emir.py make-subckt | make-sig ...     two preprocessing steps by hand (internal.py)
GUI only: --theme dark|light (remembered).
Overrides for all modes: --workarea (or --workdir) --verif-dir --lib-dir --rundir --lib --cell --xcalibre
--target-pwra yes|no (one row of the cfg table) --spf --mode (saved only by an edit in the GUI). --workarea is seen
from the current directory, the other folders from the work area.
SETUP is by default emirtool.json in the current directory; without that file the registry defaults are used.

--prep writes the cfg file and passes it to the extraction only when that row is YES; --write-cfg writes it in any
case. Both store the hash of the cfg file they wrote in the setup file (nothing else changes in it), so that the tool
recognizes its own file the next time.
--prep starts nothing when a result file of a selected extraction step exists, because the wrapper would leave it as it
is; with --overwrite each of them is deleted right before its step. --force and --overwrite do not imply each other.
Exit codes: 0 success (--prep, --run: every step 'ok'), 1 problems or a step that is not 'ok', 2 usage error or no
GUI. Tools assumed: see the registries xcalibre.py, vcd2vec.py and xa.py.
"""
import argparse
import os
import signal
import sys
import time

from . import __version__, internal
from . import extract as E
from . import libscan as S
from . import prep as P
from . import vcd2vec as V
from . import xa as XA
from . import xcalibre as X
from .gui import qtreport
from .setup import REMOVED_STEP, REMOVED_TEXT, Run

__all__ = ["main", "build_parser"]

# option dest -> setup field
_OVERRIDES = {"workdir": "workdir", "verif_dir": "verif_dir", "lib_dir": "lib_dir", "lib": "lib",
              "cell": "cell", "xcalibre": "xcalibre", "spf": "spf_file",
              "target_pwra": "target_pwra", "rundir": "run.rundir", "mode": "run.mode"}


def _steps(text):
    names = [t.strip() for t in text.split(",") if t.strip()]
    if REMOVED_STEP in names:
        raise argparse.ArgumentTypeError(REMOVED_TEXT)
    bad = [n for n in names if n not in P.STEPS]
    if bad or not names:
        raise argparse.ArgumentTypeError("%r: give a comma-separated list of %s" % (text, ", ".join(P.STEPS)))
    return names


def build_parser():
    p = argparse.ArgumentParser(
        prog="emir.py", allow_abbrev=False,
        description="EMIRTool: preprocessing (extraction, instance, signal and vector files) and run of the "
                    "PrimeSim XA EM/IR flow.",
        epilog="Without a mode the GUI opens. Exit codes: 0 success, 1 problems or a step that is not ok, "
               "2 usage error.")
    p.add_argument("setup", nargs="?", metavar="SETUP", help="setup file (default: emirtool.json here)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--print", action="store_true", dest="show",
                      help="print the commands and file texts of the preprocessing steps; write nothing")
    mode.add_argument("--print-run", action="store_true",
                      help="print the deck, the xa command and what is read from the control files; write nothing")
    mode.add_argument("--write-cfg", action="store_true", help="write only the cfg file")
    mode.add_argument("--prep", "--extract", action="store_true", dest="prep",
                      help="run the selected preprocessing steps without the GUI")
    mode.add_argument("--run", action="store_true", help="start the XA run without the GUI")
    mode.add_argument("--scopes", metavar="VCD", help="print the scope paths of a VCD file")
    mode.add_argument("--libs", action="store_true", help="print the libraries of the libraries folder")
    mode.add_argument("--cells", metavar="LIB", help="print the cells of a library and the names of their views")
    mode.add_argument("--results", nargs="?", const="", metavar="DIR",
                      help="read the EM/IR result tables (.ascii) of a folder and print a summary of each; without DIR "
                           "the output folder of the last run of the setup")
    mode.add_argument("--unchecked", action="store_true", help="list what is not confirmed about the tools")
    mode.add_argument("--qt-report", action="store_true",
                      help="print why the window opens or does not open on this machine; needs no display")
    p.add_argument("--steps", type=_steps, metavar="LIST",
                   help="steps for --prep and --print, of %s (default: the ones selected in the setup)"
                        % ",".join(P.STEPS))
    p.add_argument("--force", action="store_true",
                   help="--prep, --write-cfg, --run: replace a file that this tool did not write, use an output "
                        "directory that holds files")
    p.add_argument("--overwrite", action="store_true",
                   help="--prep: delete an existing CDL, GDS or power SPF file right before the step that writes it; "
                        "xcalibre does not rewrite an existing file")
    p.add_argument("--theme", choices=("dark", "light"), help="colour theme of the GUI (default: the last one used)")
    o = p.add_argument_group("overrides of the setup (saved only by an edit in the GUI)")
    o.add_argument("--workdir", "--workarea", metavar="DIR",
                   help="work area: holds the verification folder and the EMIR folder")
    o.add_argument("--verif-dir", metavar="DIR",
                   help="folder the extraction commands are started in, seen from the work area; must exist")
    o.add_argument("--lib-dir", metavar="DIR",
                   help="folder whose libraries and cells are listed, seen from the work area; empty: no lists")
    o.add_argument("--lib", metavar="NAME", help="library")
    o.add_argument("--cell", metavar="NAME", help="cell")
    o.add_argument("--xcalibre", metavar="COMMAND", help="command, full path or wrapper with arguments")
    o.add_argument("--target-pwra", choices=("yes", "no"),
                   help="row %s of the cfg table: with yes the extraction gets the cfg file and writes the power SPF "
                        "file, with no it runs without it and writes the SPF file" % X.PWRA_KEY)
    o.add_argument("--spf", "--lpe-output", dest="spf", metavar="PATTERN",
                   help="power SPF file the extraction writes with the cfg file (path or glob; {date} is a run date, "
                        "eight digits); of several matches the one modified last is used")
    o.add_argument("--rundir", metavar="DIR",
                   help="EMIR folder, in which xa is started, seen from the work area; {cell} and {lib} are replaced "
                        "(in a shell in quotes: '%s', the value of a new setup)" % Run().rundir)
    o.add_argument("--mode", choices=XA.MODES, help="deck of the XA run")
    p.add_argument("--version", action="version", version="EMIRTool %s" % __version__)
    return p


def _overrides(args):
    out = dict((k, getattr(args, o)) for o, k in _OVERRIDES.items() if getattr(args, o) is not None)
    if out.get("workdir"):
        out["workdir"] = os.path.abspath(os.path.expanduser(out["workdir"]))
    if "target_pwra" in out:
        out["target_pwra"] = out["target_pwra"] == "yes"
    return out


def _load(args, notes=None):
    """(setup, cfg path of the setup before the overrides or None); raises SetupError. notes: stream of the notes,
    default sys.stdout."""
    from .extract import ExtractError, cfg_path
    from .setup import Setup, default_setup_path
    path = os.path.abspath(args.setup) if args.setup else default_setup_path()
    own = None
    if os.path.lexists(path):
        setup = Setup.load(path)
        for line in setup.notes:
            print("note: %s" % line, file=notes)
        try:
            own = cfg_path(setup.extraction)
        except ExtractError:
            pass                                      # reported by the validation
    else:
        print("note: no setup file %s: using the defaults" % path, file=notes)
        setup = Setup.new(path)
    setup.apply(_overrides(args))
    return setup, own


def _report(problems, warnings):
    for w in warnings:
        print("warning: %s" % w)
    for p in problems:
        print("problem: %s" % p)


def _write_cfg(setup, own, force):
    """extract.write_cfg and the ownership hash into the setup file; returns the path. Raises ExtractError, OSError."""
    from .extract import write_cfg
    from .setup import Setup, SetupError
    path = write_cfg(setup.extraction, force)
    if own == path:                                   # not for a cfg file that only the overrides point to
        try:
            saved = Setup.load(setup.path)            # without the overrides
            if saved.extraction.cfg_written_sha256 != setup.extraction.cfg_written_sha256:
                saved.extraction.cfg_written_sha256 = setup.extraction.cfg_written_sha256
                saved.save()
        except SetupError as e:
            print("warning: the hash of the cfg file is not stored, a later change of the cfg will need --force: "
                  "%s" % e)
    return path


def _print_folders(setup):
    for title, (_, path, state) in zip(P.FOLDER_TITLES, P.folders(setup)):
        print("%s: %s" % (title, "%s (%s)" % (path, state) if path else state))


def _cmd_print(args, setup):
    from .core import FlowError, command_line
    problems, warnings = P.validate(setup, args.steps)
    _report(problems, warnings)
    _print_folders(setup)
    for step in P.selected_steps(setup, args.steps):
        try:
            if step == "sig":
                for line in P.ciw_lines(setup):
                    print("sig: type in the Virtuoso CIW: %s" % line)
            print("%s (in %s): %s" % (step, P.step_dir(setup, step), command_line(P.step_command(setup, step))))
        except FlowError as e:
            print("%s: no command (%s)" % (step, e))
    for t in P.targets(setup, args.steps):
        print("%s: %s" % (t.step, t.refusal() or "%s exists (%s), and %s: --prep needs --overwrite" % (
            t.path, t.detail(), X.NO_REWRITE)))
    steps, ex = P.selected_steps(setup, args.steps), setup.extraction
    for field, label in E.RESULTS.items():
        if ("lpe" in steps and field in E.result_fields(ex)) or ("subckt" in steps and field == "spf_file"):
            print("%s: %s" % (label.replace("Power", "power"), E.spf_line(ex, field)))
    if "lpe" in steps:
        print("cfg file %s" % E.cfg_use(ex))
    for item in P.file_texts(setup, args.steps):
        what = "cfg file" if item.step == "lpe" else P.TITLES[item.step].lower()
        print("%s: %s" % (what, "%s (%s)" % (item.path, item.state) if item.path else item.state))
        sys.stdout.write(item.text or "")
    return 1 if problems else 0


def _cmd_print_run(args, setup):
    from . import xarun
    from .core import command_line
    problems, warnings = xarun.validate(setup)
    _report(problems, warnings)
    p = xarun.plan(setup)
    for e in p.errors:
        if e not in "\n".join(str(x) for x in problems):
            print("problem: %s" % e)
    for i in xarun.confirmations(setup):
        print("needs --force: %s" % i)
    _print_folders(setup)
    if not p.rundir:
        return 1
    for name, value in p.env.items():
        print("environment: %s=%s" % (name, value))
    print("deck: %s (%s)" % (p.deck_path, p.deck_state))
    sys.stdout.write(p.deck_text)
    print("power SPF file: %s" % E.spf_line(setup.extraction))
    print("command: %s" % (command_line(p.argv) if p.argv else "none"))
    if p.windows:
        print("old line: %s" % p.windows[0].strip())
        print("new line: %s" % p.windows[1].strip())
    elif p.ratcl is not None:
        print("window line in force: %s" % ("; ".join(p.ratcl.windows) or "none"))
    print("%s: %s" % (setup.run.xa_cfg, xarun.in_force(p.xa_cfg)))
    return 1 if problems or p.errors else 0


def _cmd_write_cfg(args, setup, own):
    from .extract import CfgForeignError, ExtractError, validate_cfg
    problems, warnings = validate_cfg(setup.extraction)
    _report(problems, warnings)
    if problems:
        print("CFG FAIL: not written, %d problem(s)" % len(problems))
        return 1
    try:
        path = _write_cfg(setup, own, args.force)
    except CfgForeignError as e:
        print("CFG FAIL: %s (--force replaces it)" % e)
        return 1
    except (ExtractError, OSError) as e:
        print("CFG FAIL: %s" % e)
        return 1
    print("CFG PASS: %d keys in %s" % (len(setup.extraction.cfg), path))
    return 0


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def _cmd_prep(args, setup, own):
    from .core import FlowError
    try:
        steps = P.selected_steps(setup, args.steps)
        problems, warnings = P.validate(setup, steps)
        _report(problems, warnings)
        if problems:
            print("PREP FAIL: not started, %d problem(s)" % len(problems))
            return 1
        asked = [] if args.force else P.confirmations(setup, steps)
        found = P.targets(setup, steps)
        stuck = [t.refusal() for t in found if t.why]
        old = [] if args.overwrite else [t for t in found if not t.why]
        for i in asked:
            print("needs --force: %s" % i)
        for t in old:
            print("needs --overwrite: %s (%s)" % (t.path, t.detail()))
        why = stuck + ["%s (--force replaces it)" % i for i in asked[:1]]
        if old:
            why.append("%s, and %d file%s already there (--overwrite deletes %s first)" % (
                (X.NO_REWRITE, len(old)) + ((" is", "it") if len(old) == 1 else ("s are", "them"))))
        if why:
            print("PREP FAIL: not started, %s" % "; ".join(why))
            return 1
        if P.uses_cfg(setup, steps):
            _write_cfg(setup, own, args.force)
        jobs = P.build_run(setup, steps, setup.path if os.path.exists(setup.path) else "", args.force, found)
    except (FlowError, OSError) as e:
        print("PREP FAIL: not started, %s" % e)
        return 1
    state, text = P.summary(jobs, _run_jobs(jobs))
    print(text)
    return 0 if state == "PASS" else 1


def _cmd_run(args, setup):
    from . import xarun
    from .core import FlowError
    try:
        problems, warnings = xarun.validate(setup)
        _report(problems, warnings)
        if problems:
            print("RUN FAIL: not started, %d problem(s)" % len(problems))
            return 1
        asked = xarun.confirmations(setup)
        if asked and not args.force:
            for i in asked:
                print("needs --force: %s" % i)
            print("RUN FAIL: not started, %s (--force does it)" % asked[0])
            return 1
        start = xarun.prepare(setup, args.force)
        for line in start.notes:
            print(line)
        job = xarun.build_job(setup, start, setup.path if os.path.exists(setup.path) else "")
    except (FlowError, OSError) as e:
        print("RUN FAIL: not started, %s" % e)
        return 1
    state, text = xarun.summary(job, _run_jobs([job])[0])
    print(text)
    return 0 if state == "PASS" else 1


def _run_jobs(jobs):
    """Results of the jobs, run one after another; commands and check lines go to the console."""
    from .runner import JobRunner

    def on_event(ev):
        if ev.kind in ("started", "output"):          # output: only notes of the tool, the console goes to the log
            print("[%s] %s" % (ev.label, ev.text))
        elif ev.kind == "finished":
            for c in ev.result.checks:
                print(c.line())
            print("[%s] %s, %.1f s" % (ev.label, ev.result.status, ev.result.elapsed_s))
        sys.stdout.flush()

    # The commands run in process groups of their own: a closed terminal or a kill of this program must stop them
    # as Ctrl+C does. A signal that is ignored (nohup) stays ignored.
    for name in ("SIGTERM", "SIGHUP"):
        if signal.getsignal(getattr(signal, name)) == signal.SIG_DFL:
            signal.signal(getattr(signal, name), _interrupt)
    return JobRunner(output_events=False).run_all(jobs, on_event, chain=True)


def _cmd_scopes(path):
    from .core import FlowError
    from .signals import vcd_scopes
    try:
        scopes = vcd_scopes(path)
    except FlowError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    for name, kind in scopes:
        print("%s\t%s" % (name, kind))
    return 0


def _cmd_list(args, setup):
    """--libs and --cells: names on stdout, one per line, then the number, the folder and the time of reading it."""
    if args.cells is not None:
        setup.apply({"lib": args.cells})
    t0 = time.perf_counter()
    found = S.libraries(setup.extraction) if args.libs else S.cells(setup.extraction)
    ms = (time.perf_counter() - t0) * 1e3
    if found.why:
        path = S.folder(setup.extraction)
        print("error: %s%s%s" % ("" if args.libs else "library %r: " % args.cells, found.why,
                                 " (%s)" % path if path else ""), file=sys.stderr)
        return 1
    for name in found.names:
        print(name if args.libs else "%s\t%s" % (name, " ".join(S.listing(found.paths[name]).names) or "(no views)"))
    what = "librar%s" % ("y" if len(found.names) == 1 else "ies") if args.libs else \
        "cell%s in library %s" % ("" if len(found.names) == 1 else "s", args.cells)
    print("%d %s, folder %s, read in %.0f ms" % (len(found.names), what, found.path, ms))
    return 0


def _cmd_results(folder):
    from .results import check

    def out(line):
        print(line)
        sys.stdout.flush()
    return 0 if check(folder, out) else 1


def _cmd_last_results(setup):
    from .core import FlowError
    from .results import default_folder
    try:
        folder = default_folder(setup)
    except FlowError as e:
        print("RESULTS FAIL: %s" % e)
        return 1
    return _cmd_results(folder)


def _cmd_gui(args):
    from .gui.app import main as gui_main             # imports Qt only when it is called
    from .setup import default_setup_path
    return gui_main(os.path.abspath(args.setup) if args.setup else default_setup_path(), _overrides(args), args.theme)


class _PipeGuard(object):
    """Proxy of sys.stdout: after the first write error (the reader of a pipe or the terminal has gone) the rest of
    the output is discarded, so that a run goes on to its normal end and exit code."""

    def __init__(self, stream):
        self._stream = stream
        self.broken = False

    def write(self, text):
        if not self.broken:
            try:
                return self._stream.write(text)
            except OSError:
                self._silence()
        return len(text)

    def flush(self):
        if not self.broken:
            try:
                self._stream.flush()
            except OSError:
                self._silence()

    def _silence(self):
        self.broken = True
        try:
            fd = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(fd, self._stream.fileno())    # the buffered rest is flushed into /dev/null
            finally:
                os.close(fd)
        except (OSError, ValueError, AttributeError):  # not a real file (tests: io.StringIO)
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


def main(argv=None):
    """Entry point: the command's exit code."""
    real = sys.stdout
    guard = _PipeGuard(real)
    sys.stdout = guard
    try:
        return _main(argv)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 1
    finally:
        guard.flush()
        sys.stdout = real


def _main(argv):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in internal.COMMANDS:
        return internal.main(argv)
    if len(argv) == 2 and argv[0] == qtreport.CHILD:
        return qtreport.child(argv[1])
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.force and not (args.prep or args.write_cfg or args.run):
        parser.error("--force applies to --prep, --write-cfg and --run")
    if args.overwrite and not args.prep:
        parser.error("--overwrite applies to --prep")
    if args.steps and not (args.prep or args.show):
        parser.error("--steps applies to --prep and --print")
    if args.unchecked:
        from .asciimap import unchecked_report
        for line in (X.unchecked_report() + [""] + V.unchecked_report() + [""] + XA.unchecked_report() + [""]
                     + S.unchecked_report() + [""] + unchecked_report()):
            print(line)
        return 0
    if args.qt_report:
        return qtreport.report()
    if args.scopes is not None:
        return _cmd_scopes(args.scopes)
    listing = args.libs or args.cells is not None
    if args.results:
        return _cmd_results(args.results)
    results = args.results is not None                # of the last run: needs the setup
    if not (args.show or args.write_cfg or args.prep or args.print_run or args.run or listing or results):
        return _cmd_gui(args)
    if args.setup and not os.path.isfile(args.setup):
        parser.error("setup file not found: %s" % os.path.abspath(args.setup))
    from .setup import SetupError
    try:
        setup, own = _load(args, sys.stderr if listing else None)
    except SetupError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    if listing:
        return _cmd_list(args, setup)
    if results:
        return _cmd_last_results(setup)
    if args.show:
        return _cmd_print(args, setup)
    if args.write_cfg:
        return _cmd_write_cfg(args, setup, own)
    if args.print_run:
        return _cmd_print_run(args, setup)
    if args.run:
        return _cmd_run(args, setup)
    return _cmd_prep(args, setup, own)
