"""Consistency of the registry and the rule that no switch is spelled outside it."""
import ast
import glob
import os
import re
import unittest
from dataclasses import fields

from common import ROOT

from emirtool import vcd2vec as V
from emirtool import xa as XA
from emirtool import xcalibre as X
from emirtool.setup import SECTIONS, Extraction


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
                if s.choices:
                    self.assertEqual(s.kind, "text")
                    self.assertIn(s.default, s.choices)
        self.assertEqual([X.switches(s)[0].kind for s in X.STEPS], ["flag"] * 3)
        self.assertEqual([X.output_field(s) for s in X.STEPS], ["cdl_file", "gds_file", ""])
        self.assertEqual([X.producer(f) for f in ("cdl_file", "gds_file", "cfg_file")], ["cdl", "gds", ""])

    def test_everything_unchecked_is_listed(self):
        report = X.unchecked_report()
        known = X.SWITCHES
        checked = [e for e in known if e.verified]
        self.assertEqual([(e.step, e.name, e.default, e.source) for e in checked], [
            ("cdl", "-s", "./CDLOUT/{cell}.cdl", "engineer's statement, 2026-12-23"),
            ("gds", "-l", "./STREAMOUT/{cell}.gds", "engineer's statement, 2026-12-23"),
            ("lpe", "-corner", "rcbest", "engineer's statement, 2026-12-23")])
        for e in known:
            self.assertEqual(e.source == "engineer's flow description, 2026-12-22", not e.verified)
        listed = [line.split()[0] for line in report if X.SOURCE in line]
        self.assertEqual(listed, [e.name for e in known if not e.verified])
        self.assertIn("Unchecked: %d of %d switches" % (len(X.SWITCHES) - 3, len(X.SWITCHES)), report[0])
        self.assertFalse([line for line in report if "confirmed by the engineer" in line or X.CONFIRMED in line])

    def test_readme_tables(self):
        """The tables of the README name every switch with its field label and default."""
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            rows = [line for line in fh if line.startswith("|")]
        for s in X.SWITCHES + V.SWITCHES:
            if s.field and s.role != "input":
                head = "| %s | `%s` | " % (s.label, s.name)
                default = "| %s | " % ("`%s`" % s.default if s.default else "empty")
                self.assertTrue(any(r.startswith(head) and default in r for r in rows), s)

    def test_flow_registries(self):
        """The fields of every switch and directive exist in their section; verified entries cite a page."""
        for s in V.SWITCHES:
            if s.field:
                self.assertIn(s.field, [f.name for f in fields(SECTIONS[s.section])], s)
        self.assertEqual([d.field for d in V.parameters()],
                         [f.name for f in fields(SECTIONS["sig"]) if f.name in
                          ("vih", "vil", "voh", "vol", "trise", "tfall", "slope", "scope")])
        entries = XA.SWITCHES + XA.COMMANDS + (XA.WAVE_SWITCH,) + XA.RA_OPTIONS + XA.RATCL
        version = r"( [A-Z]-20[0-9]{2}\.[0-9]{2}(-SP[0-9])?)?"             # none: the one the registry assumes
        for e in entries:
            self.assertEqual(e.verified, bool(re.fullmatch(r"(CR|UG)%s p\. [0-9]+(-[0-9]+)?" % version, e.source)), e)
        self.assertEqual([e.name for e in entries if not e.verified],
                         ["-nspectre", "load_vector_file -file", "set_vector_option -vec_mode",
                          "set_ra_option -static_pwra", "temp", "source"])
        self.assertEqual([e.name for e in XA.COMMANDS if e.emir_only],
                         ["set_powernet_option -report", "set_powernet_option -supply_node", "set_ra_net -selectnet",
                          "set_ra_net_type -pwnet"])

    def test_every_registry_lists_what_is_unchecked(self):
        text = "\n".join(V.unchecked_report())
        for e in V.SWITCHES + tuple(V.parameters()) + V.PINS:
            self.assertIn("  %s " % e.name, text)
        text = "\n".join(XA.unchecked_report())
        for e in XA.SWITCHES + XA.COMMANDS + (XA.WAVE_SWITCH,) + XA.RA_OPTIONS + XA.RATCL + (XA.XA_CMD, XA.LAYOUT):
            self.assertEqual("  %s " % e.name in text, not e.verified, e.name)
        self.assertIn("whether the installed version follows `set_waveform_option -format out` in the deck", text)

    def test_packages(self):
        """PyQt5 with its Qt is imported in gui/qt.py alone and numpy in asciimap.py and wavefile.py alone;
        pyqtgraph needs a Python with ctypes."""
        found, files = set(), 0
        for pattern in ("emir.py", "emirview.py", "emirtool/*.py", "emirtool/gui/*.py", "docs/*.py"):
            for path in glob.glob(os.path.join(ROOT, pattern)):
                files += 1
                with open(path, encoding="utf-8") as fh:
                    tree = ast.parse(fh.read())
                for n in ast.walk(tree):
                    names = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                        [n.module] if isinstance(n, ast.ImportFrom) and not n.level else []
                    found.update((name.split(".")[0], os.path.relpath(path, ROOT)) for name in names)
        self.assertGreater(files, 20)
        self.assertEqual([f for f in sorted(found) if f[0] in ("pyqtgraph", "ctypes", "_ctypes")], [])
        self.assertEqual(sorted(f for name, f in found if name == "numpy"), [
            os.path.join("emirtool", "asciimap.py"), os.path.join("emirtool", "wavefile.py")])
        self.assertEqual([f for name, f in found if name == "PyQt5"], [os.path.join("emirtool", "gui", "qt.py")])
        with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as fh:
            self.assertEqual([x for x in fh.read().splitlines() if x and not x.startswith("#")], [
                "PyQt5==5.15.11", "PyQt5-Qt5==5.15.19", "numpy==2.0.2"])

    def test_removed_step_is_not_named(self):
        """The technology config was removed in 0.4.0. Two places may name it: the loader, which drops the old section,
        and the problem text that says what makes the verification folder."""
        found = []
        for d, _, names in os.walk(os.path.join(ROOT, "emirtool")):
            for path in (os.path.join(d, n) for n in names if n.endswith(".py")):
                with open(path, encoding="utf-8") as fh:
                    found += [(os.path.basename(path), line.strip()) for line in fh if re.search(
                        r"CONFIG_SWITCHES|CONFIG_STEP|cdslib|cds\.lib|config_output|(?<![\w-])-(config|tech)\b|"
                        r"""\.config\b|[Tt]echnology config|["']config["']""", line)]
        self.assertEqual([name for name, _ in sorted(found)], ["setup.py", "xcalibre.py"], found)
        self.assertEqual([line for _, line in sorted(found)][0].split("  ")[0], 'REMOVED_STEP = "config"')
        self.assertIn("`xcalibre -config` makes it and is run outside EMIRTool", X.NO_VERIF)
        self.assertEqual([t for t in X.unchecked_report() if "echnology" in t or "-config" in t], [])

    def test_switch_of_the_config_file(self):
        """Its key is spelled in one line of the code, and nothing is named after the one of 0.8.0."""
        lines = []
        for d, _, names in os.walk(os.path.join(ROOT, "emirtool")):
            for path in (os.path.join(d, n) for n in names if n.endswith(".py")):
                with open(path, encoding="utf-8") as fh:
                    lines += [line.rstrip() for line in fh]
        self.assertEqual([x for x in lines if X.PWRA_KEY in x], ['PWRA_KEY = "TARGET_PWRA"'])
        self.assertEqual([x.split("  ")[0] for x in lines if X.OLD_CFG_KEY in x], ['OLD_CFG_KEY = "POWER_EXTRACT"'])
        self.assertEqual([x for x in lines if re.search(r"power[_ -]extract|POWER_KEY", x, re.I)
                          and X.OLD_CFG_KEY not in x], [])
        report = "\n".join(X.unchecked_report())
        for text in ("the engineer's file holds TARGET_PWRA: YES", "how the wrapper finds it there is unknown",
                     "how the wrapper, started in the verification folder, finds the config file at the top"):
            self.assertIn(text, report)

    def test_no_code_writes_the_config_file(self):
        """The generator of 0.13.0 is gone, with every name that belonged to it. That a run leaves the file alone is in
        test_cfg_place.py."""
        gone = re.compile(r"\b(write_cfg|cfg_text|cfg_sha256|parse_cfg|validate_cfg|cfg_defaults|cfg_key|CFG_KEYS|"
                          r"CfgKey|CfgPanel|cfg_panel|CfgForeignError)\b|--write-cfg")
        for d, _, names in os.walk(os.path.join(ROOT, "emirtool")):
            for path in (os.path.join(d, n) for n in names if n.endswith(".py")):
                self.assertNotEqual(os.path.basename(path), "cfg_panel.py")
                with open(path, encoding="utf-8") as fh:
                    self.assertEqual([line for line in fh if gone.search(line)], [], path)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "tests", "golden", "emir.cfg")))

    def test_name_of_the_libraries_folder(self):
        """The default is the only place of the code that names it."""
        found = []
        for d, _, names in os.walk(os.path.join(ROOT, "emirtool")):
            for path in (os.path.join(d, n) for n in names if n.endswith(".py")):
                with open(path, encoding="utf-8") as fh:
                    found += [line.strip() for line in fh if Extraction().lib_dir in line]
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0].startswith('lib_dir: str = "versic_libs"'), found)

    def test_names_are_spelled_only_in_the_registry(self):
        exact = set(e.name for e in X.SWITCHES + V.SWITCHES + V.PINS + XA.SWITCHES + (XA.WAVE_SWITCH,) + tuple(V.parameters())) | {
            X.PWRA_KEY, X.OLD_CFG_KEY}
        inside = set(t for e in XA.COMMANDS + XA.RA_OPTIONS for t in (e.command, e.option)) | {
            XA.RATCL_WINDOWS.name, XA.SSL2_VARIABLE, "xa_cmd=", "simulator lang"}
        files = [p for p in glob.glob(os.path.join(ROOT, "emirtool", "*.py"))
                 + glob.glob(os.path.join(ROOT, "emirtool", "gui", "*.py"))
                 if os.path.basename(p) not in ("xcalibre.py", "vcd2vec.py", "xa.py")]
        self.assertGreaterEqual(len(files), 12)
        for path in files:
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            docs = set(id(n.body[0].value) for n in ast.walk(tree) if isinstance(
                n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body and isinstance(n.body[0], ast.Expr))
            texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     and id(n) not in docs]
            self.assertEqual([t for t in texts if t in exact or any(
                re.search(r"(?<![\w-])%s(?!\w)" % re.escape(n), t) for n in inside)], [], path)


if __name__ == "__main__":
    unittest.main()
