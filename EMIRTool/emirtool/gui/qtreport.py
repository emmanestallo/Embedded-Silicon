"""
qtreport.py -- why Qt starts or does not start on this machine: emir.py --qt-report. No Qt import in this process.

report()             prints the report; exit code 0 when Qt starts in the variant the window uses, else 1
start_qt(env, name)  one start of Qt as the window does it, name: offscreen or default; also used by setup_emirpy.sh
own_plugins(env)     whether Qt looks for its plugins inside the PyQt5 package; used by setup_emirpy.sh
child(what)          the part that runs in a process of its own, with a time limit: Qt ends the process when it finds no
                     platform plugin. Started through the launcher, as the window: emir.py qt-child WHAT

The report is made to be sent on: the directory of the Python environment becomes <env>, the home directory ~, the
display <display>, and the entries of LD_LIBRARY_PATH that hold no Qt are only counted.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

from .. import __version__
from . import qtenv

__all__ = ["CHILD", "child", "deciding_lines", "loaded_files", "own_plugins", "report", "shorten",
           "start_qt"]

TIMEOUT_S = 60
MAX_LINES = 12                        # deciding lines of a variant
MAX_LENGTH = 400                      # characters of a line
_LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "emir.py")
CHILD = "qt-child"
_QT_FILES = ("libQt5Core.so.5", "libQt5XcbQpa.so.5")          # looked for in LD_LIBRARY_PATH
_LOADED = ("libQt5Core.so.5", "libQt5Gui.so.5")


# ======================================================================== the process that loads Qt
def child(what):
    """head and info: one JSON line. qt: the platform name of a QApplication."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, resource.getrlimit(resource.RLIMIT_CORE)[1]))      # Qt aborts
    except (ImportError, OSError, ValueError):
        pass
    if what == "qt":
        from .qt import QtWidgets
        app = QtWidgets.QApplication(["emirtool"])
        print(app.platformName())
        return
    from .qt import QtCore
    if what == "head":
        package = sys.modules["PyQt5"]
        print(json.dumps({"pyqt": QtCore.PYQT_VERSION_STR, "built": QtCore.QT_VERSION_STR, "runs": QtCore.qVersion(),
                          "file": package.__file__, "path": list(package.__path__)}))
        return
    app = QtCore.QCoreApplication(["emirtool"])
    try:
        with open("/proc/self/maps", errors="replace") as fh:
            files = loaded_files(fh.read())
    except OSError:
        files = None                                          # not Linux
    print(json.dumps({"conf": QtCore.QFile.exists(":/qt/etc/qt.conf"), "libraries": app.libraryPaths(),
                      "plugins": QtCore.QLibraryInfo.location(QtCore.QLibraryInfo.PluginsPath), "files": files}))


def loaded_files(maps):
    """{library: [files]} of _LOADED in the text of /proc/PID/maps. A file name can go on after the .5 (5.15.2)."""
    paths = [line.split(None, 5)[5].strip() for line in maps.splitlines() if len(line.split(None, 5)) == 6]
    return dict((lib, sorted(set(p for p in paths if os.path.basename(p).startswith(lib)))) for lib in _LOADED)


