"""
runner.py -- job queue around external commands: threads + subprocess.Popen, no Qt.

JobRunner(max_parallel) runs at most max_parallel jobs at a time. Events (JobEvent) go to a thread-safe
queue.Queue (`runner.events`) that the GUI polls; run_all() blocks for the CLI. Adapted from HSPICETool.

A Job is an argument list + working directory, started without a shell, stdin closed, with the environment of
qtenv.tool_env (that of the shell EMIRTool was started from). Hooks, all called without a lock held:
  before()            in the job's thread, right before the process starts; an exception gives 'not_started'
  judge(returncode)   after the process ended: (status, first_error, checks); without it: 'ok' for exit code 0
  after(result)       once for every job, also a skipped or cancelled one, before its 'finished' event
Chain mode (submit_chain, run_all(chain=True)): a job starts only when the one before it ended 'ok'; otherwise it
gets the status 'skipped' with a message naming the job that broke the chain.

Console output (stdout and stderr) goes from the process straight into the log file; the job's thread reads what was
appended about every 0.1 s and emits it line by line. The end of a job is the end of the process it started, never
an end-of-file: a helper process that inherits the output and outlives its parent does not hold the job. Such a
helper is not signalled after a normal end; only cancel and stop signal the group.

Each process runs in its own process group so cancel() can stop the whole tree (SIGTERM, then SIGKILL after
`term_timeout` seconds). cancel() returns at once and leaves the SIGKILL to a background thread; stop_runners() (and
JobRunner.stop_all) does the same synchronously, for a program that exits right after it (the SIGKILL of a
background thread would be lost with the program).
"""
import codecs
import io
import itertools
import os
import queue
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field

from .gui.qtenv import tool_env

__all__ = ["Job", "JobEvent", "JobResult", "JobRunner", "start_detached", "stop_runners"]

_ids = itertools.count(1)
POLL_S = 0.1                          # how often a running job looks at its process and its console log
_READ = 1 << 20


@dataclass
class Job:
    argv: list
    cwd: str
    label: str = ""                   # the step name; repeated in every event
    log_path: str = ""                # console output is written here ('' = discarded, no output events)
    env: dict = None                  # None = that of this process; tool_env() is applied to both
    setting_hint: str = ""            # which setting to change when the executable is missing
    preface: list = field(default_factory=list)     # lines at the top of the console log; before() may set them
    before: object = None             # see the module text
    judge: object = None
    after: object = None
    id: int = field(default_factory=lambda: next(_ids))


@dataclass
class JobResult:
    status: str                       # ok | failed | unverified | cancelled | not_started | skipped
    returncode: object = None
    elapsed_s: float = 0.0
    first_error: str = ""             # why the status is not ok
    checks: list = field(default_factory=list)      # objects with name, state, got, expected, line()
    log_path: str = ""                # the console log, '' when none was written by this job


@dataclass
class JobEvent:
    job_id: int
    kind: str                         # queued | started | output | finished
    text: str = ""
    result: object = None
    label: str = ""


class _LogTail(object):
    """Complete lines appended to a file that a process is writing. UTF-8 with undecodable bytes replaced; a
    character or a line cut by a read is kept for the next one; CR and CR LF count as line breaks."""

    def __init__(self, path):
        self._fh = open(path, "rb")
        self._decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf-8")("replace"), True)
        self._rest = ""

    def lines(self, last=False):
        """The lines up to the size the file has now (a process that keeps writing cannot hold the caller);
        last=True adds a final line without line break."""
        out = []
        left = os.fstat(self._fh.fileno()).st_size - self._fh.tell()
        while left > 0:
            data = self._fh.read(min(left, _READ))
            if not data:
                break
            left -= len(data)
            out += self._split(self._decoder.decode(data))
        if last:
            out += self._split(self._decoder.decode(b"", final=True))
            if self._rest:
                out.append(self._rest)
                self._rest = ""
        return out

    def _split(self, text):
        parts = (self._rest + text).split("\n")
        self._rest = parts.pop()
        return parts

    def close(self):
        self._fh.close()


