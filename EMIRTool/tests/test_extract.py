"""Commands, emir.cfg, validation rules and ownership of the cfg file. Nothing is started here."""
import os
import unittest

from common import FAKE_CMD, GOLDEN, OUT_FOLDERS, WorkDir

from emirtool import extract as E
from emirtool.setup import Extraction


class Commands(WorkDir):
    def test_golden_command_lines(self):
        ex = Extraction(workdir=self.d, lib="mylib", cell="mycell")
        self.assertEqual([E.command_line(E.step_command(ex, s)) for s in ("cdl", "gds", "lpe")], [
            "xcalibre -cdl -lib mylib -cell mycell -view schematic -s ./CDLOUT/mycell.cdl",
            "xcalibre -gds -lib mylib -cell mycell -view layout -l ./STREAMOUT/mycell.gds",
            "xcalibre -lpe -cell mycell -mode ronly -s ./CDLOUT/mycell.cdl -l ./STREAMOUT/mycell.gds -res 10 "
            "-cap 10e-15 -corner rcbest -temp 125 -inc lvs_vconn"])
        ex.power_extract = True
        self.assertTrue(E.command_line(E.step_command(ex, "lpe")).endswith(" -inc lvs_vconn -cfg emir.cfg"))

    def test_optional_switches_wrapper_and_extra_arguments(self):
        ex = Extraction(workdir=self.d, xcalibre="'/opt/my tools/xcalibre' -q", cell="c", res="", cap="", inc="",
                        cdl_file="a b/{cell}.cdl")
        ex.extra_args["lpe"], ex.power_extract = "-x 'y z'", True
        argv = E.step_command(ex, "lpe")
        self.assertEqual(argv, ["/opt/my tools/xcalibre", "-q", "-lpe", "-cell", "c", "-mode", "ronly", "-s",
                                "a b/c.cdl", "-l", "./STREAMOUT/c.gds", "-corner", "rcbest", "-temp", "125", "-cfg",
                                "emir.cfg", "-x", "y z"])
        self.assertIn("'a b/c.cdl'", E.command_line(argv))
        self.assertIn("-lib ''", E.command_line(E.step_command(ex, "cdl")))       # missing value stays visible
        with self.assertRaises(E.ExtractError):
            E.step_command(ex, "drc")

    def test_expand_and_resolve(self):
        ex = Extraction(workdir=self.d, verif_dir=".", lib="{cell}", cell="c")
        self.assertEqual(E.expand("{lib}/{cell}.x", ex), "{cell}/c.x")            # one pass
        for bad in ("{", "a}", "{}", "{Cell}", "{lib_name}", "{{cell}}", "{cell!r}"):
            with self.assertRaises(E.ExtractError, msg=bad):
                E.expand(bad, ex)
        self.assertEqual(E.resolve(ex, "./x/../{cell}.cdl"), self.path("c.cdl"))
        self.assertEqual(E.resolve(ex, "/abs/{cell}"), "/abs/c")
        self.assertEqual(E.run_dir(ex), self.path("emirtool_runs", "prep", "c"))


class CfgText(WorkDir):
    def test_golden(self):
        with open(GOLDEN, "rb") as fh:
            golden = fh.read()
        self.assertEqual(E.cfg_text(self.ex).encode(), golden)
        self.assertEqual(golden.count(b"\n"), 16)
        self.assertEqual(E.parse_cfg(golden.decode()), (self.ex.cfg, []))

    def test_round_trip(self):
        self.ex.cfg = [["Z_9", "a: b  c"], ["A", "#1"], ["B", "NO"]]
        self.assertEqual(E.parse_cfg(E.cfg_text(self.ex)), (self.ex.cfg, []))
        path = E.write_cfg(self.ex)
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(E.parse_cfg(fh.read()), (self.ex.cfg, []))

    def test_malformed_lines(self):
        pairs, problems = E.parse_cfg("A: 1\r\n\n# note\nB 2\nC:\n9D: 1\nE:1\n  F:  x  \nA: 3")
        self.assertEqual(pairs, [["A", "1"], ["F", "x"], ["A", "3"]])
        self.assertEqual([p.field for p in problems], ["line:%d" % n for n in (3, 4, 5, 6, 7, 9)])
        self.assertIn("line 4 is not KEY: VALUE: B 2", str(problems[1]))
        self.assertIn("repeats the key A of line 1", str(problems[-1]))
        self.assertEqual(E.parse_cfg(""), ([], []))


