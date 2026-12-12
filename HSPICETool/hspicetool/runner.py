"""
runner.py -- job queue around simulator processes: threads + subprocess.Popen, no Qt.

JobRunner(max_parallel) runs at most max_parallel jobs at a time. Events (JobEvent) go to a
thread-safe queue.Queue (`runner.events`) that the GUI polls; run_all() blocks for the CLI.

A Job is an argument list + working directory. kind='hspice' jobs are judged by the reference
rule (section F): ok only when the return code is 0, the .lis exists, it contains
'job concluded' and no '**error**' line. kind='generic' jobs: ok when the return code is 0.
Each process runs in its own process group so cancel() can stop the whole tree (SIGTERM,
then SIGKILL after `term_timeout` seconds). cancel() returns at once and leaves the SIGKILL to a
background thread; stop_runners() (and JobRunner.stop_all) does the same synchronously, for a program
that exits right after it (the SIGKILL of a background thread would be lost with the program).
"""
import itertools
import os
import queue
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field

__all__ = ["Job", "JobEvent", "JobResult", "JobRunner", "hspice_command", "hspice_job", "scan_lis", "stop_runners"]

_ids = itertools.count(1)


@dataclass
class Job:
    argv: list
    cwd: str
    label: str = ""
    kind: str = "generic"             # 'hspice' | 'generic'
    lis_path: str = ""                # hspice: the listing to judge
    log_path: str = ""                # console output is written here ('' = not saved)
    env: dict = None                  # None = inherit
    setting_hint: str = ""            # which setting to change when the executable is missing
    id: int = field(default_factory=lambda: next(_ids))


@dataclass
class JobResult:
    status: str                       # ok | failed | cancelled | not_started
    returncode: object = None
    elapsed_s: float = 0.0
    n_errors: int = 0
    n_warnings: int = 0
    first_error: str = ""
    lis_path: str = ""


@dataclass
class JobEvent:
    job_id: int
    kind: str                         # queued | started | output | finished
    text: str = ""
    result: object = None
    label: str = ""


# ======================================================================== command
def hspice_command(simulator, stem):
    """Argument list: simulator command + -i <stem>.sp -o <stem> [-mt N] + extra args."""
    try:
        cmd = shlex.split(simulator.command or "")
        extra = shlex.split(simulator.extra_args or "")
    except ValueError as e:
        raise ValueError("simulator command or extra arguments cannot be split (%s): check quotes in "
                         "Simulator > command / extra arguments" % e)
    if not cmd:
        raise ValueError("simulator command is empty: set Simulator > command (e.g. hspice)")
    argv = cmd + ["-i", stem + ".sp", "-o", stem]
    if simulator.threads and int(simulator.threads) > 0:
        argv += ["-mt", str(int(simulator.threads))]
    return argv + extra


def hspice_job(simulator, deck_path, label=""):
    """Job for one deck written by deck.write_run (cwd = the run directory)."""
    deck_path = os.path.abspath(str(deck_path))
    d = os.path.dirname(deck_path)
    stem = os.path.basename(deck_path)[:-3] if deck_path.endswith(".sp") else os.path.basename(deck_path)
    return Job(hspice_command(simulator, stem), d, label or os.path.basename(d), "hspice",
               os.path.join(d, stem + ".lis"), os.path.join(d, stem + ".console.log"),
               setting_hint="Simulator > command (setup key simulator.command)")


# ======================================================================== .lis
def scan_lis(path):
    """(concluded, n_errors, n_warnings, first_error) of a listing, read as a stream."""
    concluded, nerr, nwarn, first = False, 0, 0, ""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            low = line.lower()
            if "**error**" in low:
                nerr += 1
                if not first:
                    first = line.strip()
            elif "**warning**" in low:
                nwarn += 1
            if not concluded and "job concluded" in low:
                concluded = True
    return concluded, nerr, nwarn, first


def _judge(job, rc, elapsed, cancelled):
    if cancelled:
        return JobResult("cancelled", rc, elapsed, first_error="cancelled by the user", lis_path=job.lis_path)
    if job.kind != "hspice":
        if rc == 0:
            return JobResult("ok", rc, elapsed)
        return JobResult("failed", rc, elapsed, first_error="exit code %s" % rc)
    res = JobResult("failed", rc, elapsed, lis_path=job.lis_path)
    if not job.lis_path or not os.path.isfile(job.lis_path):
        res.first_error = "no listing %s (exit code %s)" % (job.lis_path or "(none)", rc)
        return res
    try:
        concluded, nerr, nwarn, first = scan_lis(job.lis_path)
    except OSError as e:
        res.first_error = "cannot read %s: %s" % (job.lis_path, e)
        return res
    res.n_errors, res.n_warnings = nerr, nwarn
    if rc == 0 and concluded and nerr == 0:
        res.status = "ok"
    elif nerr:
        res.first_error = first
    elif rc != 0:
        res.first_error = "exit code %s" % rc
    else:
        res.first_error = "'job concluded' not found in the listing"
    return res


