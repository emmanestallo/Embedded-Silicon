"""Tests of docs/make_schematics.py without SchemX: netlist-versus-description and drawing (.schemx) checks."""
import copy
import importlib.util
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))

_spec = importlib.util.spec_from_file_location("make_schematics",
                                               os.path.join(HERE, os.pardir, "docs", "make_schematics.py"))
MS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MS)


class Schematics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tm = MS.TextMetrics("Arial")

    def build(self, key, descriptions=None):
        doc, _texts, nl, _facts = MS.prepare(key, "Arial", self.tm, descriptions)
        return json.loads(MS.encode(doc)), nl

    def test_all_descriptions_match_their_netlists(self):
        for key in MS.NAMES:
            doc, nl = self.build(key)
            problems, _facts = MS.check_geometry(key, doc, nl)
            self.assertEqual(problems, [], key)
            self.assertEqual(doc["version"], 2)

    def test_output_is_deterministic(self):
        for key in MS.NAMES:
            a, _ = self.build(key)
            b, _ = self.build(key)
            self.assertEqual(MS.encode(a), MS.encode(b), key)

    def test_reversed_current_source_is_named(self):
        descs = copy.deepcopy(MS.DESCRIPTIONS)
        for p in descs["osc_pn"].parts:
            if p.name == "g1":
                p.nodes = tuple(reversed(p.nodes))
        with self.assertRaises(MS.Mismatch) as cm:
            MS.prepare("osc_pn", "Arial", self.tm, descs)
        self.assertIn("g1", str(cm.exception))
        self.assertIn("direction", str(cm.exception))

    def test_passive_node_order_is_free_but_a_wrong_node_is_named(self):
        descs = copy.deepcopy(MS.DESCRIPTIONS)
        for p in descs["rc_lin"].parts:
            if p.name == "c1":
                p.nodes = ("in", "0")
        with self.assertRaises(MS.Mismatch) as cm:
            MS.prepare("rc_lin", "Arial", self.tm, descs)
        self.assertIn("c1", str(cm.exception))
        self.assertEqual(MS.compare_description(MS.DESCRIPTIONS["rc_lin"], MS.read_netlist("rc_lin")[1]), [])

    def test_geometry_check_finds_a_moved_element(self):
        doc, nl = self.build("rc_lin")
        for e in doc["elements"]:
            if e["name"] == "C_1":
                e["pos"][0] += 10
        problems, _facts = MS.check_geometry("rc_lin", doc, nl)
        self.assertTrue(any(p.startswith("c1") for p in problems), problems)
        self.assertTrue(any("lies on no pin" in p for p in problems), problems)

    def test_geometry_check_finds_a_short(self):
        doc, nl = self.build("rc_main")
        doc["wires"].append({"id": MS.element_id("rc_main", "extra"), "points": [[20.0, 0.0], [20.0, 100.0]],
                             "arrowStart": False, "arrowEnd": False, "dashed": False})
        problems, _facts = MS.check_geometry("rc_main", doc, nl)
        self.assertTrue(any("shorted" in p for p in problems), problems)

    def test_pin_transform_matches_schemx_rotations(self):
        # symbols.mjs pins (0,-30)/(0,30); document.mjs elementTransform rot 1 = (x, y) -> (-y, x)
        e = {"kind": "resistor", "pos": [100, 0], "rot": 3, "flip": False}
        self.assertEqual(MS.element_pins(e), [(70.0, 0.0), (130.0, 0.0)])
        e["rot"] = 1
        self.assertEqual(MS.element_pins(e), [(130.0, 0.0), (70.0, 0.0)])
        e["rot"] = 2
        self.assertEqual(MS.element_pins(dict(e, pos=[0, 50])), [(0.0, 80.0), (0.0, 20.0)])


if __name__ == "__main__":
    unittest.main()
