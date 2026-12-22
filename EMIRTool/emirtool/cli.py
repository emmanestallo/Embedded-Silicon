"""
cli.py -- command line of EMIRTool (argparse); the GUI is imported only when it is opened.

  emir.py [SETUP]                        open the GUI
  emir.py [SETUP] --print                print the command of every selected step and the cfg text; write nothing
  emir.py [SETUP] --write-cfg [--force]  write only the cfg file
  emir.py [SETUP] --extract [--steps cdl,gds,lpe] [--force]
                                         run without the GUI: each command when it starts, the check lines of each
                                         step, then one final line (EXTRACT PASS | FAIL | UNVERIFIED)
  emir.py --unchecked                    list every switch and cfg key that is not confirmed
GUI only: --theme dark|light (remembered).
Overrides for all modes: --workdir --lib --cell --xcalibre --lpe-output (saved only by an edit in the GUI).
SETUP is by default emirtool.json in the current directory; without that file the registry defaults are used.

--write-cfg and --extract store the hash of the cfg file they wrote in the setup file (nothing else changes in it),
so that the tool recognizes its own file the next time.
Exit codes: 0 success (--extract: every step 'ok'), 1 problems or a step that is not 'ok', 2 usage error or no GUI.
Tool assumed: the in-house wrapper `xcalibre` (version unknown, every switch unchecked).
"""
import argparse
import os
import signal
import sys

from . import __version__
from . import xcalibre as X

__all__ = ["main", "build_parser"]

_OVERRIDES = ("workdir", "lib", "cell", "xcalibre", "lpe_output")      # option dest = Extraction field


def _steps(text):
    names = [t.strip() for t in text.split(",") if t.strip()]
    bad = [n for n in names if n not in X.STEPS]
    if bad or not names:
        raise argparse.ArgumentTypeError("%r: give a comma-separated list of %s" % (text, ", ".join(X.STEPS)))
    return names


def build_parser():
    p = argparse.ArgumentParser(
        prog="emir.py", allow_abbrev=False,
        description="EMIRTool: parasitic extraction with xcalibre for the PrimeSim XA EM/IR flow.",
        epilog="Without a mode the GUI opens. Exit codes: 0 success, 1 problems or a step that is not ok, "
               "2 usage error.")
    p.add_argument("setup", nargs="?", metavar="SETUP", help="setup file (default: emirtool.json here)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--print", action="store_true", dest="show",
                      help="print the command of every selected step and the cfg text; write nothing")
    mode.add_argument("--write-cfg", action="store_true", help="write only the cfg file")
    mode.add_argument("--extract", action="store_true", help="run the selected steps without the GUI")
    mode.add_argument("--unchecked", action="store_true", help="list the switches and cfg keys not confirmed")
    p.add_argument("--steps", type=_steps, metavar="LIST",
                   help="steps for --extract and --print, e.g. cdl,gds (default: the ones selected in the setup)")
    p.add_argument("--force", action="store_true",
                   help="--extract, --write-cfg: replace a cfg file that this tool did not write")
    p.add_argument("--theme", choices=("dark", "light"), help="colour theme of the GUI (default: the last one used)")
    o = p.add_argument_group("overrides of the setup (saved only by an edit in the GUI)")
    o.add_argument("--workdir", metavar="DIR", help="directory the commands are started in")
    o.add_argument("--lib", metavar="NAME", help="library")
    o.add_argument("--cell", metavar="NAME", help="cell")
    o.add_argument("--xcalibre", metavar="COMMAND", help="command, full path or wrapper with arguments")
    o.add_argument("--lpe-output", metavar="PATTERN", help="file the LPE step is expected to write (path or glob)")
    p.add_argument("--version", action="version", version="EMIRTool %s" % __version__)
    return p


def _overrides(args):
    out = dict((k, getattr(args, k)) for k in _OVERRIDES if getattr(args, k) is not None)
    if "workdir" in out:
        out["workdir"] = os.path.abspath(os.path.expanduser(out["workdir"]))
    return out


def _load(args):
    """(setup, cfg path of the setup before the overrides or None); raises SetupError."""
    from .extract import ExtractError, cfg_path
    from .setup import Setup, default_setup_path
    path = os.path.abspath(args.setup) if args.setup else default_setup_path()
    own = None
    if os.path.lexists(path):
        setup = Setup.load(path)
        try:
            own = cfg_path(setup.extraction)
        except ExtractError:
            pass                                      # reported by the validation
    else:
        print("note: no setup file %s: using the defaults" % path)
        setup = Setup.new(path)
    for k, v in _overrides(args).items():
        setattr(setup.extraction, k, v)
    return setup, own


def _report(problems, warnings):
    for w in warnings:
        print("warning: %s" % w)
    for p in problems:
        print("problem: %s" % p)


def _write_cfg(setup, own, force):
    """write_cfg and the ownership hash into the setup file; returns the path. Raises ExtractError, OSError."""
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


def _cmd_print(args, setup):
    from .extract import ExtractError, cfg_path, cfg_state, cfg_text, command_line, selected_steps, step_command, \
        validate
    ex = setup.extraction
    problems, warnings = validate(ex, args.steps)
    _report(problems, warnings)
    print("work directory: %s" % ex.workdir)
    for step in selected_steps(ex, args.steps):
        try:
            print("%s: %s" % (step, command_line(step_command(ex, step))))
        except ExtractError as e:
            print("%s: no command (%s)" % (step, e))
    try:
        print("cfg file: %s (%s)" % (cfg_path(ex), cfg_state(ex)))
    except ExtractError as e:
        print("cfg file: %s" % e)
    sys.stdout.write(cfg_text(ex))
    return 1 if problems else 0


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


def _cmd_extract(args, setup, own):
    from .extract import CfgForeignError, ExtractError, build_run, selected_steps, summary, validate
    from .runner import JobRunner
    ex = setup.extraction
    steps = selected_steps(ex, args.steps)
    problems, warnings = validate(ex, steps)
    _report(problems, warnings)
    if problems:
        print("EXTRACT FAIL: not started, %d problem(s)" % len(problems))
        return 1
    try:
        if "lpe" in steps:
            _write_cfg(setup, own, args.force)
        jobs = build_run(ex, steps, setup.path if os.path.exists(setup.path) else "")
    except CfgForeignError as e:
        print("EXTRACT FAIL: not started, %s (--force replaces it)" % e)
        return 1
    except (ExtractError, OSError) as e:
        print("EXTRACT FAIL: not started, %s" % e)
        return 1

    def on_event(ev):
        if ev.kind == "started":
            print("[%s] %s" % (ev.label, ev.text))
        elif ev.kind == "output":                     # only notes of the tool: console output goes to the log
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
    results = JobRunner(output_events=False).run_all(jobs, on_event, chain=True)
    state, text = summary(jobs, results)
    print(text)
    return 0 if state == "PASS" else 1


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
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.force and not (args.extract or args.write_cfg):
        parser.error("--force applies to --extract and --write-cfg")
    if args.steps and not (args.extract or args.show):
        parser.error("--steps applies to --extract and --print")
    if args.unchecked:
        for line in X.unchecked_report():
            print(line)
        return 0
    if not (args.show or args.write_cfg or args.extract):
        return _cmd_gui(args)
    if args.setup and not os.path.isfile(args.setup):
        parser.error("setup file not found: %s" % os.path.abspath(args.setup))
    from .setup import SetupError
    try:
        setup, own = _load(args)
    except SetupError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    if args.show:
        return _cmd_print(args, setup)
    if args.write_cfg:
        return _cmd_write_cfg(args, setup, own)
    return _cmd_extract(args, setup, own)