# ======================================================================== runner
class JobRunner(object):
    def __init__(self, max_parallel=1, term_timeout=5.0, output_events=True):
        self.max_parallel = max(1, int(max_parallel))
        self.term_timeout = float(term_timeout)
        self.output_events = output_events
        self.events = queue.Queue()
        self._lock = threading.Lock()
        self._pending = []            # Job
        self._running = {}            # id -> [Job, Popen or None, cancel flag]
        self._results = {}            # id -> JobResult
        self._done = {}               # id -> threading.Event
        self._jobs = {}

    # ---- public
    def submit(self, job):
        with self._lock:
            self._jobs[job.id] = job
            self._done[job.id] = threading.Event()
            self._pending.append(job)
        self.events.put(JobEvent(job.id, "queued", label=job.label))
        self._pump()
        return job.id

    def cancel(self, job_id):
        """Cancel a queued job, or stop a running one (SIGTERM to its group, SIGKILL later)."""
        return self._cancel(job_id, True)

    def _cancel(self, job_id, kill_later):
        with self._lock:
            for j in self._pending:
                if j.id == job_id:
                    self._pending.remove(j)
                    res = JobResult("cancelled", None, 0.0, first_error="cancelled before start",
                                    lis_path=j.lis_path)
                    self._finish(j, res)
                    return True
            slot = self._running.get(job_id)
            if slot is None:
                return False
            slot[2] = True
            proc = slot[1]
        if proc is not None:
            self._terminate(proc, kill_later)
        return True

    def cancel_all(self):
        self._cancel_all(True)

    def _cancel_all(self, kill_later):
        with self._lock:
            ids = [j.id for j in self._pending] + list(self._running)
        for i in ids:
            self._cancel(i, kill_later)

    def stop_all(self, timeout=None, poll=None):
        """Cancel every job and return only when its processes are gone: see stop_runners."""
        return stop_runners([self], timeout, poll)

    def result(self, job_id):
        return self._results.get(job_id)

    def wait(self, job_id, timeout=None):
        ev = self._done.get(job_id)
        return ev.wait(timeout) if ev is not None else True

    def busy(self):
        with self._lock:
            return bool(self._pending or self._running)

    def running_count(self):
        with self._lock:
            return len(self._running)

    def run_all(self, jobs, on_event=None):
        """Submit jobs, block until all finished; returns JobResults in job order.

        Drains self.events (calling on_event(ev) for each); KeyboardInterrupt cancels everything.
        """
        ids = [self.submit(j) for j in jobs]
        try:
            while not all(self._done[i].is_set() for i in ids):
                self._drain(on_event, 0.1)
        except KeyboardInterrupt:
            self.cancel_all()
            for i in ids:
                self._done[i].wait()
        self._drain(on_event, 0)
        return [self._results[i] for i in ids]

    # ---- internals
    def _drain(self, on_event, timeout):
        try:
            ev = self.events.get(timeout=timeout) if timeout else self.events.get_nowait()
        except queue.Empty:
            return
        while True:
            if on_event is not None:
                on_event(ev)
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                return

    def _pump(self):
        start = []
        with self._lock:
            while self._pending and len(self._running) < self.max_parallel:
                j = self._pending.pop(0)
                self._running[j.id] = [j, None, False]
                start.append(j)
        for j in start:
            threading.Thread(target=self._run, args=(j,), name="job-%d" % j.id, daemon=True).start()

    def _procs(self):
        """{job id: Popen} of the running jobs whose process has started."""
        with self._lock:
            return dict((i, slot[1]) for i, slot in self._running.items() if slot[1] is not None)

    def _all_done(self):
        with self._lock:
            ids = list(self._done)
        return all(self._done[i].is_set() for i in ids)

    def _finish(self, job, res):
        self._results[job.id] = res
        self.events.put(JobEvent(job.id, "finished", result=res, label=job.label))
        self._done[job.id].set()

    @staticmethod
    def _kill_group(proc):
        """SIGKILL to the process group of proc (also when the leader has ended: leftover children)."""
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            elif proc.poll() is None:
                proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _terminate(self, proc, kill_later=True):
        """SIGTERM to the group of proc; with kill_later a background thread sends SIGKILL after term_timeout
        (stop_runners sends it itself)."""
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        if not kill_later:
            return

        def kill_later():
            try:
                proc.wait(self.term_timeout)
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)     # leftover children of the group
            except subprocess.TimeoutExpired:
                try:
                    if os.name == "posix":
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            except (ProcessLookupError, PermissionError, OSError):
                pass
        threading.Thread(target=kill_later, daemon=True).start()

    def _run(self, job):
        t0 = time.monotonic()
        log = None
        proc = None
        try:
            if job.log_path:
                log = open(job.log_path, "w", encoding="utf-8", errors="replace")
            kw = {}
            if os.name == "posix":
                kw["start_new_session"] = True
            else:
                kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            try:
                proc = subprocess.Popen(list(job.argv), cwd=job.cwd, env=job.env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        universal_newlines=True, encoding="utf-8", errors="replace",
                                        bufsize=1, **kw)
            except (FileNotFoundError, PermissionError, NotADirectoryError) as e:
                exe = job.argv[0] if job.argv else ""
                if isinstance(e, NotADirectoryError) or (isinstance(e, FileNotFoundError)
                                                         and not os.path.isdir(job.cwd)):
                    msg = "working directory %s does not exist" % job.cwd
                else:
                    msg = "cannot start %r (%s)%s" % (exe, e.strerror or e,
                                                      (": set " + job.setting_hint + " to the full path "
                                                       "or a wrapper command") if job.setting_hint else "")
                if log:
                    log.write(msg + "\n")
                with self._lock:
                    self._running.pop(job.id, None)
                self._finish(job, JobResult("not_started", None, time.monotonic() - t0, first_error=msg,
                                            lis_path=job.lis_path))
                if log:
                    log.close()
                    log = None
                self._pump()
                return
            with self._lock:
                slot = self._running.get(job.id)
                slot[1] = proc
                cancelled_early = slot[2]
            self.events.put(JobEvent(job.id, "started", " ".join(shlex.quote(a) for a in job.argv),
                                     label=job.label))
            if cancelled_early:
                self._terminate(proc)
            for line in proc.stdout:
                if log:
                    log.write(line)
                if self.output_events:
                    self.events.put(JobEvent(job.id, "output", line.rstrip("\n"), label=job.label))
            rc = proc.wait()
            with self._lock:
                cancelled = self._running[job.id][2]
            res = _judge(job, rc, time.monotonic() - t0, cancelled)
        except Exception as e:                       # never leave a job without a result
            if proc is not None and proc.poll() is None:
                self._terminate(proc)
            res = JobResult("failed", None, time.monotonic() - t0, first_error="runner error: %s" % e,
                            lis_path=job.lis_path)
        finally:
            if log:
                log.close()
            if proc is not None and proc.stdout is not None:
                proc.stdout.close()
        with self._lock:
            self._running.pop(job.id, None)
        self._finish(job, res)
        self._pump()


