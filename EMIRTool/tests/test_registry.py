"""Consistency of the registry and the rule that no switch or cfg key is spelled outside it."""
import ast
import glob
import os
import unittest
from dataclasses import fields

from common import ROOT

from emirtool import xcalibre as X
from emirtool.setup import Extraction


class Registry(unittest.TestCase):
    def test_every_field_exists_and_is_consistent(self):
        names = set(f.name for f in fields(Extraction))
        for s in X.SWITCHES:
            self.assertIn(s.step, X.STEPS)
            self.assertIn(s.kind, ("flag", "name", "file", "number", "text"))
            self.assertEqual(s.kind == "flag", s.field == "")
            if s.field:
                self.assertIn(s.field, names)
                same = X.field_switches(s.field)
                self.assertEqual(len(set((o.kind, o.default, o.required, o.minimum, o.label) for o in same)), 1, s)
                self.assertTrue(s.label)
        self.assertEqual([X.switches(s)[0].kind for s in X.STEPS], ["flag"] * 3)
        self.assertEqual([X.output_field(s) for s in X.STEPS], ["cdl_file", "gds_file", ""])
        self.assertEqual([X.producer(f) for f in ("cdl_file", "gds_file", "cfg_file")], ["cdl", "gds", ""])

    def test_cfg_keys(self):
        self.assertEqual(len(X.CFG_KEYS), 16)
        self.assertEqual(len(set(k.name for k in X.CFG_KEYS)), 16)
        self.assertTrue(all(k.kind in ("yesno", "int", "text") for k in X.CFG_KEYS))
        self.assertEqual(X.cfg_key("NUM_CORES").minimum, 1)
        self.assertIsNone(X.cfg_key("num_cores"))
        X.cfg_defaults()[0][1] = "changed"
        self.assertEqual(X.cfg_defaults()[0], ["NUM_CORES", "16"])        # a new list each time

    def test_everything_is_unchecked_and_listed(self):
        report = X.unchecked_report()
        for e in X.SWITCHES + X.CFG_KEYS:
            self.assertFalse(e.verified)
            self.assertEqual(e.source, "engineer's flow description, 2026-12-22")
        listed = [line.split()[0] for line in report if X.SOURCE in line]
        self.assertEqual(listed, [e.name for e in X.SWITCHES + X.CFG_KEYS])

    def test_readme_tables(self):
        """The tables of the README name every switch with its field label and default, and every key."""
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            rows = [line for line in fh if line.startswith("|")]
        for s in X.SWITCHES:
            if s.field and s.role != "input":
                head = "| %s | `%s` | " % (s.label, s.name)
                default = "| %s | " % ("`%s`" % s.default if s.default else "empty")
                self.assertTrue(any(r.startswith(head) and default in r for r in rows), s)
        keys = [r.split("`")[1] for r in rows if r.startswith("| `") and r.split("`")[1] in
                [k.name for k in X.CFG_KEYS]]
        self.assertEqual(keys, [k.name for k in X.CFG_KEYS])
        for k in X.CFG_KEYS:
            self.assertTrue(any(r.startswith("| `%s` |" % k.name) and r.endswith("| `%s` |\n" % k.default)
                                for r in rows), k.name)

    def test_names_are_spelled_only_in_the_registry(self):
        names = set(e.name for e in X.SWITCHES + X.CFG_KEYS)
        files = [p for p in glob.glob(os.path.join(ROOT, "emirtool", "*.py"))
                 + glob.glob(os.path.join(ROOT, "emirtool", "gui", "*.py")) if not p.endswith("xcalibre.py")]
        self.assertGreaterEqual(len(files), 5)
        for path in files:
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            found = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     and n.value in names]
            self.assertEqual(found, [], path)


if __name__ == "__main__":
    unittest.main()
