"""Tests of hspicetool.runner with tests/fake_hspice.py as the simulator (never a real one)."""
import os
import shlex
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

from hspicetool import runner as R  # noqa: E402
from hspicetool.setup import Simulator  # noqa: E402

FAKE = os.path.join(HERE, "fake_hspice.py")
FAKE_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(FAKE))


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                   # a zombie still answers kill(0): look at its state
        with open("/proc/%d/stat" % pid) as fh:
            return fh.read().split(")")[-1].split()[0] not in ("Z", "X")
    except (FileNotFoundError, ProcessLookupError):
        return False                       # reaped between kill(0) and the read (systemd --user subreaper)
    except OSError:
        return True


class RunnerBase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.d = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def deck(self, label, directives, stem="amp"):
        d = os.path.join(self.d, "output", label)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, stem + ".sp")
        with open(p, "w") as fh:
            fh.write("* title\n" + "".join("* FAKE: %s\n" % x for x in directives) + "r1 a 0 1\n.op\n.END\n")
        return p

    def job(self, label, directives, command=FAKE_CMD, threads=0):
        return R.hspice_job(Simulator(command, "", threads, 1), self.deck(label, directives), label)


class Statuses(RunnerBase):
    def test_statuses(self):
        jobs = [self.job("ok", ["warn 2"], threads=4),
                self.job("marker", ["fail"]),
                self.job("exit1", ["exit 1"]),
                self.job("nolis", ["exit 0 no-lis"]),
                self.job("noconcl", ["no-concluded"]),
                self.job("missing", [], command="'/nonexistent dir/hspice_xyz' -x")]
        res = R.JobRunner(3, output_events=False).run_all(jobs)
        st = {j.label: r for j, r in zip(jobs, res)}
        self.assertEqual(st["ok"].status, "ok")
        self.assertEqual((st["ok"].returncode, st["ok"].n_errors, st["ok"].n_warnings), (0, 0, 2))
        self.assertEqual(st["marker"].status, "failed")
        self.assertIn("**error**", st["marker"].first_error)
        self.assertEqual(st["marker"].returncode, 0)
        self.assertEqual(st["exit1"].status, "failed")
        self.assertEqual(st["exit1"].first_error, "exit code 1")
        self.assertEqual(st["nolis"].status, "failed")
        self.assertIn("no listing", st["nolis"].first_error)
        self.assertEqual(st["noconcl"].status, "failed")
        self.assertIn("job concluded", st["noconcl"].first_error)
        self.assertEqual(st["missing"].status, "not_started")
        self.assertIn("/nonexistent dir/hspice_xyz", st["missing"].first_error)
        self.assertIn("Simulator > command", st["missing"].first_error)
        log = os.path.join(self.d, "output", "ok", "amp.console.log")
        with open(log) as fh:
            text = fh.read()
        self.assertIn("threads 4", text)                       # -mt 4 passed
        self.assertIn("fake_hspice: done", text)

    def test_command_line(self):
        argv = R.hspice_command(Simulator("bsub -q 'long q' hspice", "-hpp -n 1", 8, 1), "amp")
        self.assertEqual(argv, ["bsub", "-q", "long q", "hspice", "-i", "amp.sp", "-o", "amp", "-mt", "8",
                                "-hpp", "-n", "1"])
        with self.assertRaises(ValueError):
            R.hspice_command(Simulator("", "", 0, 1), "amp")
        with self.assertRaises(ValueError):
            R.hspice_command(Simulator("hspice 'unbalanced", "", 0, 1), "amp")

    def test_events_and_generic_jobs(self):
        r = R.JobRunner(2)
        ok = R.Job([sys.executable, "-c", "print('hello')"], self.d, "gen-ok")
        bad = R.Job([sys.executable, "-c", "import sys; sys.exit(3)"], self.d, "gen-bad")
        seen = []
        res = r.run_all([ok, bad], seen.append)
        self.assertEqual([x.status for x in res], ["ok", "failed"])
        self.assertEqual(res[1].first_error, "exit code 3")
        kinds = [(e.job_id, e.kind) for e in seen]
        for j in (ok, bad):
            mine = [k for i, k in kinds if i == j.id]
            self.assertEqual(mine[0], "queued")
            self.assertEqual(mine[-1], "finished")
            self.assertIn("started", mine)
        self.assertTrue(any(e.kind == "output" and e.text == "hello" for e in seen))
        nodir = R.Job([sys.executable, "-c", "pass"], os.path.join(self.d, "no such dir"), "nodir")
        res = r.run_all([nodir])
        self.assertEqual(res[0].status, "not_started")
        self.assertIn("does not exist", res[0].first_error)


