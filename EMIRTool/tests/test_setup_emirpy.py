"""setup_emirpy.sh with a stub interpreter (tests/fake_python.py): no network, no real environment.

Run:  cd EMIRTool && python3 -m unittest tests/test_setup_emirpy.py
The script sees a PATH of its own that holds the system commands it needs and the stub, never a real Python.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT  # noqa: E402
from fake_python import write_exe  # noqa: E402

SCRIPT = os.path.join(ROOT, "setup_emirpy.sh")
REQUIREMENTS = os.path.join(ROOT, "requirements.txt")
TOOLS = ("bash", "sh", "basename", "cat", "dirname", "env", "grep", "ls", "mktemp", "rm", "sed", "tail")
BASH, ZSH, TCSH = (shutil.which(s) for s in ("bash", "zsh", "tcsh"))
SHELLS = {"bash": [BASH, "--noprofile", "--norc"], "zsh": [ZSH, "-f"]}
# state of a shell: options, variables, functions; the variables a shell changes by itself are left out
STATE = {
    "bash": "{ set +o; shopt -p; compgen -v; declare -F; } | grep -vE '^(_|PIPESTATUS|BASH_.*|FUNCNAME|COLUMNS|LINES)$'",
    "zsh": "{ setopt; print -l ${(ko)parameters}; print -l ${(ko)functions}; }",
}


@unittest.skipIf(BASH is None, "no bash")
class SetupEmirpy(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="emirpy test ")          # a blank in every path
        self.addCleanup(td.cleanup)
        self.d = os.path.realpath(td.name)
        self.bin = os.path.join(self.d, "bin")
        self.env_dir = os.path.join(self.d, "the env")
        os.mkdir(self.bin)
        for tool in TOOLS:
            os.symlink(shutil.which(tool), os.path.join(self.bin, tool))
        write_exe(self.path("bin", "python3"))
        self.conf = {}
        self.env = {"PATH": self.bin, "HOME": self.d, "TMPDIR": self.d, "SHELL": "/bin/bash",
                    "FAKE_PYTHON_TRACE": self.path("trace"), "_EMIRPY_SYSTEM_BIN": self.path("system")}

    def path(self, *parts):
        return os.path.join(self.d, *parts)

    def call(self, argv, **env):
        """(exit code, stdout, stderr) of a command; self.calls: the calls of the stub it made."""
        open(self.path("trace"), "w").close()
        p = subprocess.run(argv, cwd=self.d, env=dict(self.env, FAKE_PYTHON=json.dumps(self.conf), **env),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=120)
        with open(self.path("trace")) as fh:
            self.calls = [json.loads(line) for line in fh]
        self.assertEqual([n for n in os.listdir(self.d) if n.startswith("emirpy.")], [])       # temporary files
        return p.returncode, p.stdout, p.stderr

    def run_script(self, *args, **env):
        return self.call([SCRIPT, "--dir", self.env_dir] + list(args), **env)

    def ok(self, *args, **env):
        rc, out, err = self.run_script(*args, **env)
        self.assertEqual((rc, err), (0, ""), out)
        self.assertIn("SETUP PASS: emirpy ready in %s (Python 3.9.6, PyQt5 5.15.11, PyQt5-Qt5 5.15.19, numpy 2.0.2, "
                      "PyQt5-sip 12.17.1)\n" % env.get("EMIRPY_DIR", self.env_dir), out)
        self.assertNotIn("FAIL", out)
        return out

    def bad(self, check, *args, **env):
        """A run that fails; the final line names the check. Returns the output."""
        rc, out, err = self.run_script(*args, **env)
        self.assertEqual((rc, err), (1, ""), out)
        self.assertTrue(out.splitlines()[-1].startswith("SETUP FAIL: %s got " % check), out)
        self.assertIn("\nFAIL %s got " % check, "\n" + out)
        return out

    def pip_calls(self):
        return [c[4:] for c in self.calls if c[1:4] == ["-I", "-m", "pip"]]

    # ---------------------------------------------------------------- install
    def test_fresh_install(self):
        out = self.ok()
        py, env_py = self.path("bin", "python3"), os.path.join(self.env_dir, "bin", "python")
        self.assertEqual(self.calls, [
            [py, "-c", "CODE", "ctypes", "zlib", "ssl"],
            [py, "-I", "-m", "venv", "--prompt", "emirpy", self.env_dir],
            [env_py, "-c", "CODE", "ctypes", "zlib", "ssl"],
            [env_py, "-I", "-m", "pip", "install", "--upgrade", "--retries", "1", "pip"],
            [env_py, "-I", "-m", "pip", "install", "-r", REQUIREMENTS],
            [env_py, "-I", "-m", "pip", "check"]]
            + [[env_py, "-I", "-c", "CODE", "import", "PyQt5", "PyQt5"],
               [env_py, "-I", "-c", "CODE", "version", "PyQt5-Qt5"],
               [env_py, "-I", "-c", "CODE", "import", "numpy", "numpy"],
               [env_py, "-I", "-c", "CODE", "version", "PyQt5-sip"]]
            + [[env_py, "-I", "-c", "CODE", "qt", "plugins", ROOT],
               [env_py, os.path.join(ROOT, "emir.py"), "qt-child", "info", {}]]
            + [[env_py, "-I", "-c", "CODE", "qt", "offscreen", ROOT],
               [env_py, os.path.join(ROOT, "emir.py"), "qt-child", "qt",
                {"QT_QPA_PLATFORM": "offscreen"}]])
        self.assertEqual([tuple(x.split()[:2]) for x in out.splitlines() if x.split()[0] in ("PASS", "FAIL", "SKIP")],
                         [("PASS", n) for n in ("python.version", "python.modules", "venv.python",
                                                "venv.activate", "pip.install", "pip.check", "import.PyQt5",
                                                "package.PyQt5-Qt5", "import.numpy", "qt.plugins", "qt.offscreen")]
                         + [("SKIP", "qt.display")])
        lines = [x.strip() for x in out.splitlines()]
        first = lines.index("Enable it in your shell:") + 1
        self.assertTrue(lines[first].startswith("source '%s/bin/activate' " % self.env_dir), lines[first])
        self.assertTrue(lines[first + 1].startswith("source '%s/bin/activate.csh' " % self.env_dir))
        self.assertIn(os.path.join(ROOT, "emir.py"), lines[-1])

    def test_second_run_updates(self):
        self.ok()
        keep = os.path.join(self.env_dir, "keep")
        open(keep, "w").close()
        os.remove(self.path("bin", "python3"))                            # not needed any more
        self.assertIn("exists, is updated", self.ok())
        self.assertFalse([c for c in self.calls if "venv" in c])
        self.assertEqual(self.pip_calls()[1], ["install", "-r", REQUIREMENTS])
        self.assertTrue(os.path.exists(keep))
        self.assertIn("exists, is updated", self.ok(PYTHON="/no/python"))

    def test_other_python_for_an_existing_environment(self):
        self.ok()
        write_exe(self.path("bin", "python3.12"))
        self.conf["version"] = {"python3.12": "3.12.1"}
        self.assertIn("keeps its Python 3.9.6; --recreate builds it with python3.12 (3.12.1)",
                      self.ok("--python", "python3.12"))

    def test_recreate(self):
        self.ok()
        keep = os.path.join(self.env_dir, "keep")
        open(keep, "w").close()
        self.assertIn("removed and built again", self.ok("--recreate"))
        self.assertTrue([c for c in self.calls if "venv" in c])
        self.assertFalse(os.path.exists(keep))

    def test_recreate_keeps_the_old_one_without_an_interpreter(self):
        self.ok()
        os.remove(self.path("bin", "python3"))
        self.bad("python.version", "--recreate")
        self.assertTrue(os.path.exists(os.path.join(self.env_dir, "pyvenv.cfg")))

    def test_other_directories_are_never_touched(self):
        os.mkdir(self.env_dir)
        keep = os.path.join(self.env_dir, "keep")
        open(keep, "w").close()
        for args in ((), ("--recreate",)):
            self.assertIn("no pyvenv.cfg", self.bad("venv.python", *args))
            self.assertEqual((os.listdir(self.env_dir), self.calls), (["keep"], []))
        os.remove(keep)
        self.ok()                                                         # an empty directory is fine

    def test_moved_environment(self):
        self.ok()
        os.rename(self.env_dir, self.path("moved"))
        out = self.call([SCRIPT, "--dir", "moved"])[1]
        self.assertIn("\nSETUP FAIL: venv.activate got ", out)
        self.assertIn("--recreate", out)

    def test_wheels(self):
        os.mkdir(self.path("my wheels"))
        source = ["--no-index", "--find-links", self.path("my wheels")]
        self.ok("--wheels", "my wheels")
        self.assertEqual(self.pip_calls(), [["install"] + source + ["-r", REQUIREMENTS], ["check"]])
        open(self.path("my wheels", "pip-24.0-py3-none-any.whl"), "w").close()
        self.ok("--wheels", "my wheels")
        self.assertEqual(self.pip_calls()[0], ["install", "--upgrade", "--retries", "1"] + source + ["pip"])
        self.assertEqual(self.run_script("--wheels", "none")[0], 2)

    def test_directory_from_the_environment(self):
        other = self.path("other dir")
        rc, out, _ = self.call([SCRIPT], EMIRPY_DIR=other)
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.exists(os.path.join(other, "pyvenv.cfg")))
        self.ok(EMIRPY_DIR=self.env_dir)                                  # the option wins (both are the same here)
        self.assertEqual(self.call([SCRIPT, "--dir", self.env_dir], EMIRPY_DIR=self.path("third"))[0], 0)
        self.assertFalse(os.path.exists(self.path("third")))

    # ---------------------------------------------------------------- failures
    def test_venv_failure_leaves_nothing(self):
        self.conf["fail"] = {"venv": "ensurepip is not available"}
        self.assertIn("    ensurepip is not available\n", self.bad("venv.python"))
        self.assertFalse(os.path.exists(self.env_dir))

    def test_pip_failure(self):
        self.conf["fail"] = {"install": "ERROR: Could not connect"}
        out = self.bad("pip.install")
        self.assertIn("    ERROR: Could not connect\n", out)
        self.assertIn("--wheels DIR", out)
        self.assertEqual(self.pip_calls()[-1][0], "install")              # nothing is checked after it
        self.conf["fail"] = {"upgrade": "no network"}                     # only a note
        self.assertIn("pip was not upgraded: no network", self.ok())
        self.conf["fail"] = {"check": "a requires b"}
        self.assertIn("    a requires b\n", self.bad("pip.check"))

    def test_import_failure(self):
        self.conf["fail"] = {"import PyQt5": "ImportError: libGL.so.1", "qt offscreen": "no Qt"}
        out = self.bad("import.PyQt5")
        self.assertIn("FAIL import.PyQt5 got ImportError: libGL.so.1 expected importable, ==5.15.11\n", out)
        self.assertIn("\nFAIL qt.offscreen got ", out)                   # the remaining checks still run

    def test_versions(self):
        """Each installed version is compared with its pin; a package without a module by its metadata only."""
        out = self.ok()
        self.assertIn("PASS import.PyQt5 got 5.15.11 expected importable, ==5.15.11\n"
                      "PASS package.PyQt5-Qt5 got 5.15.19 expected ==5.15.19\n", out)
        for package, check, expected in (("PyQt5", "import.PyQt5", "importable, ==5.15.11"),
                                         ("PyQt5-Qt5", "package.PyQt5-Qt5", "==5.15.19")):
            for version in ("5.15.12", "5.15.1"):
                self.conf["installed"] = {package: version}
                self.assertIn("FAIL %s got %s expected %s\n" % (check, version, expected), self.bad(check))
        self.conf["installed"] = {"PyQt5-Qt5": None}
        self.assertRegex(self.bad("package.PyQt5-Qt5"), "FAIL package.PyQt5-Qt5 got .*PyQt5-Qt5.* expected ==5.15.19\n")
        self.conf["installed"] = {"PyQt5-sip": None}
        rc, out, _ = self.run_script()
        self.assertEqual(rc, 0)
        self.assertIn(", PyQt5-Qt5 5.15.19, numpy 2.0.2, PyQt5-sip version not known)\n", out)

    def test_numpy(self):
        """One check line, against the one pin."""
        out = self.ok()
        self.assertEqual(out.count("import.numpy"), 1)
        self.assertIn("PASS import.numpy got 2.0.2 expected importable, ==2.0.2\n", out)
        self.conf = {"installed": {"numpy": "2.2.6"}}
        self.assertIn("FAIL import.numpy got 2.2.6 expected importable, ==2.0.2\n", self.bad("import.numpy"))
        self.conf = {"fail": {"import numpy": "ImportError: no libstdc++"}}
        self.assertIn("FAIL import.numpy got ImportError: no libstdc++ expected importable, ==2.0.2\n",
                      self.bad("import.numpy"))

    def test_ranges(self):
        """Only an exact pin is compared; the script and a requirements.txt of its own in another folder."""
        tool = self.path("tool")
        os.mkdir(tool)
        shutil.copy(SCRIPT, tool)
        os.symlink(os.path.join(ROOT, "emirtool"), os.path.join(tool, "emirtool"))
        for text, line in (("PyQt5>=5.12", "PASS import.PyQt5 got 5.15.11 expected importable, >=5.12\n"),
                           ("PyQt5", "PASS import.PyQt5 got 5.15.11 expected importable\n"),
                           ("PyQt5 == 5.15.*", "PASS import.PyQt5 got 5.15.11 expected importable, ==5.15.*\n"),
                           ("PyQt5==5.15.11,<6", "PASS import.PyQt5 got 5.15.11 expected importable, ==5.15.11,<6\n"),
                           ("PyQt5==5.15.9 ; python_version > '3'  # x",
                            "FAIL import.PyQt5 got 5.15.11 expected importable, ==5.15.9\n"),
                           ("PyQt5-Qt5", "PASS package.PyQt5-Qt5 got 5.15.19 expected installed\n")):
            with open(os.path.join(tool, "requirements.txt"), "w") as fh:
                fh.write(text)                                            # the last line has no end
            rc, out, err = self.call([os.path.join(tool, "setup_emirpy.sh"), "--dir", self.env_dir])
            self.assertEqual((rc, err), (int(line.startswith("FAIL")), ""), out)
            self.assertIn(line, out)

    def test_plugins(self):
        """Where Qt looks for its plugins; the defect of PyQt5 5.15.12. More paths: Plugins in test_qtreport.py."""
        good = "PASS qt.plugins got <env>/site/PyQt5/Qt5/plugins expected inside the PyQt5 package\n"
        self.assertIn(good + "PASS qt.offscreen ", self.ok())
        again = "    PyQt5 5.15.12 has this defect: running this script again installs the versions of requirements.txt.\n"
        recreate = ("    PyQt5 5.15.11 is installed, which does not have the defect of PyQt5 5.15.12: the files of the "
                    "environment are incomplete or another Qt is used. Run this script with --recreate.\n")
        os.makedirs(self.path("bin2", "plugins", "platforms"))
        open(self.path("bin2", "plugins", "platforms", "x.so"), "w").close()
        for path, text in ((self.path("bin2", "plugins"), "~/bin2/plugins"),
                           ("/\udc80\u20ac", "/\\udc80\\u20ac")):                 # from freed memory: any character
            self.conf["plugins"] = path
            self.assertIn("FAIL qt.plugins got %s expected inside the PyQt5 package\n%sPASS qt.offscreen "
                          % (text, recreate), self.bad("qt.plugins"))
        self.conf = {"installed": {"PyQt5": "5.15.12"}, "killed": ["qt plugins"]}
        out = self.bad("import.PyQt5")                                    # the first failure is named
        self.assertIn("FAIL qt.plugins got QCoreApplication ended with exit code -9 expected inside the PyQt5 package\n"
                      + again, out)

    def test_display(self):
        self.assertIn("PASS qt.display got stub_default on :7 ", self.ok(DISPLAY=":7"))
        self.conf["fail"] = {"qt default": "could not connect to display"}
        out = self.bad("qt.display", DISPLAY=":7")
        self.assertIn("FAIL qt.display got QApplication ended with exit code 1 expected QApplication starts\n"
                      "    could not connect to display\n", out)

    def qt_starts(self):
        """Qt variables of the starts of Qt and of the tests, in order."""
        return [c[-1] for c in self.calls if isinstance(c[-1], dict)]

    def test_qt_starts_as_the_window_does(self):
        """The probes and the tests get the environment of qtenv.plan, and the check lines say so."""
        lib = os.path.join(self.env_dir, "site", "PyQt5", "Qt5", "lib")
        env = {"_EMIRTOOL_PLATFORM": "linux", "LD_LIBRARY_PATH": "/other/lib", "QT_PLUGIN_PATH": "/p", "DISPLAY": ":7"}
        out = self.ok("--test", **env)
        self.assertIn("PASS qt.offscreen got stub_offscreen, library path corrected expected QApplication starts\n"
                      "PASS qt.display got stub_default on :7, library path corrected expected ", out)
        starts = self.qt_starts()
        self.assertEqual([e.get("LD_LIBRARY_PATH") for e in starts], [lib + ":/other/lib"] * 4)
        self.assertEqual([e.get("QT_PLUGIN_PATH") for e in starts], ["/p"] * 4)
        self.assertNotIn("EMIRTOOL_SAVED_ENV", starts[3])                 # for the tests it is the original
        self.assertNotIn("corrected", self.ok("--test", EMIRTOOL_QT_ENV="keep", **env))
        self.assertEqual([e.get("LD_LIBRARY_PATH") for e in self.qt_starts()], ["/other/lib"] * 4)
        self.ok("--test", EMIRTOOL_QT_ENV="clean", **env)
        self.assertEqual([e.get("QT_PLUGIN_PATH") for e in self.qt_starts()], [None] * 4)
        self.assertNotIn("corrected", self.ok(DISPLAY=":7", _EMIRTOOL_PLATFORM="linux"))
        self.assertNotIn("corrected", self.ok(**dict(env, _EMIRTOOL_PLATFORM="darwin")))

    def test_report_after_a_failure(self):
        """Below the first Qt check that fails, once; started without -I, as the window."""
        env_py, report = os.path.join(self.env_dir, "bin", "python"), [os.path.join(ROOT, "emir.py"), "--qt-report"]
        self.ok(DISPLAY=":7")
        self.assertNotIn([env_py] + report, self.calls)
        for failing, first in ((["qt offscreen", "qt default"], "qt.offscreen"), (["qt default"], "qt.display")):
            self.conf["fail"] = dict((name, "Could not find the plugin") for name in failing)
            out = self.bad(first, DISPLAY=":7")
            self.assertIn("FAIL %s got QApplication ended with exit code 1 expected QApplication starts\n"
                          "    Could not find the plugin\n    QApplication ended with exit code 1\n"
                          "    stub report\n    result: stub\n" % first, out)
            self.assertEqual((out.count("stub report"), self.calls.count([env_py] + report)), (1, 1))
        self.conf["fail"]["report"] = "no report"                         # its exit code has no effect here
        self.assertIn("    no report\n", self.bad("qt.display", DISPLAY=":7"))

    def test_report_alone(self):
        rc, out, err = self.run_script("--qt-report")
        self.assertEqual((rc, out, self.calls), (1, "", []))
        self.assertIn("no environment in %s" % self.env_dir, err)
        self.ok()
        self.assertEqual(self.run_script("--qt-report"), (0, "stub report\nresult: stub\n", ""))
        self.assertEqual(len(self.calls), 1)
        self.conf["fail"] = {"report": "Qt does not start"}
        self.assertEqual(self.run_script("--qt-report"), (1, "Qt does not start\n", ""))
        self.conf["fail"] = {}
        code = '. "$1" --dir "$2" --qt-report; echo "${VIRTUAL_ENV:-not enabled}"'
        rc, out, _ = self.call(SHELLS["bash"] + ["-c", code, "x", SCRIPT, self.env_dir])
        self.assertEqual((rc, out), (0, "stub report\nresult: stub\nnot enabled\n"))

    def test_unit_tests(self):
        self.assertIn("PASS emirtool.tests got Ran 5 tests in 0.1s, OK expected OK\n", self.ok("--test"))
        self.assertEqual(self.calls[-1][1:-1], ["-m", "unittest", "discover", "-s", "tests"])
        self.conf["fail"] = {"unittest": "FAIL: test_x (a.B)\nFAILED (failures=1)"}
        out = self.bad("emirtool.tests", "--test")
        self.assertIn("got Ran 5 tests in 0.1s, FAILED (failures=1) expected OK\n    FAIL: test_x (a.B)\n", out)

    # ---------------------------------------------------------------- interpreter
    def test_interpreter_choice(self):
        self.conf["version"] = {"python3": "3.6.8", "python3.11": "3.11.2"}
        self.assertIn("got python3 is 3.6.8 expected >= 3.8", self.bad("python.version"))
        self.assertFalse(os.path.exists(self.env_dir))
        for name in ("python3.9", "python3.11"):
            write_exe(self.path("bin", name))
        rc, out, _ = self.run_script()
        self.assertIn("interpreter: %s (Python 3.11.2)" % self.path("bin", "python3.11"), out)
        self.assertEqual(rc, 0)
        out = self.bad("python.version", "--recreate", PYTHON="python3")   # a named one is not replaced silently
        self.assertIn("--python EXE", out)
        self.ok("--recreate", "--python", "python3.9", PYTHON="python3")
        os.remove(self.path("bin", "python3.9"))
        self.assertIn("got python3.9 not found", self.bad("python.version", "--recreate", "--python", "python3.9"))

    # ---------------------------------------------------------------- standard modules
    def started(self):
        """Interpreters asked for their version, without that of an environment."""
        return [c[0] for c in self.calls if c[1:3] == ["-c", "CODE"] and not c[0].startswith(self.env_dir)]

    def test_incomplete_interpreter_is_passed_over(self):
        write_exe(self.path("bin", "python3.11"))
        self.conf = {"version": {"python3": "3.12.4"}, "lacks": {"python3": ["zlib"]}}
        self.conf["version"]["python3.11"] = "3.9.6"
        out = self.ok()
        self.assertIn("passed over: python3 is 3.12.4 without zlib\ninterpreter: %s (Python 3.9.6)\n"
                      "PASS python.version got 3.9.6 expected >= 3.8\n"
                      "PASS python.modules got zlib, ssl expected zlib, ssl\n"
                      % self.path("bin", "python3.11"), out)
        self.assertNotIn("passed over", self.ok("--recreate", "--python", "python3.11"))

    def test_without_ctypes(self):
        """Not needed: a note, no effect on the choice or on the verdict, for a new and for an existing environment."""
        write_exe(self.path("bin", "python3.11"))
        self.assertNotIn("ctypes", self.ok())
        self.conf["lacks"] = {"python3": ["ctypes"]}
        text = ("PASS python.modules got zlib, ssl expected zlib, ssl\n"
                "note: this Python has no ctypes. EMIRTool does not need it; ")
        for args in (["--recreate"], [], ["--recreate", "--python", "python3"]):
            out = self.ok(*args)
            self.assertEqual((out.count(text), out.count("ctypes")), (1, 1), out)
            self.assertNotIn("passed over", out)
        self.assertFalse([c for c in self.pip_calls() if "uninstall" in c])

    def test_all_interpreters_incomplete(self):
        for name in ("bin/python3.11", "bin/python3.9", "system/python3"):
            write_exe(self.path(name))
        self.conf = {"version": {"python3.9": "3.7.1"},
                     "lacks": {"python3": ["zlib", "ssl"], "python3.11": ["zlib"]}}
        out = self.bad("python.modules")
        self.assertIn("tried: python3 is 3.9.6 without zlib, ssl, python3.11 is 3.9.6 without zlib, "
                      "python3.9 is 3.7.1, %s is 3.9.6 without zlib, ssl\n" % self.path("system", "python3"), out)
        self.assertEqual(out.splitlines()[-1],
                         "SETUP FAIL: python.modules got missing: zlib, ssl expected zlib, ssl")
        for text in ("OpenSSL", "--python EXE", "Nothing was created or changed."):
            self.assertIn(text, out)
        self.assertFalse(os.path.exists(self.env_dir))
        self.assertFalse([c for c in self.calls if "-m" in c])

    def test_named_interpreter_incomplete(self):
        write_exe(self.path("bin", "python3.11"))                         # complete, and not used instead
        self.conf["lacks"] = {"python3": ["zlib"]}
        for args, env in ((["--python", "python3"], {}), ([], {"PYTHON": "python3"})):
            out = self.bad("python.modules", *args, **env)
            self.assertIn("FAIL python.modules got missing: zlib expected zlib, ssl\n", out)
            self.assertEqual(self.started(), [self.path("bin", "python3")])
            self.assertFalse(os.path.exists(self.env_dir))

    def test_ssl_is_needed_for_downloads_only(self):
        self.conf["lacks"] = {"python3": ["ssl"]}
        self.assertIn("--wheels DIR", self.bad("python.modules"))
        os.mkdir(self.path("wheels"))
        self.assertIn("PASS python.modules got zlib expected zlib\n", self.ok("--wheels", "wheels"))
        self.assertIn("PASS python.modules got zlib expected ", self.ok("--wheels", "wheels"))
        self.assertIn("--recreate --python EXE", self.bad("python.modules"))          # the update needs it as well

    def test_environment_on_an_incomplete_interpreter(self):
        self.ok()
        with open(os.path.join(self.env_dir, "pyvenv.cfg"), "w") as fh:
            fh.write("version = 3.9.6\nlacks = zlib\n")
        before = self.tree()
        out = self.bad("python.modules")
        self.assertIn("built on the incomplete interpreter", out)
        self.assertIn("--recreate --python EXE", out)
        self.assertEqual((self.tree(), len(self.calls)), (before, 1))      # asked once, nothing else done
        self.conf["lacks"] = {"python3": ["zlib"]}
        self.bad("python.modules", "--recreate")                           # the old one stays without a better one
        self.assertEqual(self.tree(), before)
        self.conf["lacks"] = {}
        self.ok("--recreate")

    def tree(self):
        return sorted((os.path.join(d, f), os.stat(os.path.join(d, f)).st_mtime_ns)
                      for d, _, names in os.walk(self.env_dir) for f in names)

    def test_system_directory_after_path(self):
        write_exe(self.path("system", "python3.9"))
        os.symlink("python3.9", self.path("system", "python3"))            # two names of one interpreter
        self.conf["lacks"] = {"python3": ["zlib"], "python3.9": ["zlib"]}
        out = self.bad("python.modules")
        self.assertIn("tried: python3 is 3.9.6 without zlib, %s is 3.9.6 without zlib\n"
                      % self.path("system", "python3"), out)
        self.conf["lacks"] = {"python3": ["zlib"]}
        os.remove(self.path("system", "python3"))
        self.assertIn("interpreter: %s (" % self.path("system", "python3.9"), self.ok())
        self.assertEqual(self.started(), [self.path("bin", "python3"), self.path("system", "python3.9")])
        self.conf["lacks"] = {}
        self.assertNotIn("passed over", self.ok("--recreate"))              # PATH first
        self.assertEqual(self.started(), [self.path("bin", "python3")])

    def test_same_interpreter_behind_a_wrapper(self):
        """Started through one name it is incomplete (a wrapper with other libraries), through the other complete."""
        os.mkdir(self.path("system"))
        os.symlink(self.path("bin", "python3"), self.path("system", "python3.9"))
        self.conf["lacks"] = {"python3": ["zlib"]}
        self.assertIn("passed over: python3 is 3.9.6 without zlib\n", self.ok())

    def test_no_candidate_is_tried_twice(self):
        """The system directory on PATH as well: the same file is started once."""
        self.conf["lacks"] = {"python3": ["zlib"]}
        self.bad("python.modules", _EMIRPY_SYSTEM_BIN=self.bin)
        self.assertEqual(self.started(), [self.path("bin", "python3")])

    def test_no_interpreter(self):
        self.conf["fail"] = {"run": "broken"}
        self.assertIn("got python3 does not run expected", self.bad("python.version"))
        os.remove(self.path("bin", "python3"))
        self.assertIn("got no python3 and no python3.8 ... python3.13 on PATH", self.bad("python.version"))

    # ---------------------------------------------------------------- options
    def test_usage(self):
        for args in (("--nonsense",), ("extra",), ("--dir",), ("--dir", ""), ("--python", "--test")):
            rc, out, err = self.call([SCRIPT] + list(args))
            self.assertEqual((rc, out, self.calls), (2, "", []), args)
            self.assertIn("--help", err)
        rc, out, err = self.call([SCRIPT, "--help"])
        self.assertEqual((rc, err, self.calls), (0, "", []))
        for word in ("--dir", "--python", "--wheels", "--recreate", "--test", "EMIRPY_DIR", "source setup_emirpy.sh"):
            self.assertIn(word, out)

    # ---------------------------------------------------------------- sourced and other shells
    def source(self, shell, args, before="", after=""):
        """Source the script in a shell; (exit code, output, lines of the shell state added, lines removed)."""
        lines = [before, "s1=; s2=; rc=", "s1=$(%s)" % STATE[shell],
                 'source "%s" %s' % (SCRIPT, args), "rc=$?", "s2=$(%s)" % STATE[shell],
                 'printf "%s\\n" "$s1" >s1; printf "%s\\n" "$s2" >s2', 'echo "alive rc=$rc env=${VIRTUAL_ENV:-none}"',
                 'echo "python=$(command -v python)"', after]
        rc, out, err = self.call(SHELLS[shell] + ["-c", "\n".join(lines)])
        self.assertEqual((rc, err), (0, ""), out)
        states = []
        for name in ("s1", "s2"):
            with open(self.path(name)) as fh:
                states.append(set(fh.read().splitlines()))
        return out, states[1] - states[0], states[0] - states[1]

    def check_sourced(self, shell):
        by_activate = {"VIRTUAL_ENV", "_OLD_VIRTUAL_PATH", "deactivate", "declare -f deactivate"}
        env_py = os.path.join(self.env_dir, "bin", "python")
        out, new, gone = self.source(shell, "--dir 'the env'")
        self.assertIn("emirpy is active: %s\nalive rc=0 env=%s\npython=%s\n" % (env_py, self.env_dir, env_py), out)
        self.assertNotIn("Enable it in your shell", out)
        self.assertEqual((new - by_activate, gone), (set(), set()))
        self.assertIn("VIRTUAL_ENV", new)
        self.source(shell, "--dir 'the env'", before="set -eu", after="false || true")
        out, new, gone = self.source(shell, "--dir 'the env'", before="alias python=other\n"
                                     + ("shopt -s expand_aliases" if shell == "bash" else ""))
        self.assertIn("alias or function of this shell: use " + env_py, out)
        for args, rc in (("--dir 'the env'", 1), ("--nonsense 2>/dev/null", 2), ("--help", 0)):
            self.conf["fail"] = {"install": "no network"}
            out, new, gone = self.source(shell, args)
            self.assertIn("alive rc=%d env=none\npython=\n" % rc if shell == "zsh" else "alive rc=%d env=none\n" % rc,
                          out)
            self.assertEqual((new, gone), (set(), set()), args)

    def test_sourced_in_bash(self):
        self.check_sourced("bash")

    @unittest.skipIf(ZSH is None, "no zsh")
    def test_sourced_in_zsh(self):
        self.check_sourced("zsh")

    @unittest.skipIf(TCSH is None, "no tcsh")
    def test_executed_from_tcsh(self):
        rc, out, err = self.call([TCSH, "-f", "-c", "'%s' --dir 'the env'" % SCRIPT], SHELL="/bin/tcsh")
        self.assertEqual((rc, err), (0, ""))
        lines = out.splitlines()
        first = lines.index("Enable it in your shell:") + 1
        self.assertTrue(lines[first].startswith("  source '%s/bin/activate.csh' " % self.env_dir))
        self.assertTrue(lines[first + 1].startswith("  source '%s/bin/activate' " % self.env_dir))

    def test_started_with_another_shell(self):
        for shell in filter(None, (shutil.which(s) for s in ("sh", "dash", "zsh"))):
            rc, out, err = self.call([shell, SCRIPT, "--help"])
            self.assertEqual((rc, err), (0, ""), shell)
            self.assertTrue(out.startswith("Create or update"), shell)


if __name__ == "__main__":
    unittest.main()