class Validation(WorkDir):
    def check(self, run=None, **changes):
        """(problem fields, warning fields, all text) of the steps `run` with the given fields changed."""
        ex = Extraction(**dict(vars(self.ex), **changes))
        problems, warnings = E.validate(ex, run)
        for i in problems + warnings:
            self.assertEqual(str(i), i.text)
        warnings = [w for w in warnings if w.field != "workdir"]          # the blank in the test directory
        return [p.field for p in problems], [w.field for w in warnings], "\n".join(map(str, problems + warnings))

    def bad(self, field, text, run=None, **changes):
        problems, _, all_text = self.check(run, **changes)
        self.assertEqual(problems, [field], all_text)
        self.assertIn(text, all_text)

    def good(self, run=None, **changes):
        problems, warnings, text = self.check(run, **changes)
        self.assertEqual((problems, warnings), ([], []), text)

    def warned(self, field, text, run=None, **changes):
        problems, warnings, all_text = self.check(run, **changes)
        self.assertEqual((problems, warnings), ([], [field]), all_text)
        self.assertIn(text, all_text)

    def test_valid(self):
        self.good()
        self.assertEqual([w.field for w in E.validate(self.ex)[1]], ["workdir"])      # blank in the path

    def test_names(self):
        self.bad("lib", "empty", lib="")
        self.bad("lib", "empty", ["cdl"], lib="")
        self.bad("lib", "empty", ["gds"], lib="")
        self.bad("cell", "empty", cell="")
        for f in ("lib", "cell", "schematic_view", "layout_view"):
            self.bad(f, "white space", **{f: "a b"})
            self.bad(f, "starts with '-'", **{f: "-x"})
        self.bad("schematic_view", "empty", schematic_view="")
        self.bad("layout_view", "empty", layout_view="")
        self.good(["cdl"], layout_view="")                                 # not used by the step
        self.bad("cell", "directory", cell="..")
        self.bad("cell", "directory", cell="a/b")

    def test_lib_in_an_lpe_only_run(self):
        self.write("CDLOUT/mycell.cdl", b"x")
        self.write("STREAMOUT/mycell.gds", b"x")
        self.assertEqual(self.check(["lpe"], lib="")[0], [])
        self.bad("lib", "empty", ["lpe"], lib="", spf_file="{lib}.spf")

    def test_required_values(self):
        for f in ("mode", "corner", "temp", "cdl_file", "gds_file", "cfg_file"):
            problems, _, text = self.check(**{f: ""})
            self.assertEqual(problems, [f], text)
        self.good(res="", cap="", inc="")

    def test_control_characters_and_dash(self):
        for f in ("mode", "corner", "inc", "cdl_file", "spf_file"):
            self.bad(f, "line break or control", **{f: "a\nb"})
            if f != "spf_file":                                          # not on the command line
                self.bad(f, "starts with '-'", **{f: "-ab"})
        self.bad("xcalibre", "line break or control", xcalibre="x\ny")
        self.bad("workdir", "line break or control", workdir=self.d + "\x07")
        self.good(mode="-5")                                               # a number

    def test_numbers(self):
        for f in ("res", "cap", "temp"):
            for v in ("10k", "nan", "inf", "1e999", "1_0", " 1", "x"):
                self.bad(f, "not a finite number", **{f: v})
            for v in ("0", "1e-15", ".5", "5.", "+3E2"):
                self.good(**{f: v})
        self.bad("res", "below 0", res="-1")
        self.bad("cap", "below 0", cap="-1e-15")
        self.good(temp="-40")

    def test_work_directory_and_steps(self):
        self.bad("workdir", "does not exist", workdir=self.path("none"))
        self.bad("workdir", "does not exist", workdir=self.write("file", b""))
        self.bad("steps", "no step", [])
        self.bad("steps", "no step", steps={"cdl": False, "gds": False, "lpe": False})
        with self.assertRaises(E.ExtractError):
            E.validate(self.ex, ["cdl", "drc"])

    def test_lpe_without_its_inputs(self):
        self.bad("cdl_file", "step cdl is not selected", ["gds", "lpe"])
        self.bad("gds_file", "step gds is not selected", ["cdl", "lpe"])
        path = self.write("CDLOUT/mycell.cdl", b"x")
        os.utime(path, (0, 86400 * 365))
        self.warned("cdl_file", "existing file %s of 197" % path, ["gds", "lpe"])
        self.good(["cdl", "gds", "lpe"])

    def test_quotes(self):
        self.bad("xcalibre", "quotes", xcalibre="xcalibre 'a")
        self.bad("xcalibre", "empty", xcalibre=" ")
        self.bad("extra_args:gds", "quotes", extra_args={"gds": '"'})
        self.good(["cdl"], extra_args={"gds": '"'})
        self.good(extra_args={"cdl": "-a 'b c'"})

    def test_command_not_found(self):
        self.bad("xcalibre", "'no-such-xcalibre' is not found on PATH (an alias", xcalibre="no-such-xcalibre -q")
        self.install("my-xcalibre")
        self.good(xcalibre="my-xcalibre -q")
        self.good(xcalibre="./bin/my-xcalibre")                            # seen from the work directory
        self.good(xcalibre="'%s'" % self.path("bin", "my-xcalibre"))
        self.write("bin/plain", b"")
        for word in ("bin/plain", "./bin", "./none"):
            self.bad("xcalibre", "%r is not an executable file (an alias" % word, xcalibre=word)
        self.bad("workdir", "does not exist", workdir=self.path("none"), xcalibre="no-such-xcalibre")

    def test_placeholders(self):
        for f in ("cdl_file", "gds_file", "cfg_file", "spf_file"):
            self.bad(f, "unknown placeholder '{nam}'", **{f: "{nam}.x"})
            self.bad(f, "stray brace", **{f: "x}.x"})
        self.good(cfg_file="{lib}_{cell}.cfg")

    def test_same_file(self):
        self.bad("gds_file", "same file", cdl_file="x/{cell}", gds_file="./x/y/../mycell")
        self.bad("gds_file", "same file", ["cdl"], cdl_file="x", gds_file="x")
        self.bad("cfg_file", "same file", cfg_file="./CDLOUT/mycell.cdl")

    def test_cfg_rules(self):
        def cfg(*pairs):
            return [list(p) for p in pairs + (("POWER_EXTRACT", "YES"),)]        # else the table is not used
        for pair in (("1A", "x"), ("A B", "x"), ("", "x"), ("A\n", "x"), ("A", ""), ("A", " "), ("A", " x"),
                     ("A", "x "), ("A", "x\ny"), ("SHORT_PINS", "yes"), ("NUM_CORES", "0"), ("NUM_CORES", "1.5"),
                     ("NUM_CORES", "-1"), ("NUM_CORES", "\u0663"), ("NETLIST_PRECISION", "0"),
                     ("EXTRA_GEOMETRY_INFO", "")):
            self.bad("cfg:1", "cfg: ", cfg=cfg(("NETLIST_FORMAT", "SPF"), pair))
        self.good(cfg=cfg(("SHORT_PINS", "YES"), ("NUM_CORES", "1"), ("NETLIST_PRECISION", "12"),
                          ("EXTRA_GEOMETRY_INFO", "RES")))
        self.bad("cfg", "SHORT_PINS is given 2 times (rows 1, 3)",
                 cfg=cfg(("SHORT_PINS", "NO"), ("REDUCTION", "NO"), ("SHORT_PINS", "NO")))
        self.warned("cfg:1", "X_NEW is not in the registry: unchecked", cfg=cfg(("REDUCTION", "NO"), ("X_NEW", "1")))
        self.warned("cfg:0", "NETLIST_FORMAT is SPEF, not SPF", cfg=cfg(("NETLIST_FORMAT", "SPEF")))
        self.ex.cfg = []                                                  # --write-cfg
        self.assertIn("no key is set", str(E.validate_cfg(self.ex)[1][-1]))
        self.good(["cdl", "gds"], cfg=cfg(("A", "")))                     # not used by the steps

    def test_other_warnings(self):
        self.warned("cdl_file", "white space", cdl_file="a b.cdl")
        self.warned("gds_file", "not expanded", gds_file="$OUT.gds")
        self.warned("xcalibre", "not expanded", xcalibre=FAKE_CMD + " ~/x")
        self.warned("spf_file", "Power SPF file (spf_file, --spf PATTERN) is not set", spf_file="")


