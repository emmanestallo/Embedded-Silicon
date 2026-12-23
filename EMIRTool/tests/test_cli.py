"""The command line as the engineer uses it: emir.py in a subprocess, the stub as the wrapper."""
import json
import os
import signal
import subprocess
import sys
import unittest

from common import FAKE_CMD, GOLDEN, OUT_FOLDERS, ROOT, FlowDir, WorkDir, alive, wait_for

from emirtool import __version__, asciimap
from emirtool import libscan as S
from emirtool import vcd2vec as V
from emirtool import xa as XA
from emirtool import xcalibre as X
from emirtool.setup import Setup

EMIR = [sys.executable, os.path.join(ROOT, "emir.py")]
NAMES = ["--lib", "mylib", "--cell", "mycell", "--verif-dir", "."]
STUB = NAMES + ["--xcalibre", FAKE_CMD]
OUT = ["--lpe-output", "{cell}.spf", "--target-pwra", "yes"]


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
        rc, out, _ = self.emir("--print", "--target-pwra", "yes", *NAMES)
        self.assertEqual(rc, 0)
        self.assertIn("cdl (in %s): xcalibre -cdl -lib mylib -cell mycell -view schematic -s ./CDLOUT/mycell.cdl"
                      % self.d, out)
        self.assertEqual([x[:4] for x in out if ": xcalibre " in x], ["cdl ", "gds ", "lpe "])
        with open(GOLDEN) as fh:
            self.assertEqual(out[-16:], fh.read().splitlines())
        self.assertEqual(sorted(os.listdir(self.d)), sorted(OUT_FOLDERS + ("bin",)))
        rc, out, _ = self.emir("--print", "--steps", "gds")
        self.assertEqual(rc, 1)
        self.assertIn("problem: cell is empty", out)
        self.assertEqual([x[:4] for x in out if ": xcalibre " in x], ["gds "])

    def test_unchecked_and_version(self):
        rc, out, _ = self.emir("--unchecked")
        self.assertEqual((rc, out), (0, X.unchecked_report() + [""]
                                     + V.unchecked_report() + [""] + XA.unchecked_report() + [""]
                                     + S.unchecked_report() + [""] + asciimap.unchecked_report()))
        self.assertEqual(self.emir("--version")[:2], (0, ["EMIRTool %s" % __version__]))

    def test_usage_errors(self):
        for args in (["--print", "--extract"], ["--extract", "--steps", "drc"], ["--extract", "--steps", ""],
                     ["--print", "--force"], ["--write-cfg", "--steps", "cdl"], ["none.json", "--print"], ["--nope"]):
            self.assertEqual(self.emir(*args)[0], 2, args)
        self.assertEqual(sorted(os.listdir(self.d)), sorted(OUT_FOLDERS))

    def test_libs_and_cells(self):
        folder = self.libs({"lib10": {}, "lib2": {}, "mylib": {"mycell": "schematic layout", "my#2dcell": "symbol",
                                                               "empty": ""}})
        rc, out, err = self.emir("--libs")
        self.assertEqual((rc, out[:-1]), (0, ["lib2", "lib10", "mylib"]))
        self.assertRegex(out[-1], "^3 libraries, folder %s, read in [0-9]+ ms$" % folder)
        self.assertIn("note: no setup file", err)                          # not among the names
        rc, out, _ = self.emir("--cells", "mylib")
        self.assertEqual((rc, out[:-1]), (0, ["empty\t(no views)", "my-cell\tsymbol", "mycell\tlayout schematic"]))
        self.assertRegex(out[-1], "^3 cells in library mylib, folder %s/mylib, read in [0-9]+ ms$" % folder)
        rc, out, _ = self.emir("--cells", "lib2")
        self.assertEqual((rc, len(out), out[-1][:23]), (0, 1, "0 cells in library lib2"))
        self.assertFalse(os.path.exists(self.path("emirtool.json")))
        for args, text in ((["--cells", "none"], "library 'none': library not found (%s)" % folder),
                           (["--cells", ""], "library '': no library is entered"),
                           (["--libs", "--lib-dir", "gone"], "folder does not exist (%s)" % self.path("gone")),
                           (["--cells", "mylib", "--lib-dir", "gone"],
                            "library 'mylib': no libraries folder (%s)" % self.path("gone")),
                           (["--libs", "--lib-dir", ""], "no libraries folder is named")):
            rc, out, err = self.emir(*args)
            self.assertEqual((rc, out), (1, []), args)
            self.assertIn("error: " + text, err)
        os.rename(folder, self.path("elsewhere"))
        self.assertEqual(self.emir("--libs", "--lib-dir", "elsewhere")[1][:-1], ["lib2", "lib10", "mylib"])
        self.assertEqual(self.emir("--libs", "--lib-dir", self.path("elsewhere"))[0], 0)
        self.assertEqual(self.emir("--libs", "--print")[0], 2)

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
        self.assertEqual((rc, out[-1], err), (0, "PREP PASS: 3 of 3 steps ok", ""))
        self.assertEqual(sum(x.startswith("PASS ") for x in out), 12)
        self.assertEqual(sum(x.startswith("[") and FAKE_CMD in x for x in out), 3)
        self.assertEqual([c["cwd"] for c in self.trace()], [self.d] * 3)
        rc, out, _ = self.emir("--extract", "--steps", "gds,cdl", "--overwrite", *STUB)
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 2 of 2 steps ok"))
        self.assertEqual([c["step"] for c in self.trace()][3:], ["cdl", "gds"])

    def test_extract_with_setup_file(self):
        self.save()
        os.mkdir(self.path("elsewhere"))
        p = subprocess.run(EMIR + [self.path("emirtool.json"), "--extract"], cwd=self.path("elsewhere"),
                           stdout=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout)
        run = json.loads(self.read("emirtool_runs/prep/mycell/run.json"))
        self.assertEqual(run["setup"], self.path("emirtool.json"))
        self.assertEqual(Setup.load(self.path("emirtool.json")).extraction.cfg_written_sha256, run["cfg"]["sha256"])

    def test_extract_fail(self):
        os.environ["FAKE_XCALIBRE"] = "exit-gds=3"
        rc, out, _ = self.emir("--extract", *(STUB + OUT))
        self.assertEqual((rc, out[-1]), (1, "PREP FAIL: gds failed: gds.exit got 3 expected 0 -- look at: "
                                         + self.path("emirtool_runs/prep/mycell/gds.console.log")))
        self.assertIn("[lpe] skipped, 0.0 s", out)

    def test_extract_unverified(self):
        rc, out, _ = self.emir("--extract", "--target-pwra", "yes", "--spf", "", *STUB)
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].startswith("PREP UNVERIFIED: lpe unverified: "), out[-1])
        self.assertIn("Power SPF file (spf_file, --spf PATTERN) is not set", out[-1])

    def test_extract_not_started(self):
        rc, out, _ = self.emir("--extract", "--cell", "mycell", "--verif-dir", ".", "--xcalibre", FAKE_CMD)
        self.assertEqual((rc, out[-1]), (1, "PREP FAIL: not started, 1 problem(s)"))
        self.write("emir.cfg", b"mine\n")
        rc, out, _ = self.emir("--extract", *(STUB + OUT))
        self.assertEqual(rc, 1)
        self.assertIn("--force", out[-1])
        self.assertEqual((self.trace(), self.read("emir.cfg")), ([], b"mine\n"))
        self.assertEqual(self.emir("--extract", "--force", *(STUB + OUT))[0], 0)
        rc, out, _ = self.emir("--extract", "--xcalibre", "/no/xcalibre", *(NAMES + OUT))
        self.assertEqual(rc, 1)
        self.assertEqual(out[-1], "PREP FAIL: not started, 1 problem(s)")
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
            self.assertTrue(out.splitlines()[-1].startswith("PREP FAIL: cdl cancelled: cancelled by the user"), out)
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
        self.write("fake/PyQt5/__init__.py", b"raise ImportError('no PyQt5 here')\n")
        os.environ["PYTHONPATH"] = self.path("fake")
        rc, _, err = self.emir()
        self.assertEqual(rc, 2)
        self.assertIn("the GUI cannot start (no PyQt5 here)", err)
        self.assertIn("requirements.txt", err)



