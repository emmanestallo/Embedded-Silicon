"""Judge, chain, run record and process handling, with tests/fake_xcalibre.py as the wrapper."""
import hashlib
import json
import os
import signal
import sys
import threading
import time
import unittest

from common import CFG, WorkDir, alive, wait_for

from emirtool import __version__
from emirtool import extract as E
from emirtool import prep as P
from emirtool import runner as R
from emirtool.setup import Setup


def _result(verdict):
    """JobResult of what a judge returns."""
    return R.JobResult(verdict[0], first_error=verdict[1], checks=verdict[2])


class RunBase(WorkDir):
    def scenario(self, text, lpe_out=None):
        os.environ["FAKE_XCALIBRE"] = text
        if lpe_out is not None:
            os.environ["FAKE_XCALIBRE_LPE_OUT"] = lpe_out

    def run_steps(self, steps=None, on_event=None):
        """{step: JobResult} of a run as the CLI does it."""
        s = Setup(self.ex)
        jobs = P.build_run(s, steps, self.path("emirtool.json"), overwrite=P.targets(s, steps))
        return dict(zip([j.label for j in jobs], R.JobRunner().run_all(jobs, on_event, chain=True)))

    def states(self, result):
        return dict((c.name.split(".")[1], c.state) for c in result.checks)

    def record(self):
        return json.loads(self.read("emirtool_runs/prep/mycell/run.json"))


