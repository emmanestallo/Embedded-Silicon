"""Shared by the tests: paths, the stub as the wrapper command, a work directory with a blank in its path."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from emirtool.setup import Extraction  # noqa: E402

FAKE = os.path.join(HERE, "fake_xcalibre.py")
FAKE_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(FAKE))
GOLDEN = os.path.join(HERE, "golden", "emir.cfg")


def alive(pid):
    """False for a process that is gone or a zombie (ps is in POSIX; /proc is not on every system)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, universal_newlines=True).stdout.strip()
    except OSError:
        return True
    return bool(out) and not out.startswith("Z")


def wait_for(condition, timeout=20.0):
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out")


class WorkDir(unittest.TestCase):
    """self.d: work directory (with a blank); self.ex: a valid setup that uses the stub; self.trace(): its calls."""

    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="emir tool ")
        self.addCleanup(td.cleanup)
        self.d = os.path.realpath(td.name)
        self.trace_file = os.path.join(self.d, "trace.jsonl")
        env = mock.patch.dict(os.environ, {"FAKE_XCALIBRE_TRACE": self.trace_file, "FAKE_XCALIBRE": "",
                                           "FAKE_XCALIBRE_LPE_OUT": "mycell.spf", "PYTHONDONTWRITEBYTECODE": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.ex = Extraction(workdir=self.d, xcalibre=FAKE_CMD, lib="mylib", cell="mycell",
                             lpe_output="{cell}.spf")

    def install(self, name="xcalibre"):
        """The stub as an executable of that name, first on PATH."""
        path = self.write("bin/" + name, ('#!/bin/sh\nexec %s "$@"\n' % FAKE_CMD).encode())
        os.chmod(path, 0o755)
        os.environ["PATH"] = os.path.dirname(path) + os.pathsep + os.environ.get("PATH", "")
        return path

    def path(self, *parts):
        return os.path.join(self.d, *parts)

    def write(self, name, data):
        path = self.path(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def read(self, name):
        with open(self.path(name), "rb") as fh:
            return fh.read()

    def trace(self):
        """Complete records only: the stub may be writing the last one."""
        if not os.path.exists(self.trace_file):
            return []
        with open(self.trace_file) as fh:
            return [json.loads(x) for x in fh.read().split("\n")[:-1]]