def stop_runners(runners, timeout=None, poll=None):
    """Stop every job of `runners` before returning (for closing the program while simulations run).

    1. cancel every job as cancel_all() does (queued jobs are dropped, every running process group gets SIGTERM)
       but without its background SIGKILL thread;
    2. wait until every job has finished, at most `timeout` seconds (default: the largest term_timeout of the
       runners, 5 s unless set), calling poll() about every 50 ms (the GUI keeps its window painted);
    3. SIGKILL to the process group of every job that was running (the ones that ignored SIGTERM, and children
       left behind by a leader that ended), then wait up to 2 s more for the jobs to report their end.
    Returns the number of processes that were still alive at step 3. Cost: one poll per job every 50 ms."""
    runners = [r for r in runners if r is not None]
    if not runners:
        return 0
    grace = max(r.term_timeout for r in runners) if timeout is None else float(timeout)
    procs = {}

    def collect():
        for k, r in enumerate(runners):
            for i, p in r._procs().items():
                procs[(k, i)] = p

    def wait(seconds):
        t_end = time.monotonic() + max(0.0, seconds)
        while True:
            collect()
            if all(r._all_done() for r in runners) or time.monotonic() >= t_end:
                return
            if poll is not None:
                poll()
            time.sleep(0.05)

    collect()
    for r in runners:
        r._cancel_all(False)                    # SIGTERM now; the SIGKILL below, not in a background thread
    wait(grace)
    killed = 0
    for key in sorted(procs):
        p = procs[key]
        killed += p.poll() is None
        JobRunner._kill_group(p)
    wait(2.0)
    return killed
