"""emir.py --qt-report (emirtool.gui.qtreport). Texts of Qt 5.15 and all paths are synthetic, except in RealQt."""
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, WorkDir  # noqa: E402

from emirtool.gui import qtenv, qtreport  # noqa: E402

PLUGIN = "/env/PyQt5/Qt5/plugins/platforms/libqxcb.so"
SYMBOL = ("/other/lib/libQt5XcbQpa.so.5: symbol _ZN1a, version Qt_5_PRIVATE_API not defined in file libQt5Gui.so.5 "
          "with link time reference")
CANNOT = "Cannot load library %s: (%s)" % (PLUGIN, SYMBOL)
DEBUG = """QFactoryLoader::QFactoryLoader() checking directory path "/env/PyQt5/Qt5/plugins/platforms" ...
QFactoryLoader::QFactoryLoader() looking at "%(p)s"
Found metadata in lib %(p)s, metadata=
{
    "IID": "org.qt-project.Qt.QPA.QPlatformIntegrationFactoryInterface.5.3",
}
Got keys from plugin meta data ("xcb")
QFactoryLoader::QFactoryLoader() checking directory path "/usr/bin/platforms" ...
%(c)s
QLibraryPrivate::loadPlugin failed on "%(p)s" : "%(c)s"
"The plugin '/a/libqx.so' uses incompatible Qt library. (5.12.0) [release]"
         not a plugin
"'/a/libqy.so' is not an ELF object"
         not a plugin
qt.qpa.plugin: Could not load the Qt platform plugin "xcb" in "" even though it was found.
This application failed to start because no Qt platform plugin could be initialized.
""" % {"p": PLUGIN, "c": CANNOT}


class Text(unittest.TestCase):
    def test_deciding_lines(self):
        self.assertEqual([t for _, t in qtreport.deciding_lines(DEBUG)], [
            'checking directory path "/env/PyQt5/Qt5/plugins/platforms" ...',
            'checking directory path "/usr/bin/platforms" ...', CANNOT,
            '"The plugin \'/a/libqx.so\' uses incompatible Qt library. (5.12.0) [release]": not a plugin',
            '"\'/a/libqy.so\' is not an ELF object": not a plugin'])
        self.assertEqual(qtreport.deciding_lines(""), [])

    def test_limit(self):
        """Directories go before refusals; the last line counts what is left out."""
        items = [[False, "dir %d" % k] for k in range(20)] + [[True, "refused"]]
        self.assertEqual(qtreport._limited(items, 4), ["dir 0", "dir 1", "refused", "18 more line(s)"])
        self.assertEqual(len(qtreport._limited(items, 21)), 21)
        self.assertEqual(qtreport._limited(items, 1), ["21 more line(s)"])

    def test_loaded_files(self):
        maps = ("7f00-7f01 r--p 00000000 fd:00 11   /env/Qt5/lib/libQt5Core.so.5\n"
                "7f01-7f02 r-xp 00001000 fd:00 11   /env/Qt5/lib/libQt5Core.so.5\n"
                "7f02-7f03 r-xp 00001000 fd:00 12   /usr/lib 64/libQt5Gui.so.5.12.5\n"
                "7f03-7f04 rw-p 00000000 00:00 0 \n7f04-7f05 rw-p 00000000 00:00 0    [heap]\n")
        self.assertEqual(qtreport.loaded_files(maps), {"libQt5Core.so.5": ["/env/Qt5/lib/libQt5Core.so.5"],
                                                       "libQt5Gui.so.5": ["/usr/lib 64/libQt5Gui.so.5.12.5"]})
        self.assertEqual(qtreport.loaded_files(""), {"libQt5Core.so.5": [], "libQt5Gui.so.5": []})

    def test_shorten(self):
        with mock.patch.multiple(sys, prefix="/nohome/u/emirpy", base_prefix="/usr"), \
                mock.patch.dict(os.environ, {"HOME": "/nohome/u", "DISPLAY": "host:10.0"}):
            for text, short in (("/nohome/u/emirpy/lib:/nohome/u/x", "<env>/lib:~/x"), ("/nohome/u", "~"),
                                ("/nohome/u2/a /nohome/u/emirpy2", "/nohome/u2/a ~/emirpy2"),
                                ('"/nohome/u/emirpy"', '"<env>"'),
                                ("could not connect to display host:10.0", "could not connect to display <display>")):
                self.assertEqual(qtreport.shorten(text), short)


