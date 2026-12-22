"""The command line as the engineer uses it: emir.py in a subprocess, the stub as the wrapper."""
import json
import os
import signal
import subprocess
import sys
import unittest

from common import FAKE_CMD, GOLDEN, ROOT, WorkDir, alive, wait_for

from emirtool import __version__
from emirtool import xcalibre as X
from emirtool.setup import Setup

EMIR = [sys.executable, os.path.join(ROOT, "emir.py")]
NAMES = ["--lib", "mylib", "--cell", "mycell"]
STUB = NAMES + ["--xcalibre", FAKE_CMD]
OUT = ["--lpe-output", "{cell}.spf"]


class Cli(WorkDir):
    def emir(self, *args):
        """(exit code, stdout lines, stderr) of emir.py started in the work directory."""
        p = subprocess.run(EMIR + list(args), cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        self.assertNotIn("Traceback", p.stderr)
        return p.returncode, p.stdout.splitlines(), p.stderr

    def save(self, **changes):
        for k, v in changes.items():
            setattr(self.ex, k, v)
        Setup(self.ex).save(self.path("emirtool.json"))

    def test_print(self):
        self.install()
        rc, out, _ = self.emir("--print", *NAMES)
        self.assertEqual(rc, 0)
        self.assertIn("cdl: xcalibre -cdl -lib mylib -cell mycell -view schematic -s ./CDLOUT/mycell.cdl", out)
        self.assertEqual([x[:4] for x in out if ": xcalibre " in x], ["cdl:", "gds:", "lpe:"])
        with open(GOLDEN) as fh:
            self.assertEqual(out[-16:], fh.read().splitlines())
        self.assertEqual(os.listdir(self.d), ["bin"])
        rc, out, _ = self.emir("--print", "--steps", "gds")
        self.assertEqual(rc, 1)
        self.assertIn("problem: cell is empty", out)
        self.assertEqual([x[:4] for x in out if ": xcalibre " in x], ["gds:"])

    def test_unchecked_and_version(self):
        rc, out, _ = self.emir("--unchecked")
        self.assertEqual((rc, out), (0, X.unchecked_report()))
        self.assertEqual(self.emir("--version")[:2], (0, ["EMIRTool %s" % __version__]))

    def test_usage_errors(self):
        for args in (["--print", "--extract"], ["--extract", "--steps", "drc"], ["--extract", "--steps", ""],
                     ["--print", "--force"], ["--write-cfg", "--steps", "cdl"], ["none.json", "--print"], ["--nope"]):
            self.assertEqual(self.emir(*args)[0], 2, args)
        self.assertEqual(os.listdir(self.d), [])

    def test_corrupt_setup(self):
        self.write("emirtool.json", b"{")
        rc, _, err = self.emir("--print")
        self.assertEqual(rc, 1)
        self.assertIn("emirtool.json is not valid JSON", err)

    def test_write_cfg(self):
        self.save()
        self.write("emir.cfg", b"NUM_CORES: 4\n")
        rc, out, _ = self.emir("--write-cfg")
        self.assertEqual(rc, 1)
        self.assertIn("--force", out[-1])
        self.assertEqual(self.read("emir.cfg"), b"NUM_CORES: 4\n")
        rc, out, _ = self.emir("--write-cfg", "--force")
        self.assertEqual((rc, out[-1]), (0, "CFG PASS: 16 keys in " + self.path("emir.cfg")))
        with open(GOLDEN, "rb") as fh:
            self.assertEqual(self.read("emir.cfg"), fh.read())
        # the hash went to the setup file: a changed setup replaces the tool's own file without --force
        s = Setup.load(self.path("emirtool.json"))
        s.extraction.cfg[0][1] = "8"
        s.save()
        self.assertEqual(self.emir("--write-cfg", "--cell", "other")[0], 0)
        self.assertTrue(self.read("emir.cfg").startswith(b"NUM_CORES: 8\n"))
        self.assertEqual(Setup.load(self.path("emirtool.json")).extraction.cell, "mycell")   # override not saved
        s = json.loads(self.read("emirtool.json"))
        s["extraction"]["cfg"][0][1] = "0"
        self.write("emirtool.json", json.dumps(s).encode())
        rc, out, _ = self.emir("--write-cfg")
        self.assertEqual((rc, out[-1]), (1, "CFG FAIL: not written, 1 problem(s)"))

    def test_write_cfg_elsewhere_keeps_the_ownership(self):
        self.save()
        self.emir("--write-cfg")
        before = self.read("emirtool.json")
        os.mkdir(self.path("other"))
        s = json.loads(before)
        s["extraction"]["cfg"][0][1] = "8"
        self.write("emirtool.json", json.dumps(s).encode())
        self.assertEqual(self.emir("--write-cfg", "--workdir", "other")[0], 0)
        self.assertEqual(self.emir("--write-cfg")[0], 0)              # emir.cfg here is still known as its own

    def test_extract_pass(self):
        rc, out, err = self.emir("--extract", *(STUB + OUT))
        self.assertEqual((rc, out[-1], err), (0, "EXTRACT PASS: 3 of 3 steps ok", ""))
        self.assertEqual(sum(x.startswith("PASS ") for x in out), 12)
        self.assertEqual(sum(x.startswith("[") and FAKE_CMD in x for x in out), 3)
        self.assertEqual([c["cwd"] for c in self.trace()], [self.d] * 3)
        rc, out, _ = self.emir("--extract", "--steps", "gds,cdl", *STUB)
        self.assertEqual((rc, out[-1]), (0, "EXTRACT PASS: 2 of 2 steps ok"))
        self.assertEqual([c["step"] for c in self.trace()][3:], ["cdl", "gds"])

    def test_extract_with_setup_file(self):
        self.save()
        os.mkdir(self.path("elsewhere"))
        p = subprocess.run(EMIR + [self.path("emirtool.json"), "--extract"], cwd=self.path("elsewhere"),
                           stdout=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout)
        run = json.loads(self.read("emirtool_runs/extract/mycell/run.json"))
        self.assertEqual(run["setup"], self.path("emirtool.json"))
        self.assertEqual(Setup.load(self.path("emirtool.json")).extraction.cfg_written_sha256, run["cfg"]["sha256"])

    def test_extract_fail(self):
        os.environ["FAKE_XCALIBRE"] = "exit-gds=3"
        rc, out, _ = self.emir("--extract", *(STUB + OUT))
        self.assertEqual((rc, out[-1]), (1, "EXTRACT FAIL: gds failed: gds.exit got 3 expected 0 -- look at: "
                                         + self.path("emirtool_runs/extract/mycell/gds.console.log")))
        self.assertIn("[lpe] skipped, 0.0 s", out)

    def test_extract_unverified(self):
        rc, out, _ = self.emir("--extract", *STUB)
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].startswith("EXTRACT UNVERIFIED: lpe unverified: "), out[-1])
        self.assertIn("Expected result file (lpe_output, --lpe-output PATTERN) is not set", out[-1])

    def test_extract_not_started(self):
        rc, out, _ = self.emir("--extract", "--cell", "mycell", "--xcalibre", FAKE_CMD)
        self.assertEqual((rc, out[-1]), (1, "EXTRACT FAIL: not started, 1 problem(s)"))
        self.write("emir.cfg", b"mine\n")
        rc, out, _ = self.emir("--extract", *(STUB + OUT))
        self.assertEqual(rc, 1)
        self.assertIn("--force", out[-1])
        self.assertEqual((self.trace(), self.read("emir.cfg")), ([], b"mine\n"))
        self.assertEqual(self.emir("--extract", "--force", *(STUB + OUT))[0], 0)
        rc, out, _ = self.emir("--extract", "--xcalibre", "/no/xcalibre", *(NAMES + OUT))
        self.assertEqual(rc, 1)
        self.assertEqual(out[-1], "EXTRACT FAIL: not started, 1 problem(s)")
        self.assertIn("problem: xcalibre command: '/no/xcalibre' is not an executable file (an alias", "\n".join(out))

    def test_signals_cancel_the_run(self):
        os.environ["FAKE_XCALIBRE"] = "spawn-child,sleep=30"
        for n, sig in enumerate((signal.SIGINT, signal.SIGTERM, signal.SIGHUP), 1):
            # a test started with `&` or nohup would hand down an ignored signal: a caught one is reset by exec
            old = signal.signal(sig, signal.default_int_handler)
            self.addCleanup(signal.signal, sig, old)
            p = subprocess.Popen(EMIR + ["--extract"] + STUB + OUT, cwd=self.d, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, universal_newlines=True)
            call = wait_for(lambda: len(self.trace()) == n and self.trace()[-1])
            p.send_signal(sig)
            out, err = p.communicate(timeout=30)
            self.assertEqual((p.returncode, err), (1, ""))
            self.assertTrue(out.splitlines()[-1].startswith("EXTRACT FAIL: cdl cancelled: cancelled by the user"), out)
            wait_for(lambda: not alive(call["pid"]) and not alive(call["child"]))

    def test_closed_pipe(self):
        """`emir.py --extract | head -1`: the run goes on to its end."""
        p = subprocess.Popen(EMIR + ["--extract"] + STUB + OUT, cwd=self.d, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, universal_newlines=True)
        p.stdout.close()
        err = p.stderr.read()
        p.stderr.close()
        self.assertEqual((p.wait(60), err), (0, ""))
        self.assertEqual(len(self.trace()), 3)

    def test_gui_without_qt(self):
        """No Qt binding: exit code 2 and the way to install it, no traceback."""
        self.write("fake/pyqtgraph/__init__.py", b"raise ImportError('no pyqtgraph here')\n")
        os.environ["PYTHONPATH"] = self.path("fake")
        rc, _, err = self.emir()
        self.assertEqual(rc, 2)
        self.assertIn("no pyqtgraph here", err)
        self.assertIn("requirements.txt", err)


if __name__ == "__main__":
    unittest.main()
