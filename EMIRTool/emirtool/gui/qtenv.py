"""
qtenv.py -- the environment of the window and the one of the tools it starts. No Qt import: the runner uses it too.

The Qt libraries of the PyQt5 wheel find each other through DT_RUNPATH, which the dynamic linker of Linux searches
after LD_LIBRARY_PATH. When that variable leads to another Qt 5, as a tool setup often does, libraries of two versions
are mixed and Qt refuses its platform plugin. The linker reads the variable at the start of a process only. So the
window starts itself once more with the wheel's directory in front (apply), and every process it starts gets the
original variables back (tool_env): tools with a Qt of their own must not find that of PyQt5.

  qt_lib_dir()              library directory of the Qt in the PyQt5 wheel, None without one
  plan(environ, platform)   the environment the window needs, None when nothing has to change
  apply()                   start this program again with it, once; called before the first import of Qt
  tool_env(environ)         the environment for every process started by EMIRTool
  note(environ)             one line on what was changed, '' for nothing
EMIRTOOL_KEEP_ENV=1 switches plan() and with it apply() off.
"""
import importlib.util
import json
import os
import sys

__all__ = ["KEEP", "SAVED", "apply", "note", "on_linux", "plan", "qt_lib_dir", "tool_env"]

SAVED = "EMIRTOOL_SAVED_ENV"          # JSON {variable: original value, null when it was not set}
KEEP = "EMIRTOOL_KEEP_ENV"
_LIBS = "LD_LIBRARY_PATH"
_PLUGINS = ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH")
_SEAM = "_EMIRTOOL_PLATFORM"          # for the tests: replaces sys.platform


def on_linux(platform=None):
    return (platform or os.environ.get(_SEAM) or sys.platform).startswith("linux")


def qt_lib_dir():
    """PyQt5 is looked up, not imported. None also for the PyQt5 of a distribution, which uses the Qt of the system."""
    try:
        spec = importlib.util.find_spec("PyQt5")
    except (ImportError, ValueError):
        return None
    for package in (spec.submodule_search_locations or []) if spec else []:
        for name in ("Qt5", "Qt"):                             # "Qt": wheels before 5.15.4
            path = os.path.join(os.path.abspath(package), name, "lib")
            if os.path.isdir(path):
                return path
    return None


def plan(environ, platform=None):
    """A new environment, or None. An empty variable counts as not set, as it does for the linker and for Qt."""
    if not on_linux(platform) or environ.get(SAVED) or environ.get(KEEP, "0") not in ("", "0"):
        return None
    libs, plugins = environ.get(_LIBS, ""), [n for n in _PLUGINS if environ.get(n)]
    if not libs and not plugins:
        return None
    own = qt_lib_dir()
    if own is None:
        return None
    first = libs.split(":")[0]
    if first and os.path.realpath(first) == os.path.realpath(own):
        if not plugins:
            return None
        changed = plugins
    else:
        changed = [_LIBS] + plugins
    env = dict(environ)
    env[SAVED] = json.dumps(dict((n, environ.get(n)) for n in changed))
    if _LIBS in changed:
        env[_LIBS] = own + (":" + libs if libs else "")        # a trailing ":" would mean the current directory
    for name in plugins:
        del env[name]
    return env


def _saved(environ):
    """The original values; {} when nothing was changed or the text is not one of plan()."""
    try:
        saved = json.loads(environ.get(SAVED) or "{}")
        return dict((n, v) for n, v in saved.items() if n in (_LIBS,) + _PLUGINS and isinstance(v, (str, type(None))))
    except (ValueError, AttributeError):
        return {}


def tool_env(environ=None):
    """A copy of environ (default: that of this process) with the original values."""
    env = dict(os.environ if environ is None else environ)
    saved = _saved(env)
    env.pop(SAVED, None)
    for name, value in saved.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return env


def note(environ=None):
    saved = _saved(os.environ if environ is None else environ)
    if not saved:
        return ""
    parts = ["PyQt5's own Qt directory is first in %s" % _LIBS] if _LIBS in saved else []
    plugins = [n for n in _PLUGINS if n in saved]
    parts += ["%s %s not used" % (" and ".join(plugins), "are" if len(plugins) > 1 else "is")] if plugins else []
    return "environment of this window: %s. The tools get the original environment." % ", ".join(parts)


def apply():
    """Replaces this process when plan() asks for it, else returns. Not when Qt is loaded: then it is too late."""
    if "PyQt5.QtCore" in sys.modules:
        return
    env = plan(os.environ)
    if env is None:
        return
    # sys.orig_argv (Python 3.10) holds the options of the interpreter too; without it only a script can be repeated
    args = getattr(sys, "orig_argv", [])[1:]
    if not args and sys.argv and os.path.isfile(sys.argv[0]):
        args = sys.argv
    try:
        if not args or not sys.executable:
            raise OSError("the command line is not known")
        for stream in (sys.stdout, sys.stderr):
            if stream is not None:
                stream.flush()
        os.execve(sys.executable, [sys.executable] + args, env)
    except (OSError, ValueError) as e:
        print("note: %s and the Qt plugin variables stay as they are, the window may not open: EMIRTool could not "
              "start itself again (%s)" % (_LIBS, e), file=sys.stderr)
