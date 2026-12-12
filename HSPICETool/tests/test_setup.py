"""Tests of hspicetool.setup (data model, JSON persistence)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool import setup as S  # noqa: E402
from hspicetool.analyses import Sweep  # noqa: E402


def read_json(path):
    with open(path) as fh:
        return json.load(fh)


def sample(d):
    s = S.Setup.new(os.path.join(d, "amp.sp"))
    s.simulator = S.Simulator("bsub -I hspice", "-hpp", 4, 2)
    s.temp_nominal = 25.0
    m1 = s.add_model(os.path.join(d, "models", "pdk.lib"), "lib", "tt")
    s.add_model("/elsewhere/extra.inc", "include")
    s.corners.append(S.Corner("ss", True, {m1.id: "ss"}, [-40.0, 125.0], {"vdd": "0.72"}))
    s.params.append(S.Param("wn", "1u"))
    s.options.values["runlvl"] = "5"
    s.options.raw_lines.append(".option accurate")
    s.add_analysis("TRAN", {"tstop": "50n"}, Sweep("monte", count="100"))
    s.monte.seed = "12"
    s.monte.split_jobs = 3
    s.probes.append(S.Probe("TRAN", "v(out)"))
    s.measures.append(S.Measure("tdel", "TRAN", "TRIG v(in) VAL=0.4 RISE=1 TARG v(out) VAL=0.4 FALL=1",
                                spec_max="100p", unit="s"))
    s.extra_lines = "vin in 0 pulse(0 0.8 1n 10p 10p 5n 10n)\n"
    s.gmid = {"n_jobs": 2}
    s.viewer = {"plots": [1, 2]}
    return s


class SetupJson(unittest.TestCase):
    def test_round_trip_and_relative_paths(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            s = sample(d)
            path = os.path.join(d, "amp.sp" + S.SETUP_SUFFIX)
            self.assertEqual(S.default_setup_path(os.path.join(d, "amp.sp")), path)
            s.save(path)
            self.assertEqual([f for f in os.listdir(d) if f.endswith(".tmp")], [])
            raw = read_json(path)
            self.assertEqual(raw["version"], S.SCHEMA_VERSION)
            self.assertEqual(raw["netlist"], "amp.sp")
            self.assertEqual(raw["models"][0]["path"], "models/pdk.lib")
            self.assertEqual(raw["models"][1]["path"], "/elsewhere/extra.inc")
            t = S.Setup.load(path)
            self.assertEqual(t.to_json(d), s.to_json(d))
            self.assertEqual(t.netlist, os.path.join(d, "amp.sp"))
            self.assertEqual(t.models[0].path, os.path.join(d, "models", "pdk.lib"))
            self.assertEqual(t.analyses[0].sweep, Sweep("monte", count="100"))
            self.assertEqual(t.corners[0].temps, [-40.0, 125.0])
            self.assertEqual(t.dumps(d), s.dumps(d))          # deterministic text

    def test_unknown_keys_and_coercion(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            path = os.path.join(d, "x.json")
            with open(path, "w") as fh:
                json.dump({"version": 99, "future_feature": {"a": 1}, "simulator": {"threads": "x",
                           "parallel_jobs": 0}, "temp_nominal": "hot", "models": [{"path": "m.lib"},
                           {"id": "m1", "path": "n.lib"}, "junk"], "analyses": [{"type": "tran",
                           "values": {"tstop": 5}, "sweep": "bad", "zzz": 1}], "corners": [{"name": "tt",
                           "temps": [27, "x", 85]}], "options": None}, fh)
            s = S.Setup.load(path)
            self.assertTrue(any("newer" in w for w in s.warnings))
            self.assertEqual(s.extra, {"future_feature": {"a": 1}})
            self.assertEqual((s.simulator.threads, s.simulator.parallel_jobs), (0, 1))
            self.assertEqual(s.temp_nominal, 27.0)
            self.assertEqual(len({m.id for m in s.models}), 2)
            self.assertEqual(s.analyses[0].type, "TRAN")
            self.assertEqual(s.analyses[0].values["tstop"], "5")
            self.assertIsNone(s.analyses[0].sweep)
            self.assertEqual(s.corners[0].temps, [27.0, 85.0])
            s.save(path)
            self.assertEqual(read_json(path)["future_feature"], {"a": 1})

    def test_errors(self):
        with tempfile.TemporaryDirectory(prefix="hsp tool ") as d:
            p = os.path.join(d, "bad.json")
            with open(p, "w") as fh:
                fh.write("{not json")
            with self.assertRaises(S.SetupError):
                S.Setup.load(p)
            with open(p, "w") as fh:
                fh.write("[1, 2]")
            with self.assertRaises(S.SetupError):
                S.Setup.load(p)
            with self.assertRaises(S.SetupError):
                S.Setup.load(os.path.join(d, "missing.json"))
            n = S.Setup.load_or_new(os.path.join(d, "a.sp"))
            self.assertEqual(n.netlist, os.path.join(d, "a.sp"))

    def test_new_id(self):
        self.assertEqual(S.new_id("m", ["m1", "m3"]), "m2")
        self.assertEqual(S.new_id("a", []), "a1")



class DefaultProbes(unittest.TestCase):
    def test_add_default_probes_once(self):
        s = S.Setup.new("/tmp/x.sp")
        s.add_analysis("LINNF")
        self.assertEqual(s.add_default_probes("LINNF"),
                         ["AC nfmin nf rn gamma_opt(m) gamma_opt(p) g_as s21(db) s11(db) s22(db) k_stability_factor"])
        self.assertEqual(s.add_default_probes("LINNF"), [])                 # identical probe exists
        s.probes[0].expr = "NFMIN  nf rn GAMMA_OPT(M)  gamma_opt(p) g_as s21(db) s11(db) s22(db) K_STABILITY_FACTOR"
        self.assertEqual(s.add_default_probes("linnf"), [])                 # case and spacing ignored
        self.assertEqual(s.add_default_probes("TRAN"), [])                  # no defaults
        self.assertEqual(len(s.probes), 1)

if __name__ == "__main__":
    unittest.main()