class Judge(RunBase):
    def test_all_ok(self):
        seen = []
        res = self.run_steps(on_event=seen.append)
        self.assertEqual([res[s].status for s in ("cdl", "gds", "lpe")], ["ok"] * 3)
        self.assertEqual([c.name for s in ("cdl", "gds", "lpe") for c in res[s].checks],
                         ["cdl.exit", "cdl.file", "cdl.fresh", "cdl.subckt", "gds.exit", "gds.file", "gds.fresh",
                          "gds.header", "lpe.exit", "lpe.cfg", "lpe.output", "lpe.fresh"])
        self.assertTrue(all(c.state == "PASS" for r in res.values() for c in r.checks))
        self.assertEqual(res["cdl"].checks[0].line(), "PASS cdl.exit got 0 expected 0")
        self.assertEqual((res["cdl"].first_error, res["cdl"].returncode), ("", 0))
        calls = self.trace()
        self.assertEqual([c["step"] for c in calls], ["cdl", "gds", "lpe"])
        self.assertEqual([c["cwd"] for c in calls], [self.d] * 3)
        self.assertEqual(calls[2]["cfg"].encode(), CFG)
        self.assertEqual(calls[2]["argv"], E.step_command(self.ex, "lpe")[2:])
        self.assertTrue(all(ev.label in res for ev in seen))
        self.assertTrue(any(ev.kind == "output" and "stderr" in ev.text for ev in seen))
        self.assertIn(b"fake_xcalibre: step cdl", self.read("emirtool_runs/prep/mycell/cdl.console.log"))

    def test_run_record(self):
        self.run_steps()
        d = self.record()
        self.assertEqual((d["version"], d["state"], d["result"], d["setup"]),
                         (__version__, "finished", "ok", self.path("emirtool.json")))
        self.assertEqual(d["cfg"]["path"], self.path("emir.cfg"))
        self.assertEqual(d["cfg"]["sha256"], hashlib.sha256(CFG).hexdigest())
        self.assertEqual([s["step"] for s in d["steps"]], ["cdl", "gds", "lpe"])
        s = d["steps"][0]
        self.assertEqual((s["argv"], s["cwd"], s["returncode"], s["status"], len(s["checks"])),
                         (E.step_command(self.ex, "cdl"), self.d, 0, "ok", 4))
        self.assertTrue(os.path.isfile(s["console_log"]))
        self.assertNotIn("FAKE_XCALIBRE_TRACE", json.dumps(d))                      # no environment dump
        # a second run that breaks early: no log of the first run is left to be mistaken for one of this run
        self.scenario("exit-cdl=3")
        self.run_steps()
        d = self.record()
        self.assertEqual(d["result"], "failed")
        self.assertEqual([s["status"] for s in d["steps"]], ["failed", "skipped", "skipped"])
        self.assertEqual(d["steps"][1]["console_log"], "")
        self.assertEqual(sorted(os.listdir(self.path("emirtool_runs/prep/mycell"))),
                         ["cdl.console.log", "run.json"])

    def test_record_while_running(self):
        self.scenario("sleep=0.5")
        jobs = P.build_run(Setup(self.ex), ["cdl"])
        self.assertFalse(os.path.exists(self.path("emirtool_runs")))               # building writes nothing
        r = R.JobRunner()
        r.submit_chain(jobs)
        wait_for(self.trace)
        self.assertEqual((self.record()["state"], self.record()["steps"][0]["status"]), ("running", "running"))
        self.assertTrue(r.busy())
        self.assertTrue(r.wait(jobs[0].id, 20))
        self.assertEqual(self.record()["state"], "finished")
        self.assertFalse(r.busy())

    def test_failing_scenarios(self):
        for scenario, step, check in (
                ("exit-cdl=3", "cdl", "exit"), ("no-output-cdl", "cdl", "file"), ("empty-cdl", "cdl", "file"),
                ("wrong-subckt", "cdl", "subckt"),
                ("exit-gds=1", "gds", "exit"), ("no-output-gds", "gds", "file"), ("bad-header", "gds", "header"),
                ("empty-gds", "gds", "file"),
                ("exit-lpe=2", "lpe", "exit"), ("no-output-lpe", "lpe", "output"), ("empty-lpe", "lpe", "output")):
            with self.subTest(scenario):
                for name in ("CDLOUT/mycell.cdl", "STREAMOUT/mycell.gds", "mycell.spf"):
                    if os.path.exists(self.path(name)):
                        os.unlink(self.path(name))
                self.scenario(scenario)
                res = self.run_steps()
                self.assertEqual(res[step].status, "failed")
                fails = [c.name for c in res[step].checks if c.state == "FAIL"]
                self.assertEqual(fails[0], "%s.%s" % (step, check))
                if not scenario.startswith("empty"):
                    self.assertEqual(len(fails), 1, fails)
                self.assertTrue(res[step].first_error.startswith("%s.%s got " % (step, check)), res[step].first_error)

    def test_config_changed_during_the_step(self):
        """The bytes of the config file at the start and at the end of the LPE step decide."""
        self.scenario("edit-cfg")
        res = self.run_steps()
        self.assertEqual([res[s].status for s in ("cdl", "gds", "lpe")], ["ok", "ok", "failed"])
        old, new = (hashlib.sha256(x).hexdigest() for x in (CFG, self.read("emir.cfg")))
        self.assertEqual(res["lpe"].first_error, "lpe.cfg got %s expected %s, the SHA-256 at the start of the step" % (
            new[:12], old[:12]))
        self.assertEqual(self.record()["cfg"], {"path": self.path("emir.cfg"), "sha256": old})

    def test_config_gone_during_the_step(self):
        self.scenario("remove-cfg")
        res = self.run_steps()
        self.assertEqual(res["lpe"].status, "failed")
        self.assertRegex(res["lpe"].first_error, r"^lpe\.cfg got unreadable \(No such file.*\) expected [0-9a-f]{12}, ")

    def test_config_before_the_step(self):
        """An edit while the CDL step runs is no fault: the file of the LPE step is recorded. Without the file the step
        is not started."""
        self.scenario("edit-cfg=cdl")
        self.assertEqual(self.run_steps()["lpe"].status, "ok")
        self.assertEqual(self.record()["cfg"]["sha256"], hashlib.sha256(CFG + b"EDITED: YES\n").hexdigest())
        self.scenario("remove-cfg=gds")
        res = self.run_steps()
        self.assertEqual([res[s].status for s in ("cdl", "gds", "lpe")], ["ok", "ok", "not_started"])
        self.assertIn("the config file %s cannot be read (No such file" % self.path("emir.cfg"), res["lpe"].first_error)
        self.assertEqual([c["step"] for c in self.trace()], ["cdl", "gds", "lpe", "cdl", "gds"])
        self.assertIsNone(self.record()["cfg"]["sha256"])
        self.assertTrue(os.path.exists(self.path("mycell.spf")))          # not deleted for a step that does not start

    def test_signature_sees_a_copy_with_the_old_time(self):
        path = self.write("mycell.spf", b"old")
        os.utime(path, ns=(10 ** 18, 10 ** 18))
        self.ex.spf_file = "{cell}*.spf"                      # with a wildcard: no question, nothing is deleted
        judge = E.Judge(self.ex, "lpe")
        judge.before()
        self.assertEqual(self.states(_result(judge.judge(0)))["fresh"], "FAIL")
        new = self.write("copy", b"new")
        os.utime(new, ns=(10 ** 18, 10 ** 18))
        os.replace(new, path)
        self.assertEqual((os.stat(path).st_mtime_ns, os.stat(path).st_size), (10 ** 18, 3))
        status, _, checks = judge.judge(0)
        self.assertEqual((status, checks[-1].name, checks[-1].state), ("ok", "lpe.fresh", "PASS"))

    def test_summary(self):
        jobs = [R.Job([], self.d, s, self.path(s + ".console.log")) for s in ("cdl", "gds")]
        ok = R.JobResult("ok")
        self.assertEqual(P.summary(jobs, [ok, ok]), ("PASS", "PREP PASS: 2 of 2 steps ok"))
        self.assertEqual(P.summary(jobs, [ok, R.JobResult("failed", first_error="why")]),
                         ("FAIL", "PREP FAIL: gds failed: why"))
        log = self.write("gds.console.log", b"")
        self.assertEqual(P.summary(jobs, [ok, R.JobResult("unverified", first_error="why", log_path=log)]),
                         ("UNVERIFIED", "PREP UNVERIFIED: gds unverified: why -- look at: " + log))
        self.write("run.json", b"{}")
        self.assertEqual(P.summary(jobs, [R.JobResult("cancelled", first_error="why"), ok])[1],
                         "PREP FAIL: cdl cancelled: why -- look at: " + self.path("run.json"))

    def test_compressed_gds(self):
        self.scenario("compressed-gds")
        res = self.run_steps(["cdl", "gds"])
        self.assertEqual(res["gds"].status, "ok")
        self.assertEqual(self.states(res["gds"])["header"], "SKIP")
        self.assertIn("compressed, header not checked", res["gds"].checks[-1].line())

    def test_unverified(self):
        self.ex.spf_file = ""
        res = self.run_steps()
        self.assertEqual(res["lpe"].status, "unverified")
        self.assertIn("Power SPF file (spf_file, --spf PATTERN) is not set", res["lpe"].first_error)
        self.assertEqual(self.states(res["lpe"]), {"exit": "PASS", "cfg": "PASS", "output": "SKIP", "fresh": "SKIP"})
        self.scenario("exit-lpe=1")
        self.assertEqual(self.run_steps()["lpe"].status, "failed")

    def test_lpe_glob(self):
        """Matches of earlier runs are counted; glob characters of the cell name are not wildcards."""
        self.ex.cell = "my[c]ell"
        self.ex.spf_file = "out/{cell}*.spf*"
        self.write("out/my[c]ell.old.spf", b"old")
        self.write("out/mycell.spf", b"another cell")
        self.scenario("", "out/my[c]ell.spf")
        res = self.run_steps()
        self.assertEqual(res["lpe"].status, "ok")
        self.assertRegex(res["lpe"].checks[2].got, r"^out/my\[c\]ell\.spf, 60 bytes, modified \S+ \S+$")
        self.assertEqual(res["lpe"].checks[3].got, "1 new or rewritten, 1 unchanged of earlier runs")

    def test_subckt_scan(self):
        cases = ((b"* .SUBCKT mycell\n.subcktx mycell\n", (0, "", False)),
                 (b"  .subckt MyCell a\r\n.SUBCKT b\n", (2, "MyCell", True)),
                 (b".SUBCKT", (1, "", False)), (b"", (0, "", False)),
                 (b"x" * 70000 + b".SUBCKT mycell\n.SUBCKT\tmycell", (1, "mycell", True)),
                 # `.SUBCKT` at the start of the second 64 KiB block of one long line is not a line start
                 (b"*" * 65536 + b".SUBCKT mycell\n", (0, "", False)))
        for data, expected in cases:
            self.assertEqual(E._scan_subckt(self.write("x.cdl", data), "mycell"), expected, data[-40:])


