"""Tests of hspicetool.results.linparams: the canonical value of the .LIN outputs from either stored form.

The physical data come from the self-check's closed forms (passive_noise_factor, passive_fmin of the series /
shunt resistive two-port); the two forms are built from the same data by synth.lin_noise_signals, in memory
(no quantisation), so the canonical values must agree to rounding.
"""
import math
import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

from hspicetool import selfcheck as SC  # noqa: E402
from hspicetool.results import linparams as LP  # noqa: E402
from hspicetool.results import synth  # noqa: E402
from hspicetool.results.dataset import ResultTable  # noqa: E402

T = 300.15
RSER = (10.0, 40.0, 100.0)


def physical(rser=RSER):
    """Canonical values per member from the tool's closed forms (one frequency point each)."""
    out = []
    for r in rser:
        fmin, zopt = SC.passive_fmin(r, SC.NF_RSHUNT, T)
        ga = float(SC.passive_available_gain(50.0, r, SC.NF_RSHUNT))
        g = (zopt - 50.0) / (zopt + 50.0)
        out.append(dict((k, np.array([v])) for k, v in (
            ("nfmin", fmin), ("nf", float(SC.passive_noise_factor(50.0, r, SC.NF_RSHUNT, T))), ("rn", 5.0 + r),
            ("gamma_opt", complex(g) * np.exp(0.3j)), ("g_as", ga), ("s21", 0.4 + 0.1j), ("s11", -0.2 + 0.05j),
            ("s22", 0.3 - 0.2j), ("k_stability_factor", 1.5 + r / 100.0))))
    return out


def table(form, phase=True, members=None, phase_word=synth.OBSERVED_PHASE_WORD):
    members = members or physical()
    blocks, names = [], None
    for m in members:
        names, cols = synth.lin_noise_signals(m, form, phase, phase_word)
        blocks.append((np.array([1e6]), cols))
    return ResultTable.from_arrays("ac", "HERTZ", "Hz", None, None, sweep_name="rser", sweep_values=list(RSER),
                                   blocks=blocks, names=names)


class Names(unittest.TestCase):
    def test_type_class(self):
        for w, c in (("db", "db"), ("DB)", "db"), ("mag", "mag"), ("m", "mag"), ("p", "phase_deg"),
                     ("pd", "phase_deg"), ("phase", "phase_deg"), ("pha", "phase_deg"), ("ph", "phase_deg"),
                     ("pr", "phase_rad"), ("r", "real"), ("re", "real"), ("real", "real"), ("i", "imag"),
                     ("im", "imag"), ("imag", "imag"), ("t", "delay"), ("xyz", "unknown"), ("", "unknown"),
                     (None, "plain")):
            self.assertEqual(LP.type_class(w), c, w)

    def test_parse_name(self):
        ln = LP.parse_name("GAMMA_OP(MAG")
        self.assertEqual((ln.base, ln.written, ln.word, ln.cls), ("gamma_opt", "gamma_op", "mag", "mag"))
        self.assertEqual(LP.parse_name("k_stabil(mag").base, "k_stability_factor")
        self.assertEqual(LP.parse_name("mu_stabi(m)").base, "mu_stability_factor")
        self.assertEqual(LP.parse_name("nfmin(db").cls, "db")
        self.assertEqual(LP.parse_name("gamma_opt").cls, "plain")
        self.assertEqual(LP.parse_name("s(2,1)(db").base, "s(2,1)")
        self.assertEqual(LP.parse_name("s21(db").base, "s21")
        for n in ("v(mag", "v(out", "vdb(out", "gamma_o(mag", "gamma_opx(mag", "nfmin#2", "x(1,2)(db"):
            self.assertIsNone(LP.parse_name(n), n)

    def test_typed_aliases(self):
        a = LP.typed_aliases("gamma_op(mag")
        for k in ("gamma_opt(mag)", "gamma_opt(m)", "gamma_opt(m", "gamma_op(m)"):
            self.assertIn(k, a)
        self.assertNotIn("gamma_opt", a)                   # plain requests are decided per table (postfile N5)
        self.assertIn("k_stability_factor(m)", LP.typed_aliases("k_stabil(mag"))
        self.assertIn("nfmin(db)", LP.typed_aliases("nfmin(db"))
        self.assertEqual(LP.typed_aliases("nfmin"), [])
        self.assertEqual(LP.typed_aliases("v(mag"), [])