class CancelAndParallel(RunnerBase):
    def test_cancel_running_kills_tree(self):
        j = self.job("long", ["spawn-child", "sleep 30"])
        r = R.JobRunner(1, term_timeout=2.0)
        r.submit(j)
        pidfile = os.path.join(self.d, "output", "long", "amp.child.pid")
        t0 = time.time()
        while not os.path.exists(pidfile) and time.time() - t0 < 10:
            time.sleep(0.05)
        time.sleep(0.2)
        with open(pidfile) as fh:
            child = int(fh.read())
        self.assertTrue(alive(child))
        t1 = time.time()
        self.assertTrue(r.cancel(j.id))
        self.assertTrue(r.wait(j.id, 10))
        self.assertLess(time.time() - t1, 8)
        self.assertEqual(r.result(j.id).status, "cancelled")
        t0 = time.time()
        while alive(child) and time.time() - t0 < 5:
            time.sleep(0.05)
        try:
            with open("/proc/%d/stat" % child) as fh:
                state = fh.read()
        except OSError as e:
            state = repr(e)
        self.assertFalse(alive(child), "child of the cancelled job survived: " + state)
        self.assertFalse(r.busy())

    def test_stop_all_kills_a_group_that_ignores_sigterm(self):
        """stop_all (close of the setup window): SIGTERM, a bounded wait of term_timeout, then SIGKILL, all before
        it returns, so nothing is left to a background thread that dies with the program."""
        trace = os.path.join(self.d, "trace.txt")
        old = os.environ.get("FAKE_HSPICE_TRACE")
        os.environ["FAKE_HSPICE_TRACE"] = trace
        try:
            j = self.job("stubborn", ["ignore-term", "sleep 30"])
            r = R.JobRunner(1, term_timeout=0.5)
            r.submit(j)
            t0 = time.monotonic()
            while not os.path.exists(trace) and time.monotonic() - t0 < 10:
                time.sleep(0.05)
        finally:
            if old is None:
                del os.environ["FAKE_HSPICE_TRACE"]
            else:
                os.environ["FAKE_HSPICE_TRACE"] = old
        time.sleep(0.5)                                             # the stub has set SIG_IGN by now
        with open(trace) as fh:
            pid = int(fh.read().split()[1])
        self.assertTrue(alive(pid))
        polls = []
        t1 = time.monotonic()
        killed = r.stop_all(poll=lambda: polls.append(1))
        dt = time.monotonic() - t1
        self.assertEqual(killed, 1)                                 # it outlived SIGTERM and the grace time
        self.assertFalse(alive(pid), "the stub that ignores SIGTERM survived stop_all")
        self.assertGreaterEqual(dt, 0.45)
        self.assertLess(dt, 3.0)
        self.assertTrue(polls)                                      # the GUI is kept painted while waiting
        self.assertFalse(r.busy())
        self.assertEqual(r.result(j.id).status, "cancelled")
        self.assertEqual(R.stop_runners([None, R.JobRunner(1)]), 0)  # nothing to stop: returns at once

    def test_cancel_queued_and_all(self):
        r = R.JobRunner(1, term_timeout=1.0)
        a = self.job("a", ["sleep 20"])
        b = self.job("b", ["sleep 20"])
        r.submit(a)
        r.submit(b)
        time.sleep(0.3)
        self.assertTrue(r.cancel(b.id))
        self.assertEqual(r.result(b.id).status, "cancelled")
        self.assertIn("before start", r.result(b.id).first_error)
        r.cancel_all()
        self.assertTrue(r.wait(a.id, 10))
        self.assertEqual(r.result(a.id).status, "cancelled")
        self.assertFalse(r.cancel(12345678))

    def test_parallel_limit(self):
        trace = os.path.join(self.d, "trace.txt")
        env = dict(os.environ, FAKE_HSPICE_TRACE=trace)
        jobs = []
        for i in range(5):
            j = self.job("p%d" % i, ["sleep 0.6"])
            j.env = env
            jobs.append(j)
        r = R.JobRunner(2, output_events=False)
        peak = [0]

        def watch(ev):
            peak[0] = max(peak[0], r.running_count())
        res = r.run_all(jobs, watch)
        self.assertEqual([x.status for x in res], ["ok"] * 5)
        events = []
        with open(trace) as fh:
            for line in fh:
                kind, pid, t = line.split()
                events.append((float(t), 0 if kind == "end" else 1))
        self.assertEqual(len(events), 10)
        cur = top = 0
        for t, k in sorted(events):
            cur += 1 if k else -1
            top = max(top, cur)
        self.assertEqual(top, 2)                    # limit reached and never exceeded
        self.assertLessEqual(peak[0], 2)