class Chain(RunBase):
    def test_failure_stops_the_chain(self):
        self.scenario("exit-cdl=3")
        res = self.run_steps()
        self.assertEqual([res[s].status for s in ("cdl", "gds", "lpe")], ["failed", "skipped", "skipped"])
        for s in ("gds", "lpe"):
            self.assertIn("step cdl ended failed", res[s].first_error)
        self.assertEqual([c["step"] for c in self.trace()], ["cdl"])
        self.assertFalse(os.path.exists(self.path("STREAMOUT", "mycell.gds")))

    def test_deselected_steps(self):
        self.run_steps(["cdl"])
        self.ex.steps["cdl"] = False
        res = self.run_steps()
        self.assertEqual([res[s].status for s in ("gds", "lpe")], ["ok", "ok"])
        self.assertEqual([c["step"] for c in self.trace()], ["cdl", "gds", "lpe"])

    def test_build_run_refusals(self):
        os.unlink(self.path("emir.cfg"))
        with self.assertRaisesRegex(E.ExtractError, "emir.cfg does not exist. EMIRTool does not write this file"):
            P.build_run(Setup(self.ex))
        self.ex.cell = ""
        with self.assertRaisesRegex(E.ExtractError, "cell is empty"):
            P.build_run(Setup(self.ex), ["cdl"])

    def test_run_uses_a_copy_of_the_setup(self):
        jobs = P.build_run(Setup(self.ex))
        self.ex.cell = self.ex.cfg_file = "changed"
        res = R.JobRunner().run_all(jobs, chain=True)
        self.assertEqual([r.status for r in res], ["ok"] * 3)

    def test_unrelated_jobs_are_not_chained(self):
        py = [sys.executable, "-c"]
        jobs = [R.Job(py + ["raise SystemExit(4)"], self.d, "a"), R.Job(py + ["pass"], self.d, "b")]
        res = R.JobRunner(2).run_all(jobs)
        self.assertEqual([(r.status, r.returncode) for r in res], [("failed", 4), ("ok", 0)])
        self.assertEqual(R.JobRunner().run_all([]), [])