class Accessor(unittest.TestCase):
    def test_both_forms_same_canonical_values(self):
        guide, obs, obs_rad = table("guide"), table("observed"), table("observed", phase_word="pr")
        phys = physical()
        for k in range(len(RSER)):
            for base in ("nfmin", "nf", "g_as", "rn", "k_stability_factor", "gamma_opt"):
                g = LP.quantity(guide, base, k).y
                o = LP.quantity(obs, base, k).y
                want = phys[k][base]
                np.testing.assert_allclose(g, want, rtol=1e-12, err_msg=base)
                np.testing.assert_allclose(o, want, rtol=1e-9, atol=0, err_msg=base)
                self.assertEqual(np.iscomplexobj(o), base == "gamma_opt", base)
            np.testing.assert_allclose(LP.magnitude(obs, "gamma_opt", k).y, abs(phys[k]["gamma_opt"]), rtol=1e-12)
            np.testing.assert_allclose(LP.magnitude(guide, "gamma_opt", k).y, abs(phys[k]["gamma_opt"]), rtol=1e-12)
        # a phase in radians ('pr'): the written column holds degrees here, so the value must differ (class honoured)
        self.assertGreater(abs(LP.quantity(obs_rad, "gamma_opt", 0).y[0] - phys[0]["gamma_opt"][0]), 1e-3)
        self.assertEqual(LP.quantity(guide, "rn", 0).unit, "Ω")

    def test_real_imag_form(self):
        phys = physical()
        blocks = [(np.array([1e6]), {"gamma_opt(r": m["gamma_opt"].real, "gamma_opt(i": m["gamma_opt"].imag})
                  for m in phys]
        t = ResultTable.from_arrays("ac", "HERTZ", "Hz", None, None, sweep_name="rser", sweep_values=list(RSER),
                                    blocks=blocks, names=["gamma_opt(r", "gamma_opt(i"])
        np.testing.assert_allclose(LP.quantity(t, "gamma_opt", 2).y, phys[2]["gamma_opt"], rtol=1e-12)

    def test_magnitude_only_raises(self):
        t = table("observed", phase=False)
        with self.assertRaises(LP.MagnitudeOnlyError) as cm:
            LP.quantity(t, "gamma_opt", 0)
        msg = str(cm.exception)
        self.assertIn("gamma_op(mag", msg)
        self.assertIn("phase is not in the file", msg)
        self.assertIn("add .PROBE AC gamma_opt(m) gamma_opt(p)", msg)
        self.assertEqual(cm.exception.stored, ["gamma_op(mag"])
        np.testing.assert_allclose(LP.magnitude(t, "gamma_opt", 0).y, abs(physical()[0]["gamma_opt"]), rtol=1e-12)
        self.assertIsNone(LP.virtual_wave(t, "gamma_opt", 0))
        self.assertIsNotNone(LP.virtual_wave(table("observed"), "gamma_opt", 0))
        with self.assertRaises(LP.LinFormError):
            LP.quantity(t, "zopt", 0)                                       # not stored at all

    def test_power_ratio_names(self):
        for n, want in (("nfmin", True), ("NF", True), ("g_as(mag", True), ("nfmin(db", False), ("nf(db", False),
                        ("rn", False), ("s21(db", False), ("k_stabil(mag", False)):
            self.assertIs(LP.is_power_ratio_name(n), want, n)

    def test_db_value_is_ten_log10(self):
        t = table("observed")
        w = t.wave("nf(db", 0)
        self.assertAlmostEqual(float(w.y[0]), 10 * math.log10(float(LP.quantity(t, "nf", 0).y[0])), places=12)


if __name__ == "__main__":
    unittest.main()
