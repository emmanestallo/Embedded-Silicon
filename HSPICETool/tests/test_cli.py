"""Tests of the command line (hspice.py launcher + hspicetool.cli) with the fake simulator."""
import os
import shlex
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from hspicetool import setup as S  # noqa: E402
from hspicetool.analyses import Sweep  # noqa: E402

LAUNCHER = os.path.join(ROOT, "hspice.py")
FAKE_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(os.path.join(HERE, "fake_hspice.py")))
NETLIST = "cli test amp\n.param wn=1u\nvin in 0 dc 0 ac 1\nm1 out in 0 0 zz_nfet w=wn l=0.1u\nr1 out 0 1k\n.end\n"


def run_cli(args, cwd):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, LAUNCHER] + args, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True, timeout=120, env=env)
    return p.returncode, p.stdout, p.stderr


class Cli(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.d = self._td.name
        self.nl = os.path.join(self.d, "my amp.sp")
        with open(self.nl, "w") as fh:
            fh.write(NETLIST)
        os.makedirs(os.path.join(self.d, "models"))
        with open(os.path.join(self.d, "models", "m.lib"), "w") as fh:
            fh.write(".lib tt\n.endl\n.lib ss\n.endl\n")
        s = S.Setup.new(self.nl)
        lib = s.add_model(os.path.join(self.d, "models", "m.lib"), "lib", "tt")
        s.corners = [S.Corner("tt", True, {}, [27.0]), S.Corner("ss", True, {lib.id: "ss"}, [-40.0, 125.0])]
        s.simulator.command = FAKE_CMD
        s.add_analysis("TRAN", {"tstep": "1n", "tstop": "10n"}, Sweep("monte", count="10"))
        s.add_analysis("AC")
        s.monte.split_jobs = 2
        s.save(S.default_setup_path(self.nl))
        self.s = s
        self.cwd = os.path.join(self.d, "elsewhere")
        os.makedirs(self.cwd)

    def tearDown(self):
        self._td.cleanup()

    def test_deck(self):
        rc, out, err = run_cli([self.nl, "--deck"], self.cwd)
        self.assertEqual(rc, 0, out + err)
        lines = out.strip().splitlines()
        self.assertEqual(lines[-1], "PASS: 6 deck(s) written")
        decks = [l for l in lines if l.endswith(".sp")]
        self.assertEqual(len(decks), 6)                            # 3 corner/temp x 2 Monte chunks
        for p in decks:
            self.assertTrue(os.path.isfile(p), p)
            self.assertTrue(p.startswith(os.path.join(self.d, "output")))
        self.assertTrue(os.path.isfile(os.path.join(self.d, "output", "ss_m40C__mc6-10", "my_amp.sp")))

    def test_deck_problems_exit_1(self):
        self.s.measures.append(S.Measure("x", "NOISE", "MAX onoise"))
        self.s.save(S.default_setup_path(self.nl))
        rc, out, err = run_cli([self.nl, "--deck"], self.cwd)
        self.assertEqual(rc, 1, out + err)
        self.assertIn("problem:", out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("FAIL: "))

    def test_run_parallel(self):
        rc, out, err = run_cli([self.nl, "--run", "-j", "2"], self.cwd)
        self.assertEqual(rc, 0, out + err)
        lines = out.strip().splitlines()
        self.assertEqual(lines[-1], "PASS: 6/6 runs ok")
        rows = [l for l in lines if " ok " in l and "errors 0" in l]
        self.assertEqual(len(rows), 6)
        self.assertIn("2 at a time", out)
        lis = os.path.join(self.d, "output", "tt_27C__mc1-5", "my_amp.lis")
        self.assertTrue(os.path.isfile(lis))

    def test_run_failure(self):
        self.s.extra_lines = "* FAKE: fail\n"
        self.s.save(S.default_setup_path(self.nl))
        rc, out, err = run_cli([self.nl, "--run", "-j", "3"], self.cwd)
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL: 6 of 6 runs failed")
        self.assertIn("**error** fake failure", out)

    def test_two_decks_per_run(self):
        """A repeated .TRAN: --deck writes and prints two decks per run, --run runs both as jobs of their own, and a
        run passes only when both pass."""
        self.s.add_analysis("TRAN", {"tstep": "1n", "tstop": "20n"}, Sweep("monte", count="10"))
        self.s.save(S.default_setup_path(self.nl))
        rc, out, err = run_cli([self.nl, "--deck"], self.cwd)
        self.assertEqual(rc, 0, out + err)
        lines = out.strip().splitlines()
        self.assertEqual(lines[-1], "PASS: 12 deck(s) written for 6 run(s)")
        decks = [l for l in lines if l.endswith(".sp")]
        self.assertEqual(len(decks), 12)
        rd = os.path.join(self.d, "output", "ss_m40C__mc6-10")
        self.assertEqual(decks[6:8], [os.path.join(rd, "my_amp.sp"), os.path.join(rd, "my_amp__p2.sp")])
        self.assertTrue(any(l.startswith("note: ") and "each run is written as 2 decks" in l for l in lines))
        rc, out, err = run_cli([self.nl, "--run", "-j", "3"], self.cwd)
        self.assertEqual(rc, 0, out + err)
        lines = out.strip().splitlines()
        self.assertEqual(lines[-1], "PASS: 6/6 runs ok (12 jobs)")
        self.assertEqual(len([l for l in lines if " ok " in l and "errors 0" in l]), 12)
        self.assertTrue(any(l.startswith("tt_27C__mc1-5 [TRAN #2] ") for l in lines), out)
        for name in ("my_amp.lis", "my_amp__p2.lis"):
            self.assertTrue(os.path.isfile(os.path.join(rd, name)), name)
        # only the second deck of every run fails: every run fails
        self.s.extra_lines = "* FAKE: fail-deck my_amp__p2.sp\n"
        self.s.save(S.default_setup_path(self.nl))
        rc, out, err = run_cli([self.nl, "--run", "-j", "3"], self.cwd)
        self.assertEqual(rc, 1, out + err)
        lines = out.strip().splitlines()
        self.assertEqual(lines[-1], "FAIL: 6 of 6 runs failed (6 of 12 jobs failed)")
        self.assertEqual(len([l for l in lines if "[TRAN #2]" in l and " failed " in l]), 6)
        self.assertEqual(len([l for l in lines if "[TRAN #2]" not in l and " ok " in l and "errors 0" in l]), 6)

    def test_run_missing_simulator(self):
        self.s.simulator.command = "/no/such/hspice"
        self.s.save(S.default_setup_path(self.nl))
        rc, out, err = run_cli([self.nl, "--run"], self.cwd)
        self.assertEqual(rc, 1)
        self.assertIn("not_started", out)
        self.assertIn("/no/such/hspice", out)

    def test_closed_pipe(self):
        """stdout is a pipe whose reader has gone (as `| head -3` after three lines): no traceback, --unchecked
        exits 0, --run lets every simulation finish and keeps its own exit code."""
        def run_closed(args):
            r, w = os.pipe()
            os.close(r)                                            # reader gone before the first write
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            try:
                p = subprocess.Popen([sys.executable, LAUNCHER] + args, cwd=self.cwd, stdout=w,
                                     stderr=subprocess.PIPE, universal_newlines=True, env=env)
            finally:
                os.close(w)
            _, err = p.communicate(timeout=120)
            return p.returncode, err
        rc, err = run_closed(["--unchecked"])
        self.assertEqual((rc, err), (0, ""))
        rc, err = run_closed([self.nl, "--deck"])
        self.assertEqual((rc, err), (0, ""))
        rc, err = run_closed([self.nl, "--run", "-j", "2"])
        self.assertEqual((rc, err), (0, ""))
        lis = [os.path.join(self.d, "output", r, "my_amp.lis") for r in ("tt_27C__mc1-5", "tt_27C__mc6-10",
               "ss_m40C__mc1-5", "ss_m40C__mc6-10", "ss_125C__mc1-5", "ss_125C__mc6-10")]
        self.assertEqual([p for p in lis if not os.path.isfile(p)], [])   # every run finished
        self.s.extra_lines = "* FAKE: fail\n"
        self.s.save(S.default_setup_path(self.nl))
        rc, err = run_closed([self.nl, "--run", "-j", "3"])
        self.assertEqual((rc, err), (1, ""))                       # the run's own exit code

    def test_other_modes(self):
        rc, out, err = run_cli(["--unchecked"], self.cwd)
        self.assertEqual(rc, 0)
        self.assertIn(".SNOSC", out)
        self.assertNotIn(".HBOSC (", out)                  # .HBOSC ran on the server (postfile O7): no longer listed
        rc, out, err = run_cli(["--version"], self.cwd)
        self.assertEqual(rc, 0)
        self.assertIn("HSPICETool", out + err)
        rc, out, err = run_cli([], self.cwd)
        self.assertEqual(rc, 2)
        rc, out, err = run_cli([os.path.join(self.d, "missing.sp"), "--deck"], self.cwd)
        self.assertEqual(rc, 2)
        self.assertIn("not found", err)

    def test_setup_option_reaches_gui(self):
        """--setup <file> is passed to the setup window (in process, the GUI entry point replaced)."""
        from unittest import mock
        from hspicetool import cli
        try:
            import hspicetool.gui.app as gui_app
        except ImportError as e:
            self.skipTest("hspicetool.gui.app not importable: %s" % e)
        calls = []
        custom = os.path.join(self.d, "other setup.json")
        with mock.patch.object(gui_app, "main", lambda *a, **k: calls.append((a, k)) or 0):
            self.assertEqual(cli.main([self.nl, "--setup", custom]), 0)
            self.assertEqual(cli.main([self.nl, "--theme", "light"]), 0)
            self.assertEqual(cli.main([self.nl, "--restore"]), 0)
            self.assertEqual(cli.main([self.nl, "--restore", "--setup", custom]), 0)
        nl = os.path.abspath(self.nl)
        self.assertEqual(calls[0], ((nl, None, os.path.abspath(custom)), {"restore": False}))
        self.assertEqual(calls[1], ((nl, "light", None), {"restore": False}))
        self.assertEqual(calls[2], ((nl, None, None), {"restore": True}))
        self.assertEqual(calls[3], ((nl, None, os.path.abspath(custom)), {"restore": True}))
        self.assertEqual(len(calls), 4)

    def test_restore_is_for_the_window_only(self):
        for mode in ("--deck", "--run"):
            rc, out, err = run_cli([self.nl, mode, "--restore"], self.cwd)
            self.assertEqual(rc, 2, out + err)
            self.assertIn("--restore applies to the setup window only", err)
        self.assertFalse(os.path.exists(os.path.join(self.d, "output")))

    def test_generated_deck_refused(self):
        """A deck written by HSPICETool given as the netlist: exit code 2, the message names the run and the netlist,
        nothing is written (GUI start, --deck, --run); the GUI entry point is never reached."""
        from unittest import mock
        from hspicetool import cli, deck
        from hspicetool.netlist import scan
        run = deck.expand_runs(self.s)[0]
        dk = str(deck.write_run(self.s, scan(self.nl), run)[0])
        self.assertEqual(deck.generated_deck_source(dk), os.path.abspath(self.nl))

        def tree():
            out = []
            for root, dirs, files in os.walk(self.d):
                out += [os.path.join(root, f) for f in files] + [os.path.join(root, x) for x in dirs]
            return sorted(out)
        before = tree()
        want = ("error: %s is a deck written by HSPICETool for run %s, not a netlist. It was generated from %s; open "
                "that netlist instead." % (dk, run.label, os.path.abspath(self.nl)))
        for args in ([dk], [dk, "--deck"], [dk, "--run"], [dk, "--restore"], [dk, "--setup", self.nl + ".x.json"]):
            rc, out, err = run_cli(args, self.cwd)
            self.assertEqual(rc, 2, (args, out, err))
            self.assertEqual(err.strip(), want, args)
            self.assertEqual(out, "", args)
            self.assertEqual(tree(), before, args)
        try:
            import hspicetool.gui.app as gui_app
        except ImportError as e:
            self.skipTest("hspicetool.gui.app not importable: %s" % e)
        import io
        calls, err = [], io.StringIO()
        with mock.patch.object(gui_app, "main", lambda *a, **k: calls.append(a) or 0), mock.patch("sys.stderr", err):
            self.assertEqual(cli.main([dk]), 2)
        self.assertEqual(calls, [])
        self.assertEqual(err.getvalue().strip(), want)

    def test_view_reaches_viewer(self):
        """--view <paths> calls the viewer's main(argv) with absolute paths (and --theme=<name>)."""
        from unittest import mock
        from hspicetool import cli
        try:
            import hspicetool.gui.viewer.window as vw
        except ImportError as e:
            self.skipTest("viewer not importable: %s" % e)
        with mock.patch.object(vw, "main", autospec=True, return_value=0) as m:
            self.assertEqual(cli.main(["--view", self.d, "--theme", "light"]), 0)
            self.assertEqual(cli.main(["--view", "rel dir"]), 0)
        self.assertEqual(m.call_args_list[0], mock.call([os.path.abspath(self.d), "--theme=light"]))
        self.assertEqual(m.call_args_list[1], mock.call([os.path.abspath("rel dir")]))

    def test_gui_module_missing_message(self):
        for mod, args in (("app", [self.nl]), ("viewer", ["--view", self.d])):
            base = os.path.join(ROOT, "hspicetool", "gui", mod)
            if os.path.exists(base + ".py") or os.path.isdir(base):
                continue                                           # the GUI task has delivered it
            rc, out, err = run_cli(args, self.cwd)
            self.assertEqual(rc, 2, out + err)
            self.assertIn("hspicetool.gui.%s" % mod, err)
            self.assertIn("not installed yet", err)


if __name__ == "__main__":
    unittest.main()