class Report(WorkDir):
    """report() with a stand-in for the processes that load Qt."""

    def report(self, fails=lambda env, name: False, debug=DEBUG, head=0, pyqt="5.15.9", **env):
        """(exit code, lines, starts of Qt)"""
        starts = []
        base = {"HOME": self.d, "PATH": "/bin", "_EMIRTOOL_PLATFORM": "linux", "LD_LIBRARY_PATH": "/x"}

        def start(what, env):
            if what == "head":
                data = {"pyqt": pyqt, "built": "5.15.2", "runs": "5.15.8", "file": self.path("P", "i.py"),
                        "path": [self.path("P")]}
                return head, json.dumps(data) + "\n", "ImportError: libGL.so.1: cannot open shared object file\n"
            if what == "info":
                return 0, json.dumps({"conf": True, "libraries": [self.d], "plugins": self.path("plugins"),
                                      "files": {"libQt5Gui.so.5": [], "libQt5Core.so.5": ["/x/libQt5Core.so.5"]}}), ""
            name = "offscreen" if env.get("QT_QPA_PLATFORM") == "offscreen" else "default"
            starts.append((name, env.get("LD_LIBRARY_PATH"), env.get("QT_PLUGIN_PATH")))
            if fails(env, name):
                text = debug(name) if callable(debug) else debug
                return -6, "", text if env.get("QT_DEBUG_PLUGINS") else "\n".join(text.splitlines()[-2:])
            return 0, "xcb\n" if name == "default" else "offscreen\n", ""
        out = io.StringIO()
        with mock.patch.dict(os.environ, dict(base, **env), clear=True), redirect_stdout(out), \
                mock.patch.object(qtreport, "_start", start), mock.patch.object(qtenv, "qt_lib_dir", lambda: "/own"), \
                mock.patch.object(qtreport.importlib.util, "find_spec", lambda name: True):
            rc = qtreport.report()
        return rc, out.getvalue().splitlines(), starts

    def test_all_start(self):
        rc, lines, starts = self.report(QT_PLUGIN_PATH="/p", DISPLAY=":7")
        self.assertEqual((rc, lines[-1]), (0, "result (offscreen and default): keep starts, libs starts, clean "
                                              "starts; the window uses libs"))
        self.assertEqual(starts, [(name, libs, plugins) for libs, plugins in (("/x", "/p"), ("/own:/x", "/p"),
                                                                              ("/own:/x", None))
                                  for name in ("offscreen", "default")])
        for text in ("PyQt5 5.15.9, Qt 5.15.8, built for Qt 5.15.2", "PyQt5.__file__: ~/P/i.py", "PyQt5.__path__: ~/P",
                     "DISPLAY: set", "variant keep: the environment of the shell", "  qt.conf of PyQt5: found",
                     "  PluginsPath: ~/plugins", "  library path of Qt: ~ (no platforms/)",
                     "  libQt5Core.so.5: /x/libQt5Core.so.5", "  libQt5Gui.so.5: not loaded", "  default: ok xcb"):
            self.assertIn(text, lines)

    def test_a_variant_fails(self):
        def keep(env, name):
            return env["LD_LIBRARY_PATH"] == "/x"
        rc, lines, _ = self.report(keep, DISPLAY=":7")
        self.assertEqual((rc, lines[-1].split(": ", 1)[1]), (0, "keep fails, libs starts, clean starts; the window "
                                                                "uses libs"))
        first = lines.index('  offscreen: fails, QApplication ended with exit code -6 | qt.qpa.plugin: Could not load '
                            'the Qt platform plugin "xcb" in "" even though it was found.')
        self.assertIn("    " + CANNOT, lines[first:])
        self.assertEqual((lines.count("    " + CANNOT), sum(x.startswith("    ") for x in lines)), (1, 5))
        self.assertEqual(self.report(keep, EMIRTOOL_QT_ENV="keep")[0], 1)          # the variant the window uses decides
        self.assertEqual(self.report(lambda env, name: name == "default", DISPLAY=":7")[0], 1)
        self.assertEqual(self.report(lambda env, name: name == "default")[0], 0)   # no display, not tried

    def test_at_most_twelve_lines_of_a_variant(self):
        debug = "".join('checking directory path "/d%d"\n' % k for k in range(30)) + DEBUG
        rc, lines, _ = self.report(lambda env, name: True, debug, DISPLAY=":7")
        self.assertEqual(rc, 1)
        parts = "\n".join(lines).split("\nvariant ")[1:]
        self.assertEqual([sum(x.startswith("    ") for x in p.splitlines()) for p in parts], [12] * 3)
        self.assertEqual([CANNOT in p for p in parts], [True] * 3)
        self.assertIn("    24 more line(s)", lines)
        text = "\n".join(self.report(lambda env, name: True, lambda name: "".join(          # shared by both platforms
            'checking directory path "/%s%d"\n' % (name, k) for k in range(8)), DISPLAY=":7")[1])
        self.assertEqual([p.count("\n    ") for p in text.split("\nvariant ")[1:]], [12] * 3)

    def test_starts_from_the_environment_of_the_shell(self):
        """Also inside a corrected environment; the platform set in the shell does not decide."""
        saved = json.dumps({"LD_LIBRARY_PATH": "/x", "QT_PLUGIN_PATH": "/p"})
        rc, lines, starts = self.report(LD_LIBRARY_PATH="/own:/x", EMIRTOOL_SAVED_ENV=saved, DISPLAY=":7",
                                        QT_QPA_PLATFORM="offscreen")
        self.assertEqual((rc, starts[0], starts[1]), (0, ("offscreen", "/x", "/p"), ("default", "/x", "/p")))
        self.assertIn("QT_QPA_PLATFORM: offscreen", lines)

    def test_variables(self):
        """Other entries of LD_LIBRARY_PATH are counted, not shown."""
        self.write("qt/libQt5Core.so.5", b"")
        self.write("qt/libQt5XcbQpa.so.5", b"")
        self.write("plug/platforms/libqxcb.so", b"")
        _, lines, _ = self.report(LD_LIBRARY_PATH="/tools/secret:%s:" % self.path("qt"), PYTHONPATH="/secret",
                                  QT_PLUGIN_PATH=self.path("plug") + ":/none", QT_QPA_PLATFORM_PLUGIN_PATH="/none")
        for text in ("LD_LIBRARY_PATH: entries 3, with Qt 5 1", "  entry 2: ~/qt (libQt5Core.so.5, libQt5XcbQpa.so.5)",
                     "  ~/plug (platforms/ with 1 files)", "  /none (no platforms/)",
                     "QT_QPA_PLATFORM_PLUGIN_PATH: /none (missing)", "QT_QPA_PLATFORM: not set", "DISPLAY: not set"):
            self.assertIn(text, lines)
        self.assertTrue(lines[1].endswith(", PYTHONPATH set"), lines[1])
        self.assertNotIn("secret", "\n".join(lines))

    def test_problems(self):
        rc, lines, _ = self.report(EMIRTOOL_QT_ENV="x")
        self.assertEqual(rc, 0)
        self.assertIn("EMIRTOOL_QT_ENV=x is not one of keep, libs, clean: libs is used", lines)
        rc, lines, _ = self.report(head=1)
        self.assertIn("PyQt5 cannot be imported in this environment: ImportError: libGL.so.1: cannot open shared "
                      "object file", lines)
        with mock.patch.object(qtreport.importlib.util, "find_spec", lambda name: None), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(qtreport.report(), 1)
        self.assertIn("PyQt5 is not installed", out.getvalue())

    def test_faulty_release(self):
        """One line behind that of the version, and the report goes on; also when that release ends the process."""
        text = ("PyQt5 5.15.12 is not usable: Qt does not find its own plugins with this release and can end with a "
                "segmentation fault. Run setup_emirpy.sh again, it installs the version of requirements.txt.")
        for version in ("5.15.9", "5.15.11"):
            self.assertNotIn("not usable", "\n".join(self.report(pyqt=version)[1]))
        rc, lines, starts = self.report(pyqt="5.15.12")
        self.assertEqual((lines[2], lines[3], lines.count(text)),
                         ("PyQt5 5.15.12, Qt 5.15.8, built for Qt 5.15.2", text, 1))
        self.assertTrue(lines[4].startswith("PyQt5.__file__"))
        self.assertEqual((rc, len(starts)), (0, 3))
        _, lines, starts = self.report(head=-11, _EMIRTOOL_PYQT5="5.15.12")
        self.assertTrue(lines[2].startswith("PyQt5 cannot be imported"))
        self.assertEqual((lines[3], len(starts)), (text, 3))
        self.assertNotIn(text, self.report(head=-11, _EMIRTOOL_PYQT5="5.15.11")[1])

    def test_time_limit(self):
        with mock.patch.object(qtreport, "TIMEOUT_S", 0.2), \
                mock.patch.object(qtreport, "_LAUNCHER", self.write("wait.py", b"import time; time.sleep(30)\n")):
            self.assertEqual(qtreport.start_qt(os.environ, "offscreen"), ("", "no answer within 0 s", ""))
            self.assertEqual(qtreport.own_plugins(os.environ), ("no answer within 0 s", False))


