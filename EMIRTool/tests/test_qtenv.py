"""The environment of the window and of the tools (emirtool.gui.qtenv). The variable _EMIRTOOL_PLATFORM makes this
machine count as Linux; what the dynamic linker does with LD_LIBRARY_PATH is not tested here."""
import ast
import glob
import importlib.util
import io
import json
import os
import random
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, FlowDir, WorkDir, wait_for  # noqa: E402

from emirtool import prep, runner, xarun  # noqa: E402
from emirtool.gui import qtenv  # noqa: E402

DRIVER = os.path.join(ROOT, "tests", "window_driver.py")
LIBS, PLUGINS, PLATFORM_PLUGINS = "LD_LIBRARY_PATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"
OWN = "/env/PyQt5/Qt5/lib"


class Plan(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(qtenv, "qt_lib_dir", lambda: OWN)
        p.start()
        self.addCleanup(p.stop)

    def test_nothing_to_change(self):
        for env, platform in (({}, "linux"), ({"PATH": "/bin"}, "linux"), ({LIBS: "", PLUGINS: ""}, "linux"),
                              ({LIBS: OWN}, "linux"), ({LIBS: OWN + "/:/x"}, "linux"),
                              ({PLUGINS: "/p", PLATFORM_PLUGINS: "/q"}, "linux"),
                              ({LIBS: OWN, PLUGINS: "/p"}, "linux"), ({LIBS: OWN, qtenv.MODE: "clean"}, "linux"),
                              ({LIBS: "/x", PLUGINS: "/p"}, "darwin"), ({LIBS: "/x", PLUGINS: "/p"}, "win32"),
                              ({LIBS: "/x", PLUGINS: "/p", qtenv.MODE: "keep"}, "linux"),
                              ({LIBS: "/x", qtenv.SAVED: "{}"}, "linux")):
            self.assertIsNone(qtenv.plan(env, platform), env)
            self.assertEqual(qtenv.tool_env(env), dict((n, v) for n, v in env.items() if n != qtenv.SAVED))
        with mock.patch.object(qtenv, "qt_lib_dir", lambda: None):
            self.assertIsNone(qtenv.plan({LIBS: "/x", PLUGINS: "/p"}, "linux"))

    def test_only_the_library_path_is_changed(self):
        env = {LIBS: "/a:/b", PLUGINS: "/p", PLATFORM_PLUGINS: "/q", "OTHER": "x"}
        for extra in ({}, {qtenv.MODE: "libs"}, {qtenv.MODE: ""}, {qtenv.MODE: "other"}):
            new = qtenv.plan(dict(env, **extra), "linux")
            self.assertEqual(json.loads(new.pop(qtenv.SAVED)), {LIBS: "/a:/b"})
            self.assertEqual(new, dict(env, **dict(extra, **{LIBS: OWN + ":/a:/b"})))
        new = qtenv.plan(dict(env, **{qtenv.MODE: "keep"}), "linux", "clean")              # the argument wins
        self.assertNotIn(PLUGINS, new)

    def test_selected(self):
        for value, result in (("", "libs"), ("libs", "libs"), ("keep", "keep"), ("clean", "clean")):
            self.assertEqual(qtenv.selected({qtenv.MODE: value}), (result, ""))
        self.assertEqual(qtenv.selected({}), ("libs", ""))
        self.assertEqual(qtenv.selected({qtenv.MODE: "1"}),
                         ("libs", "EMIRTOOL_QT_ENV=1 is not one of keep, libs, clean: libs is used"))

    def test_changes_of_clean(self):
        """The behaviour of version 0.3.2."""
        for env, libs, saved in (
                ({LIBS: "/a:/b:"}, OWN + ":/a:/b:", {LIBS: "/a:/b:"}),
                ({LIBS: "/a:" + OWN}, OWN + ":/a:" + OWN, {LIBS: "/a:" + OWN}),
                ({LIBS: ":/a"}, OWN + "::/a", {LIBS: ":/a"}),
                ({PLUGINS: "/p"}, OWN, {LIBS: None, PLUGINS: "/p"}),
                ({LIBS: "", PLUGINS: "/p"}, OWN, {LIBS: "", PLUGINS: "/p"}),
                ({LIBS: OWN + ":/a", PLATFORM_PLUGINS: "/q"}, OWN + ":/a", {PLATFORM_PLUGINS: "/q"}),
                ({LIBS: "/a", PLUGINS: "/p", PLATFORM_PLUGINS: "/q"}, OWN + ":/a",
                 {LIBS: "/a", PLUGINS: "/p", PLATFORM_PLUGINS: "/q"})):
            env = dict(env, OTHER="x")
            before = dict(env)
            new = qtenv.plan(env, "linux", "clean")
            self.assertEqual(env, before)
            self.assertEqual(json.loads(new.pop(qtenv.SAVED)), saved)
            self.assertEqual(new, {LIBS: libs, "OTHER": "x"})

    def test_there_and_back(self):
        """plan, then tool_env: the original environment, for 6000 random ones; a second plan asks for nothing."""
        rnd, changed = random.Random(7), 0
        values = ["", ":", "/a", "/a:/b", OWN, OWN + ":/a", "/a:" + OWN, 'a "b" \\ $X\n', "\udcff\u00e9"]
        for k in range(6000):
            variant = qtenv.MODES[k % 3]
            env = dict((n, rnd.choice(values)) for n in (LIBS, PLUGINS, PLATFORM_PLUGINS, "PATH", "A")
                       if rnd.random() < 0.6)
            if rnd.random() < 0.5:
                env[qtenv.MODE] = variant
                new = qtenv.plan(env, "linux")
            else:
                new = qtenv.plan(env, "linux", variant)
            changed += new is not None
            if new is not None:
                self.assertEqual(new[LIBS].split(":")[0], OWN)
                self.assertNotEqual(variant, "keep")
                for name in (PLUGINS, PLATFORM_PLUGINS):
                    self.assertEqual(new.get(name) or None, env.get(name) or None if variant == "libs" else None)
                self.assertIsNone(qtenv.plan(new, "linux"))
                self.assertEqual(qtenv.tool_env(new), env)
            self.assertEqual(qtenv.tool_env(env), env)
        self.assertGreater(changed, 1500)

    def test_a_text_that_is_not_ours(self):
        for text in ("", "{", "[1]", "3", '{"PATH": "/evil"}', '{"LD_LIBRARY_PATH": 3}'):
            env = {qtenv.SAVED: text, "PATH": "/bin", LIBS: "/a"}
            self.assertEqual(qtenv.tool_env(env), {"PATH": "/bin", LIBS: "/a"})
            self.assertEqual(qtenv.note(env), "")

    def test_note(self):
        def note(env):
            return qtenv.note(qtenv.plan(env, "linux", "clean") or env)
        self.assertEqual(note({}), "")
        self.assertEqual(note({LIBS: "/a"}), "environment of this window: PyQt5's own Qt directory is first in "
                                             "LD_LIBRARY_PATH. The tools get the original environment.")
        self.assertIn("LD_LIBRARY_PATH, QT_PLUGIN_PATH is not used. The", note({PLUGINS: "/p"}))
        self.assertIn(": QT_PLUGIN_PATH and QT_QPA_PLATFORM_PLUGIN_PATH are not used. The",
                      note({LIBS: OWN, PLUGINS: "/p", PLATFORM_PLUGINS: "/q"}))


class Lookup(WorkDir):
    def test_qt_lib_dir(self):
        """Newer and older wheels, a package without Qt, no package; nothing is imported."""
        self.write("new/PyQt5/__init__.py", b"raise ImportError\n")
        self.write("old/PyQt5/__init__.py", b"raise ImportError\n")
        self.write("system/PyQt5/__init__.py", b"raise ImportError\n")
        os.makedirs(self.path("new", "PyQt5", "Qt5", "lib"))
        os.makedirs(self.path("old", "PyQt5", "Qt", "lib"))
        os.mkdir(self.path("none"))
        loaded = dict((m, sys.modules.pop(m)) for m in list(sys.modules) if m.split(".")[0] == "PyQt5")
        self.addCleanup(sys.modules.update, loaded)
        for name, sub in (("new", "Qt5"), ("old", "Qt"), ("system", None), ("none", None)):
            with mock.patch.object(sys, "path", [self.path(name)]):
                importlib.invalidate_caches()
                self.assertEqual(qtenv.qt_lib_dir(), sub and self.path(name, "PyQt5", sub, "lib"))
        self.assertNotIn("PyQt5", sys.modules)
        os.symlink("new", self.path("lib64"))                 # as lib64 of an environment: the real path is used
        with mock.patch.object(sys, "path", [self.path("lib64")]):
            importlib.invalidate_caches()
            own = self.path("new", "PyQt5", "Qt5", "lib")
            self.assertEqual(qtenv.plan({LIBS: "/a"}, "linux")[LIBS], own + ":/a")
            self.assertIsNone(qtenv.plan({LIBS: self.path("lib64", "PyQt5", "Qt5", "lib") + ":/a"}, "linux"))


class Apply(unittest.TestCase):
    def apply(self, env, fail=None, **sys_attributes):
        """([arguments of execve], stderr)"""
        calls, err = [], io.StringIO()

        def execve(*args):
            calls.append(args)
            if fail:
                raise fail
        modules = dict((m, v) for m, v in sys.modules.items() if not m.startswith("PyQt5"))
        modules.update(sys_attributes.pop("modules", {}))
        with mock.patch.dict(os.environ, dict(env, _EMIRTOOL_PLATFORM="linux"), clear=True), \
                mock.patch.object(qtenv, "qt_lib_dir", lambda: OWN), mock.patch.object(os, "execve", execve), \
                mock.patch.object(sys, "modules", modules), redirect_stderr(err), \
                mock.patch.multiple(sys, create=True, **dict({"orig_argv": [], "argv": [__file__, "a b"]},
                                                             **sys_attributes)):
            qtenv.apply()
        return calls, err.getvalue()

    def test_same_command_line(self):
        for attributes, args in (({"orig_argv": ["py", "-u", "emir.py", "a b"]}, ["-u", "emir.py", "a b"]),
                                 ({}, [__file__, "a b"])):
            [(path, argv, env)], err = self.apply({LIBS: "/a"}, **attributes)
            self.assertEqual((path, argv, err), (sys.executable, [sys.executable] + args, ""))
            self.assertEqual(env[LIBS], OWN + ":/a")

    def test_no_exec(self):
        self.assertEqual(self.apply({}), ([], ""))
        self.assertEqual(self.apply({LIBS: "/a", qtenv.MODE: "keep"}), ([], ""))
        self.assertEqual(self.apply({PLUGINS: "/p"}), ([], ""))
        self.assertEqual(self.apply(qtenv.plan({LIBS: "/a"}, "linux") or {LIBS: "/a", qtenv.SAVED: "{}"}), ([], ""))
        self.assertEqual(self.apply({LIBS: "/a"}, modules={"PyQt5.QtCore": None}), ([], ""))

    def test_unknown_value(self):
        calls, err = self.apply({LIBS: "/a", qtenv.MODE: "no"})
        self.assertEqual((len(calls), err), (1, "note: EMIRTOOL_QT_ENV=no is not one of keep, libs, clean: libs is "
                                                "used\n"))
        self.assertEqual(self.apply(calls[0][2]), ([], ""))                   # said once

    def test_failure_is_reported(self):
        calls, err = self.apply({LIBS: "/a"}, OSError(7, "Argument list too long"))
        self.assertEqual(len(calls), 1)
        self.assertRegex(err, r"^note: .* could not start itself again \(.*Argument list too long\)\n$")
        for argv in (["-c"], [""], []):                                       # python -c, a script from stdin
            calls, err = self.apply({LIBS: "/a"}, argv=argv)
            self.assertEqual(calls, [])
            self.assertIn("the command line is not known", err)


class Faulty(WorkDir):
    """A release of PyQt5 that cannot be used. The processes find a PyQt5 that ends them when it is imported."""
    TEXT = ("the window does not open: PyQt5 5.15.12 is not usable: Qt does not find its own plugins with this release "
            "and can end with a segmentation fault. Run setup_emirpy.sh again, it installs the version of "
            "requirements.txt.\n")
    CODE = ("import os, sys\nfrom emirtool import cli\n"
            "def execve(*args):\n    print('exec')\n    sys.exit(7)\n"
            "os.execve = execve\nrc = cli.main(sys.argv[1:])\n"
            "print('modules', [m for m in sys.modules if m.startswith('PyQt5')])\nsys.exit(rc)\n")

    def start(self, args, installed, **env):
        """(exit code, stdout, stderr) of emir.py with this version installed; a restart prints exec and ends with 7."""
        site = self.path("site " + installed)
        if not os.path.isdir(site):
            os.makedirs(os.path.join(site, "PyQt5", "Qt5", "lib"))
            os.mkdir(os.path.join(site, "PyQt5-%s.dist-info" % installed))
            with open(os.path.join(site, "PyQt5", "__init__.py"), "w") as fh:
                fh.write("import os\nos._exit(9)\n")
            with open(os.path.join(site, "PyQt5-%s.dist-info" % installed, "METADATA"), "w") as fh:
                fh.write("Metadata-Version: 2.1\nName: PyQt5\nVersion: %s\n" % installed)
        old = os.environ.get(LIBS)
        env = dict(os.environ, PYTHONPATH=site + ":" + ROOT, _EMIRTOOL_PLATFORM="linux", QT_QPA_PLATFORM="offscreen",
                   **dict({LIBS: "/x" + (":" + old if old else "")}, **env))
        p = subprocess.run([sys.executable, self.write("start.py", self.CODE.encode())] + args, cwd=self.d, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        return p.returncode, p.stdout, p.stderr

    def test_window(self):
        """No restart, no import of PyQt5; the version comes from the metadata or from the variable of the tests."""
        self.assertEqual(self.start([], "5.15.12"), (1, "modules []\n", self.TEXT))
        self.assertEqual(self.start([], "5.15.11", _EMIRTOOL_PYQT5="5.15.12"), (1, "modules []\n", self.TEXT))
        self.assertEqual(self.start([], "5.15.11")[::2], (7, ""))             # goes on to the restart, says nothing
        self.assertEqual(self.start([], "5.15.12", _EMIRTOOL_PYQT5="5.15.11")[::2], (7, ""))
        self.assertFalse(os.path.exists(self.path("emirtool.json")))

    def test_command_line(self):
        for args in (["--unchecked"], ["--print", "--lib", "mylib", "--cell", "mycell"], ["--version"]):
            new, old = (self.start(args, v) for v in ("5.15.12", "5.15.11"))
            self.assertEqual(new, old)
            self.assertNotIn("not usable", new[1] + new[2])
            self.assertNotIn("exec", new[1].splitlines())
        self.assertEqual(self.start(["--unchecked"], "5.15.12")[::2], (0, ""))

    def test_fault(self):
        self.assertEqual(list(qtenv.FAULTY), ["5.15.12"])
        self.assertEqual("the window does not open: %s\n" % qtenv.fault("5.15.12"), self.TEXT)
        for version in ("5.15.11", "5.15.1", "", None):
            self.assertEqual(qtenv.fault(version), "")

    def test_no_metadata(self):
        importlib.import_module("importlib.metadata")
        with mock.patch.object(sys, "path", [self.d]):
            self.assertIsNone(qtenv.pyqt5_version())


class Tools(FlowDir):
    """Real processes: this machine counts as Linux, the shell has a library path and a Qt plugin path of its own."""

    def setUp(self):
        super(Tools, self).setUp()
        old = os.environ.get(LIBS)                                            # Python itself may need it
        self.libs = "/somewhere" + (":" + old if old else "")
        env = mock.patch.dict(os.environ, {
            "_EMIRTOOL_PLATFORM": "linux", LIBS: self.libs, PLUGINS: "/elsewhere", "QT_QPA_PLATFORM": "offscreen",
            "XDG_CONFIG_HOME": self.path("config")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(PLATFORM_PLUGINS, None)
        self.s.run.mode = "emir"
        for step in prep.STEPS:
            prep.set_step(self.s, step, True)
        self.s.save(self.path("emirtool.json"))

    def drive(self, *args):
        """(exit code, output, {event: [records]}) of the driver."""
        p = subprocess.run([sys.executable, DRIVER, self.path("events"), self.path("emirtool.json")] + list(args),
                           cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                           timeout=120)
        events = {}
        for rec in self.lines("events"):
            events.setdefault(rec["event"], []).append(rec)
        return p.returncode, p.stdout, events

    def assert_tools(self, xa_libs=None):
        """All five starts of the stubs saw the environment of the shell."""
        tools = [r["env"] for r in self.trace() + self.lines("vec.jsonl")]
        xa = [r["env"] for r in self.lines("xa.jsonl")]
        self.assertEqual((len(tools), len(xa)), (4, 1))
        self.assertEqual([e.get(LIBS) for e in tools + xa], [self.libs] * 4 + [xa_libs or self.libs])
        for env in tools + xa:
            self.assertEqual(env.get(PLUGINS), "/elsewhere")
            self.assertNotIn(qtenv.SAVED, env)

    @unittest.skipIf(qtenv.qt_lib_dir() is None, "no PyQt5 with a Qt of its own")
    def test_window(self):
        """One exec before Qt is loaded, the wheel's directory first after it, the line in the log, then both tabs."""
        self.s.run.env = "LD_LIBRARY_PATH=/mine:$LD_LIBRARY_PATH\n"
        self.s.save(self.path("emirtool.json"))
        rc, out, events = self.drive("--cell", "mycell")
        self.assertEqual((rc, out), (0, ""))
        self.assertEqual([len(events[e]) for e in ("start", "exec", "window", "end")], [2, 1, 1, 1])
        first, second = events["start"]
        self.assertEqual((first["pid"], first["qt"], second["qt"]), (second["pid"], [], []))
        self.assertEqual(first["env"][LIBS], self.libs)
        self.assertEqual(second["env"][LIBS], qtenv.qt_lib_dir() + ":" + self.libs)
        self.assertEqual(second["env"][PLUGINS], "/elsewhere")
        self.assertEqual(events["exec"][0]["args"][-4:], [self.path("events"), self.path("emirtool.json"), "--cell",
                                                          "mycell"])
        self.assertEqual(events["window"][0]["log"].splitlines(),
                         ["environment of this window: PyQt5's own Qt directory is first in LD_LIBRARY_PATH. "
                          "The tools get the original environment."])
        self.assertIn("PREP PASS: 6 of 6 steps ok", events["end"][0]["log"])
        self.assertIn("RUN PASS", events["end"][0]["log"])
        self.assert_tools("/mine:" + self.libs)

    @unittest.skipIf(qtenv.qt_lib_dir() is None, "no PyQt5 with a Qt of its own")
    def test_window_with_the_switch(self):
        os.environ[qtenv.MODE] = "keep"
        self.addCleanup(os.environ.pop, qtenv.MODE, None)
        rc, out, events = self.drive()
        self.assertEqual((rc, out, sorted(events)), (0, "", ["end", "start", "window"]))
        self.assertEqual(events["window"][0]["log"], "")
        self.assert_tools()

    def test_command_line_never_starts_itself_again(self):
        for args in (["--print"], ["--prep"], ["--print-run"], ["--run"], ["--write-cfg"], ["--unchecked"],
                     ["--scopes", self.path("mycell.vcd")]):
            rc, out, _ = self.drive(*args)
            self.assertEqual(rc, 0, out)
        [events] = [self.drive("--version")[2]]
        self.assertEqual((sorted(events), len(events["start"])), (["start"], 8))
        self.assert_tools()

    def test_inside_the_window(self):
        """The environment a job, the Run tab and a detached program get when this process was started again."""
        with mock.patch.object(qtenv, "qt_lib_dir", lambda: OWN):
            new = qtenv.plan(os.environ, variant="clean")
        with mock.patch.dict(os.environ, new, clear=True):
            self.assertEqual(xarun.environment("A=$LD_LIBRARY_PATH")["A"], self.libs)
            self.assertEqual(xarun.environment("A=${QT_PLUGIN_PATH}")["A"], "/elsewhere")
            code = "import json, os; print(json.dumps(dict(os.environ)))"
            for env in (None, dict(new, A="1")):
                job = runner.Job([sys.executable, "-c", code], self.d, log_path=self.path("log"), env=env)
                runner.JobRunner().run_all([job])
                seen = json.loads(self.read("log"))
                self.assertEqual((seen[LIBS], seen[PLUGINS], seen.get("A")), (self.libs, "/elsewhere", env and "1"))
                self.assertNotIn(qtenv.SAVED, seen)
            runner.start_detached([sys.executable, "-c", code.replace("print(", "open(%r, 'w').write(" %
                                                                      self.path("det"))])
            wait_for(lambda: os.path.exists(self.path("det")) and self.read("det").endswith(b"}"))
            seen = json.loads(self.read("det"))
            self.assertEqual((seen[LIBS], seen[PLUGINS], seen.get(qtenv.SAVED)), (self.libs, "/elsewhere", None))


STARTS = {"subprocess": ("Popen", "run", "call", "check_call", "check_output", "getoutput", "getstatusoutput"),
          "os": ("system", "popen", "startfile", "fork", "forkpty"), "pty": ("spawn",)}


def starts(tree):
    """[(line, name, guarded)] of the calls that start a process; guarded: env=tool_env(...)."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module in ("subprocess", "pty", "multiprocessing"):
            out.append((n.lineno, "from %s import" % n.module, False))        # would hide a call from this test
        if not isinstance(n, ast.Call) or not isinstance(n.func, ast.Attribute):
            continue
        name, owner = n.func.attr, n.func.value.id if isinstance(n.func.value, ast.Name) else ""
        if name in STARTS.get(owner, ()) or owner == "os" and name.startswith(("exec", "spawn", "posix_spawn")) or \
                owner == "QProcess" or name in ("QProcess", "openUrl"):
            env = [k.value for k in n.keywords if k.arg == "env"]
            out.append((n.lineno, name, bool(env) and isinstance(env[0], ast.Call)
                        and getattr(env[0].func, "id", getattr(env[0].func, "attr", "")) == "tool_env"))
    return out


class Starts(unittest.TestCase):
    def test_every_process_gets_the_tool_environment(self):
        found = []
        for pattern in ("*.py", "gui/*.py"):
            for path in sorted(glob.glob(os.path.join(ROOT, "emirtool", pattern))):
                with open(path, encoding="utf-8") as fh:
                    found += [(os.path.basename(path), name, ok) for _, name, ok in starts(ast.parse(fh.read()))]
        self.assertEqual(sorted(found), [("mainwindow.py", "openUrl", False),       # not on Linux, see _open_folder
                                         ("qtenv.py", "execve", False),             # the window itself
                                         ("qtreport.py", "run", False),             # Qt as the window starts it
                                         ("runner.py", "Popen", True), ("runner.py", "Popen", True)])

    def test_the_search_finds_them(self):
        for code, ok in (("subprocess.Popen(a, env=tool_env(x))", True),
                         ("subprocess.run(a, env=qtenv.tool_env())", True),
                         ("subprocess.run(a)", False), ("subprocess.Popen(a, env=env)", False),
                         ("subprocess.call(a, env=dict(os.environ))", False), ("os.system(a)", False),
                         ("os.posix_spawn(a, b, c)", False), ("os.spawnv(a, b, c)", False),
                         ("QtCore.QProcess(self)", False), ("QtGui.QDesktopServices.openUrl(u)", False),
                         ("from subprocess import Popen", False)):
            self.assertEqual([x[2] for x in starts(ast.parse(code))], [ok], code)


if __name__ == "__main__":
    unittest.main()
