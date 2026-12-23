"""
background.py -- work beside the window, in threads (no Qt). The window looks at the objects with a timer; nothing here
calls it. The commands of the tabs Preprocessing and Run have runner.py.

    Task(work)       runs work(task) once: progress, cancel, value or error
    Latest(compute)  computes requests one after another and keeps only what belongs to the newest one

No thread waits for work: each ends with its last job.
"""
import threading
import traceback

__all__ = ["Task", "Latest"]


class Task(object):
    """work(task) in a thread of its own. work may call task.progress(done, total) and look at task.is_set(), true after
    cancel(). When finished(): value, or error (the exception) and trace (its text)."""

    def __init__(self, work):
        self._work, self._stop = work, threading.Event()
        self.share = 0.0                              # done part of the work, 0 ... 1
        self.value, self.error, self.trace = None, None, ""
        self._thread = threading.Thread(target=self._run, name="emirtool-task", daemon=True)
        self._thread.start()

    def _run(self):
        work, self._work = self._work, None           # what it refers to is freed with the work
        try:
            self.value = work(self)
        except Exception as e:
            self.trace = traceback.format_exc()
            self.error = e.with_traceback(None)       # the frames hold the data of the work

    def progress(self, done, total):
        self.share = min(1.0, done / float(total)) if total else 1.0

    def cancel(self):
        self._stop.set()

    def is_set(self):
        return self._stop.is_set()

    def finished(self):
        return not self._thread.is_alive()

    def join(self, timeout=None):
        """Wait for the end; False when the time was not enough."""
        self._thread.join(timeout)
        return self.finished()


class Latest(object):
    """compute(job) in a thread. A request replaces one that waits; the result of an older one is dropped, whenever it
    comes."""

    def __init__(self, compute):
        self.compute, self.newest = compute, 0        # number of the newest request
        self._lock = threading.Lock()
        self._job = self._result = self._thread = None
        self._waiting = False                         # the newest request has not been answered

    def request(self, job):
        """Returns the number of the request."""
        with self._lock:
            self.newest += 1
            self._job, self._result, self._waiting = (self.newest, job), None, True
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="emirtool-latest", daemon=True)
                self._thread.start()
            return self.newest

    def _run(self):
        while True:
            with self._lock:
                if self._job is None:
                    self._thread = None
                    return
                (number, job), self._job = self._job, None
            value, error = None, ""
            try:
                value = self.compute(job)
            except Exception:
                error = traceback.format_exc()
            job = None                                # frees the data of the job before the next one
            self.deliver(number, value, error)

    def deliver(self, number, value, error=""):
        """A result; dropped when a newer request was made."""
        with self._lock:
            if number == self.newest and self._waiting:
                self._result = number, value, error

    def take(self):
        """(number, value, error text) of the newest request once it is done, then None."""
        with self._lock:
            result, self._result = self._result, None
            if result is not None:
                self._waiting = False
            return result

    def busy(self):
        """True until the result of the newest request was taken."""
        return self._waiting

    def drop(self):
        """Forget all requests and results."""
        with self._lock:
            self.newest += 1
            self._job = self._result = None
            self._waiting = False

    def join(self, timeout=None):
        """Wait until nothing is computed; False when the time was not enough."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()