class Plugins(WorkDir):
    """own_plugins() with a stand-in for the process that loads Qt."""

    def test_paths(self):
        for name in ("PyQt5/Qt5/plugins/platforms/x.so", "PyQt5/nested/platforms/folder/x", "PyQt5x/platforms/x.so",
                     "other/platforms/x.so"):
            self.write(name, b"")
        os.mkdir(self.path("PyQt5", "bare"))
        os.symlink("PyQt5", self.path("link"))
        spec = mock.Mock(submodule_search_locations=[self.path("PyQt5")])
        for path, good, end in ((self.path("PyQt5/Qt5/plugins"), True, ""), (self.path("link/Qt5/plugins"), True, ""),
                                (self.path("PyQt5/bare"), False, " (no platforms/)"),
                                (self.path("PyQt5/nested"), False, " (platforms/ with 1 files)"),
                                (self.path("PyQt5"), False, ""), (self.path("PyQt5x"), False, ""),
                                (self.path("other"), False, ""), (self.path("PyQt5/../other"), False, ""),
                                ("/none/plugins", False, ""), ("PyQt5/Qt5/plugins", False, "")):
            with mock.patch.object(qtreport, "_start", lambda what, env: (0, json.dumps({"plugins": path}), "")), \
                    mock.patch.object(qtreport.importlib.util, "find_spec", lambda name: spec):
                self.assertEqual(qtreport.own_plugins({}), (qtreport.shorten(path) + end, good))

    def test_no_path(self):
        for answer, text in (((0, '{"plugins": ""}', ""), "an empty path"),
                             ((-11, "", ""), "QCoreApplication ended with exit code -11"),
                             ((1, "", "ImportError: x"), "QCoreApplication ended with exit code 1")):
            with mock.patch.object(qtreport, "_start", lambda what, env: answer):
                self.assertEqual(qtreport.own_plugins({}), (text, False))