# ======================================================================== starts
def _start(what, env):
    """(exit code or None after the time limit, stdout, stderr) of child(what). env is that of the window, so
    qtenv.tool_env does not apply here."""
    try:
        p = subprocess.run([sys.executable, _LAUNCHER, CHILD, what], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        return None, "", (e.stderr or b"").decode("utf-8", "replace")
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def start_qt(env, name):
    """(platform name or '', how it ended or '', stderr)"""
    env = dict(env)
    env.pop("QT_QPA_PLATFORM", None)
    if name == "offscreen":
        env["QT_QPA_PLATFORM"] = name
    rc, out, err = _start("qt", env)
    if rc == 0 and out.strip():
        return out.split()[-1], "", err
    return "", "no answer within %d s" % TIMEOUT_S if rc is None else "QApplication ended with exit code %d" % rc, err


def own_plugins(env):
    """(text, good). text: the PluginsPath of Qt, or how the process ended. good: the path is inside the installed PyQt5
    package and its folder platforms holds a file."""
    rc, out, _ = _start("info", env)
    if rc != 0 or not out.strip():
        return "no answer within %d s" % TIMEOUT_S if rc is None else \
            "QCoreApplication ended with exit code %d" % rc, False
    path = json.loads(out.splitlines()[-1])["plugins"]
    spec = importlib.util.find_spec("PyQt5")
    packages = [os.path.realpath(p) for p in (spec.submodule_search_locations or [])] if spec else []
    if not os.path.isabs(path) or not any(os.path.realpath(path).startswith(p + os.sep) for p in packages):
        return shorten(path) or "an empty path", False
    folder = os.path.join(path, "platforms")
    try:
        good = any(os.path.isfile(os.path.join(folder, f)) for f in os.listdir(folder))
    except OSError:
        good = False
    return shorten(path) if good else "%s (%s)" % (shorten(path), _platforms(path)), good


# ======================================================================== text
def shorten(text):
    """See the module text. A directory is replaced as a whole name only, the longest first."""
    names = []
    if sys.prefix != sys.base_prefix:
        names += [(sys.prefix, "<env>"), (os.path.realpath(sys.prefix), "<env>")]
    home = os.path.expanduser("~")
    names += [(home, "~"), (os.path.realpath(home), "~")]
    for path, short in sorted(set(names), key=lambda n: -len(n[0])):
        if len(path) > 1:
            text = re.sub(re.escape(path) + r"(?![\w.-])", short, text)
    if os.environ.get("DISPLAY"):
        text = re.sub(r"(display:? \"?)" + re.escape(os.environ["DISPLAY"]), r"\1<display>", text)
    return text


def _platforms(path):
    """What a plugin directory has in platforms/, in which Qt looks for the plugins this is about."""
    try:
        return "platforms/ with %d files" % len(os.listdir(os.path.join(path, "platforms")))
    except OSError as e:
        return "no platforms/" if isinstance(e, FileNotFoundError) else "platforms/ not readable"


def _messages(err):
    """What Qt or Python itself says about a failure, at most two lines."""
    lines = [x.strip() for x in err.splitlines() if x.strip()]
    found = [x for x in lines if re.search(r"[Cc]ould not|^\w*Error\b", x)] or lines[-1:]
    return list(dict.fromkeys(found))[:2]


def deciding_lines(err):
    """The lines of an output with QT_DEBUG_PLUGINS=1 that say where Qt looked and what it refused, without repeats."""
    found = []                                                # [is an error, line]
    before = ""
    for line in (x.strip() for x in err.splitlines()):
        refused = line.find("Cannot load library")
        if refused >= 0:                                      # Qt writes it twice, the second time in quotes
            text = line[refused:].rstrip('" ')
            same = [f for f in found if text.startswith(f[1])]
            if same:
                same[0][1] = text
            else:
                found.append([True, text])
        elif line == "not a plugin":                          # the line before it says why
            found.append([True, "%s: %s" % (before, line)])
            found = [f for f in found if f[1] != before]
        elif "incompatible Qt library" in line or re.search(r"not a (Qt )?plugin", line):
            found.append([True, line])
        elif "checking directory path" in line:
            found.append([False, line[line.find("checking directory path"):]])
        before = line
    unique = []
    for f in found:
        if f not in unique:
            unique.append(f)
    return unique


def _limited(items, room):
    """At most `room` lines in their order; when some must go, the directories go first. The last one counts them."""
    if len(items) > room:
        keep = sorted(range(len(items)), key=lambda k: (not items[k][0], k))[:room - 1]
        items = [items[k] for k in sorted(keep)] + [[False, "%d more line(s)" % (len(items) - room + 1)]]
    return [text if len(text) <= MAX_LENGTH else text[:MAX_LENGTH] + "..." for _, text in items]


# ======================================================================== report
def _head(env):
    """The lines about Python, PyQt5 and the variables."""
    venv = sys.prefix != sys.base_prefix
    lines = ["Python %d.%d.%d%s, PYTHONPATH %s" % (sys.version_info[:3] + (
        " in <env>" if venv else ", not in an environment", "set" if env.get("PYTHONPATH") else "not set"))]
    rc, out, err = _start("head", env)
    if rc == 0:
        d = json.loads(out.splitlines()[-1])
        lines += ["PyQt5 %s, Qt %s, built for Qt %s" % (d["pyqt"], d["runs"], d["built"]),
                  "PyQt5.__file__: %s" % d["file"], "PyQt5.__path__: %s" % ", ".join(d["path"])]
    else:
        d = {"pyqt": qtenv.pyqt5_version()}
        lines.append("PyQt5 cannot be imported in this environment: %s" % " | ".join(_messages(err) or ["no message"]))
    if qtenv.fault(d["pyqt"]):
        lines.insert(2, qtenv.fault(d["pyqt"]))
    own = qtenv.qt_lib_dir()
    lines.append("Qt directory of PyQt5: %s" % (own or "none"))
    libs = env.get("LD_LIBRARY_PATH", "")
    if libs:
        entries = libs.split(":")
        held = [(n, e, [f for f in _QT_FILES if os.path.exists(os.path.join(e or ".", f))])
                for n, e in enumerate(entries, 1)]
        lines.append("LD_LIBRARY_PATH: entries %d, with Qt 5 %d" % (len(entries), sum(bool(f) for _, _, f in held)))
        lines += ["  entry %d: %s (%s)" % (n, e or "current directory", ", ".join(f)) for n, e, f in held if f]
    else:
        lines.append("LD_LIBRARY_PATH: not set")
    if env.get("QT_PLUGIN_PATH"):
        lines.append("QT_PLUGIN_PATH: set")
        lines += ["  %s (%s)" % (e, _platforms(e)) for e in env["QT_PLUGIN_PATH"].split(":") if e]
    else:
        lines.append("QT_PLUGIN_PATH: not set")
    path = env.get("QT_QPA_PLATFORM_PLUGIN_PATH")
    lines.append("QT_QPA_PLATFORM_PLUGIN_PATH: %s" % ("%s (%s)" % (path, "exists" if os.path.isdir(path) else "missing")
                                                      if path else "not set"))
    lines.append("QT_QPA_PLATFORM: %s" % (env.get("QT_QPA_PLATFORM") or "not set"))
    lines.append("DISPLAY: %s" % ("set" if env.get("DISPLAY") else "not set"))
    lines.append("%s: %s" % (qtenv.MODE, env.get(qtenv.MODE) or "not set"))
    return lines


def _variant(env, names):
    """(lines, Qt starts on every platform of names)"""
    lines, room, good = [], MAX_LINES, True
    rc, out, err = _start("info", env)
    if rc == 0:
        d = json.loads(out.splitlines()[-1])
        lines += ["qt.conf of PyQt5: %s" % ("found" if d["conf"] else "not found"), "PluginsPath: %s" % d["plugins"]]
        lines += ["library path of Qt: %s (%s)" % (p, _platforms(p)) for p in d["libraries"]] or [
            "library path of Qt: empty"]
        for lib, files in sorted((d["files"] or {}).items()):
            lines.append("%s: %s" % (lib, ", ".join(files) or "not loaded"))
    else:
        lines.append("QCoreApplication fails (exit code %s): %s" % (rc, " | ".join(_messages(err))))
    shown = []
    for name in names:
        platform, end, err = start_qt(env, name)
        if platform:
            lines.append("%s: ok %s" % (name, platform))
            continue
        good = False
        lines.append("%s: fails, %s" % (name, " | ".join([end] + _messages(err))))
        debug = start_qt(dict(env, QT_DEBUG_PLUGINS="1"), name)[2]
        new = [d for d in deciding_lines(debug) if d not in shown]
        shown += new
        if room > 0:
            text = _limited(new, room)
            room -= len(text)
            lines += ["  " + t for t in text]
    return lines, good


def report():
    def say(*lines):
        for line in lines:
            print(shorten(line))
        sys.stdout.flush()
    env = qtenv.tool_env()                                    # that of the shell
    mode, problem = qtenv.selected(env)
    say("EMIRTool %s, Qt report" % __version__)
    if importlib.util.find_spec("PyQt5") is None:
        say("result: PyQt5 is not installed for %s, the window does not open" % sys.executable)
        return 1
    say(*_head(env))
    if problem:
        say(problem)
    names = ["offscreen"] + (["default"] if env.get("DISPLAY") else [])
    state = {}
    for variant in qtenv.MODES:
        new = qtenv.plan(env, variant=variant)
        say("variant %s: %s" % (variant, qtenv.what(new) if new else "the environment of the shell"))
        lines, state[variant] = _variant(new or env, names)
        say(*["  " + x for x in lines])
    say("result (%s): %s; the window uses %s" % (
        " and ".join(names), ", ".join("%s %s" % (v, "starts" if ok else "fails") for v, ok in state.items()), mode))
    return 0 if state[mode] else 1