def start_detached(argv):
    """Start a program that is not waited for and may outlive this one, for example a file manager; OSError when it
    cannot be started."""
    proc = subprocess.Popen(list(argv), env=tool_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    threading.Thread(target=proc.wait, daemon=True).start()       # takes its exit code, so that no zombie stays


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
        self._previous = {}           # id -> Job before it in its chain
        self._breaker = {}            # id of a skipped job -> Job that broke the chain

    # ---- public
    def submit(self, job):
        return self._submit([job], False)[0]

    def submit_chain(self, jobs):
        """Queue jobs that run one after another, each only when the one before it ended 'ok'; returns the ids."""
        return self._submit(jobs, True)

    def _submit(self, jobs, chain):
        jobs = list(jobs)
        with self._lock:
            for k, job in enumerate(jobs):
                self._done[job.id] = threading.Event()
                if chain and k:
                    self._previous[job.id] = jobs[k - 1]
                self._pending.append(job)
                self.events.put(JobEvent(job.id, "queued", label=job.label))
        self._pump()
        return [job.id for job in jobs]

    def cancel(self, job_id):
        """Cancel a queued job, or stop a running one (SIGTERM to its group, SIGKILL later)."""
        with self._lock:
            waiting = [j for j in self._pending if j.id == job_id]
            for j in waiting:
                self._pending.remove(j)
        if waiting:
            self._finish(waiting[0], JobResult("cancelled", first_error="cancelled before start"))
            self._pump()                             # the rest of a chain is skipped now
            return True
        return self._cancel_running(job_id, True)

    def _cancel_running(self, job_id, kill_later):
        with self._lock:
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
        with self._lock:                             # nothing may start between the two halves
            waiting, self._pending = self._pending, []
            ids = list(self._running)
        for j in waiting:
            self._finish(j, JobResult("cancelled", first_error="cancelled before start"))
        for i in ids:
            self._cancel_running(i, kill_later)

    def stop_all(self, timeout=None, poll=None):
        """Cancel every job and return only when its processes are gone: see stop_runners."""
        return stop_runners([self], timeout, poll)

    def result(self, job_id):
        return self._results.get(job_id)

    def wait(self, job_id, timeout=None):
        ev = self._done.get(job_id)
        return ev.wait(timeout) if ev is not None else True

    def busy(self):
        """True until every submitted job has its result and its 'finished' event is queued."""
        return not self._all_done()

    def running_count(self):
        with self._lock:
            return len(self._running)

    def run_all(self, jobs, on_event=None, chain=False):
        """Submit jobs, block until all finished; returns JobResults in job order.

        Drains self.events (calling on_event(ev) for each). KeyboardInterrupt stops everything (stop_all); a second
        one kills at once.
        """
        jobs = list(jobs)
        try:
            self._submit(jobs, chain)
            while not all(self._done[j.id].is_set() for j in jobs):
                self._drain(on_event, 0.1)
        except KeyboardInterrupt:
            try:                                     # synchronous: the program may exit right after this
                self.stop_all()
            except KeyboardInterrupt:
                self.stop_all(timeout=0)
        self._drain(on_event, 0)
        return [self._results.get(j.id) or JobResult("cancelled", first_error="cancelled by the user")
                for j in jobs]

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
        """Start what may start and skip what a broken chain rules out, until nothing changes."""
        while True:
            start, skip = [], []
            with self._lock:
                for j in list(self._pending):
                    prev = self._previous.get(j.id)
                    if prev is not None:
                        res = self._results.get(prev.id)
                        if res is None:
                            continue                                  # the job before it has not ended
                        if res.status != "ok":
                            self._pending.remove(j)
                            self._breaker[j.id] = self._breaker.get(prev.id, prev)
                            skip.append(j)
                            continue
                    if len(self._running) < self.max_parallel:
                        self._pending.remove(j)
                        self._running[j.id] = [j, None, False]
                        start.append(j)
            for j in start:
                threading.Thread(target=self._run, args=(j,), name="job-%d" % j.id, daemon=True).start()
            for j in skip:
                broke = self._breaker[j.id]
                self._finish(j, JobResult("skipped", first_error="not started: step %s ended %s"
                                          % (broke.label, self._results[broke.id].status)))
            if not skip:
                return

    def _procs(self):
        """{job id: Popen} of the running jobs whose process has started."""
        with self._lock:
            return dict((i, slot[1]) for i, slot in self._running.items() if slot[1] is not None)

    def _all_done(self):
        with self._lock:
            done = list(self._done.values())
        return all(ev.is_set() for ev in done)

    def _finish(self, job, res):
        if job.after is not None:
            try:
                job.after(res)
            except Exception as e:                   # the result stands; the note goes to the console view
                self.events.put(JobEvent(job.id, "output", "[EMIRTool] run record not written: %s" % e,
                                         label=job.label))
        self._results[job.id] = res
        self.events.put(JobEvent(job.id, "finished", result=res, label=job.label))
        self._done[job.id].set()

    @staticmethod
    def _signal_group(proc, sig):
        """sig to the process group of proc (also when the leader has ended: leftover children)."""
        try:
            os.killpg(proc.pid, sig)
        except OSError:                              # the group is gone
            pass

    def _terminate(self, proc, kill_later=True):
        """SIGTERM to the group of proc; with kill_later a background thread sends SIGKILL after term_timeout, or
        as soon as the leader has ended, to its leftover children (stop_runners sends it itself)."""
        self._signal_group(proc, signal.SIGTERM)
        if not kill_later:
            return

        def kill():
            try:
                proc.wait(self.term_timeout)
            except subprocess.TimeoutExpired:
                pass
            self._signal_group(proc, signal.SIGKILL)
        threading.Thread(target=kill, daemon=True).start()

    def _cancelled(self, job):
        with self._lock:
            return self._running[job.id][2]

    @staticmethod
    def _start_error(job, e):
        if not os.path.isdir(job.cwd):
            return "working directory %s does not exist" % job.cwd
        msg = "cannot start %r (%s)" % (job.argv[0] if job.argv else "", getattr(e, "strerror", None) or e)
        if job.setting_hint:
            msg += (": set %s to the full path or a wrapper command (an alias of the interactive shell is not seen "
                    "by the tool)" % job.setting_hint)
        return msg

    def _start(self, job):
        """Popen with the output into the log file, or None with the reason: (proc, reason)."""
        with open(job.log_path or os.devnull, "wb") as log:       # the process keeps its own copy of the descriptor
            log.write("".join(line + "\n" for line in job.preface).encode("utf-8", "replace"))
            log.flush()
            try:
                return subprocess.Popen(list(job.argv), cwd=job.cwd, env=tool_env(job.env),
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                        start_new_session=True), ""
            except (OSError, ValueError, IndexError) as e:        # missing, not executable, no #! line, ...
                msg = self._start_error(job, e)
                log.write((msg + "\n").encode("utf-8", "replace"))
                return None, msg

    def _emit(self, job, lines):
        for line in lines:
            self.events.put(JobEvent(job.id, "output", line, label=job.label))

    def _follow(self, job, proc, tail):
        """Wait for the end of proc, emitting its console lines; returns the exit code."""
        while True:
            try:
                rc = proc.wait(POLL_S)
            except subprocess.TimeoutExpired:
                rc = None
            if tail is not None:
                self._emit(job, tail.lines(last=rc is not None))
            if rc is not None:
                return rc

    def _run(self, job):
        t0 = time.monotonic()
        proc = tail = None
        logged = started = False
        res = None
        try:
            if job.before is not None:
                job.before()
            if self._cancelled(job):
                res = JobResult("cancelled", first_error="cancelled before start")
                return
            proc, reason = self._start(job)
            logged = bool(job.log_path)
            if proc is None:
                res = JobResult("not_started", first_error=reason)
                return
            started = True
            with self._lock:
                slot = self._running[job.id]
                slot[1] = proc
                cancelled_early = slot[2]
            self.events.put(JobEvent(job.id, "started", " ".join(shlex.quote(a) for a in job.argv),
                                     label=job.label))
            if cancelled_early:
                self._terminate(proc)
            if job.log_path and self.output_events:
                tail = _LogTail(job.log_path)
            else:
                self._emit(job, job.preface)
            rc = self._follow(job, proc, tail)
            if self._cancelled(job):
                res = JobResult("cancelled", rc)
            elif job.judge is not None:
                status, first_error, checks = job.judge(rc)
                res = JobResult(status, rc, first_error=first_error, checks=checks)
            else:
                res = JobResult("ok" if rc == 0 else "failed", rc,
                                first_error="" if rc == 0 else "exit code %s" % rc)
        except Exception as e:                       # never leave a job without a result
            if proc is not None and proc.poll() is None:
                self._terminate(proc)
            res = JobResult("failed" if started else "not_started", proc.poll() if proc is not None else None,
                            first_error="%s%s" % ("runner error: " if started else "", e))
        finally:
            if tail is not None:
                tail.close()
            res = res or JobResult("failed", first_error="runner error")
            with self._lock:                         # a cancel that came while the files were judged still counts
                if self._running[job.id][2] and started:
                    res = JobResult("cancelled", res.returncode, first_error="cancelled by the user")
                self._running.pop(job.id)
            res.elapsed_s = time.monotonic() - t0
            res.log_path = job.log_path if logged else ""
            self._finish(job, res)
            self._pump()


def stop_runners(runners, timeout=None, poll=None):
    """Stop every job of `runners` before returning (for closing the program while commands run).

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
        JobRunner._signal_group(p, signal.SIGKILL)
    wait(2.0)
    return killed