@unittest.skipIf(qtenv.qt_lib_dir() is None, "no PyQt5 with a Qt of its own")
class RealQt(WorkDir):
    def test_own_plugins(self):
        text, good = qtreport.own_plugins(qtenv.plan(os.environ) or os.environ)
        self.assertTrue(good, text)
        self.assertRegex(text, r"/PyQt5/Qt5?/plugins$")

    def test_report(self):
        """Without a display; only the variant of the window has to start here, the shell may have a Qt of its own."""
        old = os.environ.get("LD_LIBRARY_PATH")
        env = dict(os.environ, _EMIRTOOL_PLATFORM="linux", QT_PLUGIN_PATH="/elsewhere",
                   LD_LIBRARY_PATH="/somewhere" + (":" + old if old else ""))
        env.pop("DISPLAY", None)
        p = subprocess.run([sys.executable, os.path.join(ROOT, "emir.py"), "--qt-report"], cwd=self.d, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual((p.returncode, p.stderr), (0, ""), p.stdout)
        lines = p.stdout.splitlines()
        self.assertEqual([x.split()[1] for x in lines if x.startswith("variant ")], ["keep:", "libs:", "clean:"])
        self.assertRegex(lines[-1], r"^result \(offscreen\): keep \w+, libs starts, clean \w+; the window uses libs$")
        self.assertIn("  offscreen: ok offscreen", lines)
        self.assertIn("  qt.conf of PyQt5: found", lines)
        self.assertNotRegex(p.stdout, "%s(?![\\w.-])" % os.path.expanduser("~"))
        if sys.prefix != sys.base_prefix:
            self.assertNotIn(sys.prefix + "/", p.stdout)
            self.assertIn("PyQt5.__file__: <env>/", p.stdout)


if __name__ == "__main__":
    unittest.main()