class FakeStubDoc(unittest.TestCase):
    def test_every_directive_documented(self):
        """The docstring of fake_hspice.py lists every directive main() handles, demo with its files."""
        import re
        with open(FAKE, encoding="utf-8") as fh:
            src = fh.read()
        doc = src.split('"""')[1]
        handled = set(re.findall(r'k == "([a-z-]+)"', src))
        self.assertIn("demo", handled)
        documented = set(re.findall(r"\* FAKE: ([a-z-]+)", doc))
        self.assertEqual(handled - documented, set())
        self.assertNotIn("Writes no waveform files", doc)
        for ext in (".tr0", ".tr1", ".ac0", ".sw0", ".hb0", ".pn0", ".mt0", ".ma0", ".ms0"):
            self.assertIn(ext, doc)

    def test_demo_directive_writes_waveforms(self):
        import subprocess
        with tempfile.TemporaryDirectory(prefix="hsp fake ") as d:
            deck = os.path.join(d, "amp.sp")
            with open(deck, "w") as fh:
                fh.write("* t\n* FAKE: demo 3\n.end\n")
            p = subprocess.run([sys.executable, FAKE, "-i", deck, "-o", os.path.join(d, "amp")],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            for ext in ("tr0", "tr1", "ac0", "sw0", "hb0", "pn0", "mt0", "mt1", "ma0", "ms0", "lis"):
                self.assertTrue(os.path.isfile(os.path.join(d, "amp." + ext)), ext)
            with open(os.path.join(d, "amp.lis")) as fh:
                self.assertIn("fake HSPICE", fh.read())               # the stub's own listing wins
            with open(deck) as fh:
                self.assertEqual(fh.read(), "* t\n* FAKE: demo 3\n.end\n")   # the run's deck is not replaced


class StaleResults(RunnerBase):
    def test_stale_results_removed_before_run(self):
        from hspicetool import deck as D, netlist as N, setup as S
        nl_path = os.path.join(self.d, "amp.sp")
        with open(nl_path, "w") as fh:
            fh.write("amp\nr1 a 0 1k\n.end\n")
        s = S.Setup.new(nl_path)
        s.simulator.command = FAKE_CMD
        s.add_analysis("OP")
        nl = N.scan(nl_path)
        run = D.expand_runs(s)[0]
        rd = D.run_dir(nl_path, run.label)
        os.makedirs(rd)
        with open(os.path.join(rd, "amp.lis"), "w") as fh:
            fh.write("**error** stale listing of an earlier run\n")
        with open(os.path.join(rd, "amp.tr0"), "w") as fh:
            fh.write("stale")
        with open(os.path.join(rd, "notes.txt"), "w") as fh:
            fh.write("keep me")
        path, = D.write_run(s, nl, run)                         # one deck: no repeated analysis type
        self.assertFalse(os.path.exists(os.path.join(rd, "amp.tr0")))
        res = R.JobRunner(1).run_all([R.hspice_job(s.simulator, path, run.label)])
        self.assertEqual(res[0].status, "ok")
        self.assertTrue(os.path.exists(os.path.join(rd, "notes.txt")))


if __name__ == "__main__":
    unittest.main()