class Processes(RunBase):
    def test_executable_gone_after_the_validation(self):
        os.chmod(self.write("my xcalibre", b"#!/bin/sh\n"), 0o755)
        self.ex.xcalibre = "'./my xcalibre'"
        jobs = P.build_run(Setup(self.ex))
        os.unlink(self.path("my xcalibre"))
        res = dict(zip(("cdl", "gds", "lpe"), R.JobRunner().run_all(jobs, chain=True)))
        self.assertEqual([res[s].status for s in ("cdl", "gds", "lpe")], ["not_started", "skipped", "skipped"])
        self.assertIn("./my xcalibre", res["cdl"].first_error)
        self.assertIn(b"./my xcalibre", self.read("emirtool_runs/prep/mycell/cdl.console.log"))
        self.assertIn("setup field xcalibre", res["cdl"].first_error)
        self.assertEqual(self.record()["result"], "not_started")

    def test_script_without_interpreter_line(self):
        os.chmod(self.write("noshebang", b"exit 0\n"), 0o755)
        self.ex.xcalibre = "./noshebang"
        self.assertEqual(self.run_steps(["cdl"])["cdl"].status, "not_started")

    def test_work_directory_gone(self):
        self.ex.workdir = self.path("wd")
        os.mkdir(self.ex.workdir)
        jobs = P.build_run(Setup(self.ex), ["cdl"])
        os.rmdir(self.ex.workdir)
        res, = R.JobRunner().run_all(jobs, chain=True)
        self.assertEqual(res.status, "not_started")
        self.assertIn("wd does not exist", res.first_error)
        self.assertFalse(os.path.exists(self.ex.workdir))

    def test_helper_that_outlives_the_wrapper(self):
        """The step ends with the wrapper, not with the last process that holds its output; the helper lives on."""
        self.scenario("linger")
        t0 = time.monotonic()
        res = self.run_steps(["cdl"])
        self.assertLess(time.monotonic() - t0, 3.0)
        child = self.trace()[0]["child"]
        self.assertTrue(alive(child))
        os.kill(child, signal.SIGKILL)
        self.assertEqual(res["cdl"].status, "ok")

    def test_console_lines(self):
        """Characters and lines cut by a flush arrive whole; CR counts as a line break; bad bytes are replaced; the
        last line needs no line break. The file holds the bytes as written."""
        code = ("import sys, time\n"
                "w = sys.stdout.buffer\n"
                "for b in (b'one\\ntw', b'o \\xc2', b'\\xb5\\r', b'\\n50%\\r100%\\n\\n', b'\\xff end'):\n"
                "    w.write(b); w.flush(); time.sleep(0.25)\n")
        log, seen = self.path("x.log"), []
        r = R.JobRunner()
        res, = r.run_all([R.Job([sys.executable, "-c", code], self.d, "x", log)], seen.append)
        self.assertEqual([e.text for e in seen if e.kind == "output"],
                         ["one", "two \u00b5", "50%", "100%", "", "\ufffd end"])
        self.assertEqual((res.status, res.log_path), ("ok", log))
        self.assertEqual(self.read("x.log"), b"one\ntwo \xc2\xb5\r\n50%\r100%\n\n\xff end")
        seen = []
        res, = r.run_all([R.Job([sys.executable, "-c", "print(1)"], self.d, "y")], seen.append)
        self.assertEqual((res.status, res.log_path, [e.kind for e in seen]),
                         ("ok", "", ["queued", "started", "finished"]))

    def test_hooks_that_raise(self):
        def boom(*args):
            raise RuntimeError("boom")
        argv = [sys.executable, "-c", "pass"]
        seen = []
        res = R.JobRunner(3).run_all([R.Job(argv, self.d, "b", before=boom), R.Job(argv, self.d, "j", judge=boom),
                                      R.Job(argv, self.d, "a", after=boom)], seen.append)
        self.assertEqual([r.status for r in res], ["not_started", "failed", "ok"])
        self.assertEqual((res[0].first_error, res[1].first_error), ("boom", "runner error: boom"))
        self.assertTrue(any(e.label == "a" and e.kind == "output" and "boom" in e.text for e in seen))

    def start(self, scenario, term_timeout):
        self.scenario(scenario)
        jobs = P.build_run(Setup(self.ex))
        r = R.JobRunner(term_timeout=term_timeout)
        r.submit_chain(jobs)
        call, = wait_for(self.trace)
        self.assertTrue(alive(call["pid"]))
        return r, jobs, call

    def test_cancel_ends_the_group(self):
        r, jobs, call = self.start("spawn-child,sleep=30", 5.0)
        self.assertTrue(alive(call["child"]))
        self.assertTrue(r.cancel(jobs[0].id))
        for j in jobs:
            self.assertTrue(r.wait(j.id, 20))
        self.assertEqual([r.result(j.id).status for j in jobs], ["cancelled", "skipped", "skipped"])
        wait_for(lambda: not alive(call["child"]) and not alive(call["pid"]))
        self.assertEqual(len(self.trace()), 1)
        self.assertFalse(r.cancel(jobs[0].id))

    def test_cancel_a_stub_that_ignores_sigterm(self):
        r, jobs, call = self.start("ignore-term,spawn-child,sleep=30", 0.3)
        r.cancel_all()
        self.assertTrue(r.wait(jobs[0].id, 20))
        self.assertEqual([r.result(j.id).status for j in jobs], ["cancelled"] * 3)
        self.assertEqual(r.result(jobs[0].id).returncode, -9)
        wait_for(lambda: not alive(call["child"]) and not alive(call["pid"]))
        self.assertEqual(self.record()["result"], "cancelled")

    def test_stop_runners(self):
        r, jobs, call = self.start("ignore-term,sleep=30", 0.3)
        polls = []
        self.assertEqual(R.stop_runners([None, r], poll=lambda: polls.append(1)), 1)
        self.assertFalse(alive(call["pid"]))
        self.assertTrue(polls)
        self.assertFalse(r.busy())
        self.assertEqual(R.stop_runners([None]), 0)

    def test_cancel_a_queued_step(self):
        r, jobs, _ = self.start("sleep=1", 5.0)
        self.assertTrue(r.cancel(jobs[1].id))
        for j in jobs:
            self.assertTrue(r.wait(j.id, 20))
        self.assertEqual([r.result(j.id).status for j in jobs], ["ok", "cancelled", "skipped"])
        self.assertIn("step gds ended cancelled", r.result(jobs[2].id).first_error)

    def test_cancel_during_the_hooks(self):
        """A cancel before the process exists starts nothing; one while the files are judged still counts."""
        for where in ("before", "judge"):
            entered, go = threading.Event(), threading.Event()

            def hold(*args):
                entered.set()
                go.wait(20)
                return "ok", "", []
            marker = self.path("ran-" + where)
            job = R.Job([sys.executable, "-c", "import sys; open(sys.argv[1], 'w')", marker], self.d, "x",
                        **{where: hold})
            r = R.JobRunner()
            r.submit(job)
            self.assertTrue(entered.wait(20))
            r.cancel(job.id)
            go.set()
            self.assertTrue(r.wait(job.id, 20))
            self.assertEqual(r.result(job.id).status, "cancelled")
            self.assertEqual(os.path.exists(marker), where == "judge")

    def test_many_short_chains(self):
        """No lost or doubled job under concurrent chains."""
        r = R.JobRunner(4)
        order, chains = [], []
        for c in range(5):
            jobs = [R.Job([sys.executable, "-c", "pass"], self.d, "%d.%d" % (c, k),
                          before=lambda c=c, k=k: order.append((c, k))) for k in range(3)]
            r.submit_chain(jobs)
            chains += jobs
        for j in chains:
            self.assertTrue(r.wait(j.id, 60))
        self.assertEqual(sorted(order), [(c, k) for c in range(5) for k in range(3)])
        for c in range(5):
            self.assertEqual([k for cc, k in order if cc == c], [0, 1, 2])


if __name__ == "__main__":
    unittest.main()