class CfgOwnership(WorkDir):
    def test_absent_same_owned(self):
        self.assertEqual(E.cfg_state(self.ex), "absent")
        path = E.write_cfg(self.ex)
        self.assertEqual(path, self.path("emir.cfg"))
        self.assertEqual(E.cfg_state(self.ex), "same")
        os.utime(path, (1, 1))
        E.write_cfg(self.ex)
        self.assertEqual(os.stat(path).st_mtime, 1)                       # left alone
        self.ex.cfg[0][1] = "8"
        self.assertEqual(E.cfg_state(self.ex), "owned")
        E.write_cfg(self.ex)
        self.assertTrue(self.read("emir.cfg").startswith(b"NUM_CORES: 8\n"))
        self.assertEqual(E.cfg_state(self.ex), "same")

    def test_foreign(self):
        self.write("emir.cfg", b"NUM_CORES: 4\n")
        self.assertEqual(E.cfg_state(self.ex), "foreign")
        with self.assertRaisesRegex(E.CfgForeignError, "emir.cfg"):
            E.write_cfg(self.ex)
        self.assertEqual(self.read("emir.cfg"), b"NUM_CORES: 4\n")
        self.assertEqual(self.ex.cfg_written_sha256, "")
        E.write_cfg(self.ex, force=True)
        self.assertEqual(E.cfg_state(self.ex), "same")
        self.ex.cfg[0][1] = "8"
        self.write("emir.cfg", self.read("emir.cfg") + b"\n")             # edited after the tool wrote it
        self.assertEqual(E.cfg_state(self.ex), "foreign")

    def test_hand_made_file_with_the_same_text(self):
        with open(GOLDEN, "rb") as fh:
            self.write("emir.cfg", fh.read())
        self.assertEqual(E.cfg_state(self.ex), "same")
        E.write_cfg(self.ex)

    def test_refused_setups(self):
        self.ex.cfg = [["A", ""]]
        with self.assertRaises(E.ExtractError):
            E.write_cfg(self.ex)
        self.ex.cfg, self.ex.workdir = [["A", "1"]], self.path("gone")
        with self.assertRaises(E.ExtractError):
            E.write_cfg(self.ex)
        self.assertEqual(sorted(os.listdir(self.d)), sorted(OUT_FOLDERS))


if __name__ == "__main__":
    unittest.main()