class FlowCli(FlowDir):
    """The modes of the whole flow; the setup file holds the stubs."""

    def setUp(self):
        super(FlowCli, self).setUp()
        self.s.save()

    def emir(self, *args):
        p = subprocess.run(EMIR + list(args), cwd=self.d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        self.assertNotIn("Traceback", p.stderr)
        return p.returncode, p.stdout.splitlines(), p.stderr

    def test_whole_flow(self):
        rc, out, _ = self.emir("--prep", "--steps", "cdl,gds,lpe,subckt,sig,vec")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 6 of 6 steps ok"))
        self.assertEqual(sum(x.startswith("PASS ") for x in out), 22)
        rc, out, _ = self.emir("--run", "--mode", "initial")
        self.assertEqual((rc, out[-1]), (0, "RUN PASS: 3 of 3 checks ok"))
        self.s.run.windows = [["9n", "10n"]]
        self.s.save()
        rc, out, _ = self.emir("--run", "--mode", "emir")
        self.assertEqual((rc, out[-1]), (0, "RUN PASS: 4 of 4 checks ok"))
        path = self.path("ra.ratcl")
        self.assertIn("%s: old line: swin 1n 2n" % path, out)
        self.assertIn("%s: new line: swin 9n 10n" % path, out)

    def test_print_writes_nothing(self):
        before = sorted(os.listdir(self.d))
        rc, out, _ = self.emir("--print", "--steps", "subckt,sig")
        self.assertEqual(rc, 1)
        self.assertIn('sig: type in the Virtuoso CIW: load("get_pins.il")', out)
        self.assertIn("#out B[[3:0]]", out)
        rc, out, _ = self.emir("--print-run")
        self.assertEqual(rc, 1)
        self.assertTrue(any("mycell.cdl does not exist" in x for x in out))
        self.extracted()
        before += ["I0.subckt", "mycell.pwr.spf", "mycell.vec"]
        self.write("mycell_emir.sp", b"mine")
        self.s.run.windows = [["9n", "10n"]]
        self.s.save()
        rc, out, _ = self.emir("--print-run", "--mode", "emir")
        self.assertEqual(rc, 0, out)
        for line in ("deck: %s (foreign)" % self.path("mycell_emir.sp"), "vvdd VDD 0 dc=0.9", "old line: swin 1n 2n",
                     "new line: swin 9n 10n", "xa.cfg: -pwra 1, -ratcl ra.ratcl"):
            self.assertIn(line, out)
        self.assertTrue(any(x.startswith("needs --force: ") for x in out))
        self.assertEqual(sorted(os.listdir(self.d)), sorted(before + ["mycell_emir.sp"]))

    def test_refusals(self):
        rc, out, _ = self.emir("--run")
        self.assertEqual(rc, 1)
        self.assertRegex(out[-1], r"^RUN FAIL: not started, \d problem\(s\)$")
        self.extracted()
        self.write("mycell_initial.sp", b"mine")
        rc, out, _ = self.emir("--run")
        self.assertEqual(rc, 1)
        self.assertIn("(--force does it)", out[-1])
        self.assertEqual(self.emir("--run", "--force")[0], 0)
        self.write("I0.subckt", b"mine")
        rc, out, _ = self.emir("--prep", "--steps", "subckt")
        self.assertEqual((rc, "--force" in out[-1], self.read("I0.subckt")), (1, True, b"mine"))
        self.assertEqual(self.emir("--prep", "--steps", "subckt", "--force")[0], 0)
        for args in (["--print-run", "--force"], ["--run", "--steps", "cdl"], ["--run", "--mode", "x"],
                     ["--run", "--prep"], ["make-sig"], ["make-subckt", "--nope"]):
            self.assertEqual(self.emir(*args)[0], 2, args)

    def test_run_directory_override(self):
        self.extracted()
        os.mkdir(self.path("sim"))
        rc, out, _ = self.emir("--print-run", "--rundir", "sim")
        self.assertIn("EMIR folder: %s (exists)" % self.path("sim"), out)
        self.assertEqual(rc, 1)

    def test_scopes(self):
        self.assertEqual(self.emir("--scopes", "mycell.vcd")[:2],
                         (0, ["tb\tmodule", "tb.dut\tmodule", "tb.dut.u1\tbegin", "tb.dut.u2\tmodule"]))
        rc, out, err = self.emir("--scopes", "xa.cfg")
        self.assertEqual((rc, out), (1, []))
        self.assertIn("not a VCD header", err)

    def test_steps_by_hand(self):
        self.extracted()
        os.unlink(self.path("I0.subckt"))
        args = ["make-subckt", "--cell", "mycell", "--cdl", "CDLOUT/mycell.cdl", "--spf", "mycell.pwr.spf"]
        rc, out, _ = self.emir(*args)
        self.assertEqual((rc, out[-1], len(out)), (0, "STEP PASS: I0.subckt", 7))
        self.write("mycell.pwr.spf", b".SUBCKT mycell B A VDD VSS\n")
        rc, out, _ = self.emir(*args)
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].startswith("STEP FAIL: subckt.pins got position 1: CDL A, SPF B"), out[-1])
        rc, out, _ = self.emir("make-sig", "--raw", "mycell.pins.sig", "--out", "x.sig", "--vih", "1", "--voh", "1",
                               "--scope", "tb", "--supply", "VDD")
        self.assertEqual((rc, out[-1]), (0, "STEP PASS: x.sig"))
        self.assertIn(b"#in VSS\n#out B[[3:0]]\n", self.read("x.sig"))


if __name__ == "__main__":
    unittest.main()
