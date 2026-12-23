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

from emirtool.gui import qtenv  # noqa: E402
from emirtool.setup import Extraction, Setup  # noqa: E402

for _name in (qtenv.SAVED, qtenv.MODE):              # of the shell the tests are started from
    os.environ.pop(_name, None)

FAKE = os.path.join(HERE, "fake_xcalibre.py")
FAKE_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(FAKE))
PY = shlex.quote(sys.executable) + " "
FAKE_VCD2VEC = PY + shlex.quote(os.path.join(HERE, "fake_vcd2vec.py"))
FAKE_XA = PY + shlex.quote(os.path.join(HERE, "fake_xa.py"))
OUT_FOLDERS = ("CDLOUT", "STREAMOUT")                # neither the tool nor the stub makes them
CFG = b"# made by hand\nTARGET_PWRA: YES\nX_KEY: 1\n"  # the engineer's emir.cfg: invented lines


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
    """self.d: work area (with a blank) and the folders of the CDL and GDS files; self.ex: a valid setup that uses the
    stub, with the config file and a hand-made emir.cfg (CFG); self.trace(): its calls. All folders are the work area,
    as with a setup file of version 1; test_layout.py covers the three folders."""

    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="emir tool ")
        self.addCleanup(td.cleanup)
        self.d = os.path.realpath(td.name)
        for name in OUT_FOLDERS:
            os.mkdir(os.path.join(self.d, name))
        self.trace_file = os.path.join(self.d, "trace.jsonl")
        env = mock.patch.dict(os.environ, {"FAKE_XCALIBRE_TRACE": self.trace_file, "FAKE_XCALIBRE": "",
                                           "FAKE_XCALIBRE_LPE_OUT": "mycell.spf", "FAKE_XCALIBRE_LPE_DATE": "",
                                           "FAKE_XCALIBRE_CFG_DIR": self.d,
                                           "_EMIRTOOL_DATE": "20261223", "PYTHONDONTWRITEBYTECODE": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.ex = Extraction(workdir=self.d, verif_dir=".", xcalibre=FAKE_CMD, lib="mylib", cell="mycell",
                             spf_file="{cell}.spf")
        self.ex.target_pwra = True                          # the EM/IR flow; test_cfg_switch.py has the default
        self.write("emir.cfg", CFG)

    def install(self, name="xcalibre"):
        """The stub as an executable of that name, first on PATH."""
        path = self.write("bin/" + name, ('#!/bin/sh\nexec %s "$@"\n' % FAKE_CMD).encode())
        os.chmod(path, 0o755)
        os.environ["PATH"] = os.path.dirname(path) + os.pathsep + os.environ.get("PATH", "")
        return path

    def libs(self, tree, top="versic_libs"):
        """Synthetic libraries folder in the work area: {library: {cell: "view view"}}; returns its path."""
        for lib, cells in tree.items():
            os.makedirs(self.path(top, lib), exist_ok=True)
            for cell, views in cells.items():
                for view in [""] + views.split():
                    os.makedirs(self.path(top, lib, cell, view), exist_ok=True)
        return self.path(top)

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


VCD = (b"$date\n  a day\n$end\n$timescale 1ps $end\n$scope module tb $end\n$var wire 1 ! CK $end\n"
       b"$scope\n  module dut\n$end\n$scope begin u1 $end\n$upscope $end\n$scope module u2 $end $upscope $end\n"
       b"$upscope $end\n$upscope $end\n$enddefinitions $end\n#0\n1!\n")


class FlowDir(WorkDir):
    """A valid setup (self.s) of the whole flow with the stubs and all hand-made files in the work area."""

    def setUp(self):
        super(FlowDir, self).setUp()
        env = mock.patch.dict(os.environ, {
            "FAKE_XCALIBRE_LPE_OUT": "mycell.pwr.spf", "FAKE_VCD2VEC": "", "FAKE_XA": "",
            "FAKE_VCD2VEC_TRACE": self.path("vec.jsonl"), "FAKE_XA_TRACE": self.path("xa.jsonl")})
        env.start()
        self.addCleanup(env.stop)
        self.ex.spf_file = "./{cell}.pwr.spf"                  # not the former default, which a load replaces
        self.s = s = Setup(self.ex, self.path("emirtool.json"))
        s.run.rundir = "."
        s.sig.vih = s.sig.voh = "0.9"
        s.sig.scope = "tb.dut.u1"
        s.vec.vcd2vec, s.vec.vcd_file = FAKE_VCD2VEC, "{cell}.vcd"
        r = s.run
        r.xa, r.tran_step, r.tran_stop, r.models, r.done_text = FAKE_XA, "10n", "2.5u", "models.list", "run complete"
        r.supplies = [["VSS", "0", False], ["VDD", "0.9", True]]
        for name, data in (("mycell.vcd", VCD), ("models.list", b"x\n"), ("rules.tcl", b"x\n"),
                           ("mycell.pins.sig", b"#in A\n#in VDD\n#in VSS\n#out B<3:0>\n"),
                           ("xa.cfg", b"set_ra_option -pwra 1 -ratcl ra.ratcl\n"
                                      b"#set_ra_option -static_pwra 1 -ratcl ra.ratcl\n"),
                           ("ra.ratcl", b"# setup\ntemp 125\nsource rules.tcl\n  swin 1n 2n\nlast 1\n")):
            self.write(name, data)

    def extracted(self):
        """The files the preprocessing leaves, for a run without it."""
        for name, data in (("CDLOUT/mycell.cdl", b".SUBCKT mycell A B VDD VSS\n.ENDS\n"),
                           ("mycell.pwr.spf", b"*|DSPF 1.0\n.SUBCKT mycell A B VDD VSS\n"),
                           ("I0.subckt", b"XI0 A B VDD VSS mycell\n"), ("mycell.vec", b"x\n")):
            self.write(name, data)

    def lines(self, name):
        """Records of a stub trace."""
        if not os.path.exists(self.path(name)):
            return []
        return [json.loads(x) for x in self.read(name).decode().split("\n")[:-1]]
