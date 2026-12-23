"""Setup model and JSON file."""
import json
import os
import unittest

from common import WorkDir

from emirtool import extract as E
from emirtool.setup import Extraction, Setup, SetupError, atomic_write_text, default_setup_path


class SetupFile(WorkDir):
    def test_round_trip(self):
        s = Setup(self.ex)
        self.ex.res, self.ex.inc, self.ex.temp = "", "", "-40"
        self.ex.steps["gds"] = False
        self.ex.extra_args["lpe"] = "-x 'a b'"
        self.ex.cfg_file = "\u00b5/x y.cfg"
        path = s.save(self.path("sub", "my.emirtool.json"))
        self.assertEqual(s.path, path)
        back = Setup.load(path)
        self.assertEqual(back.extraction, self.ex)
        self.assertEqual(back.path, path)
        first = self.read("sub/my.emirtool.json")
        back.save()
        self.assertEqual(self.read("sub/my.emirtool.json"), first)
        self.assertEqual(os.listdir(self.path("sub")), ["my.emirtool.json"])           # no temporary file left

    def test_defaults(self):
        ex = Setup.new(self.path("emirtool.json")).extraction
        self.assertEqual(ex.workdir, self.d)
        new = Setup.new(self.path("emirtool.json"))
        self.assertEqual((ex.verif_dir, ex.lib_dir, new.run.rundir), ("verification", "versic_libs",
                                                                         "emir_runs/{cell}"))
        self.assertEqual((ex.xcalibre, ex.lib, ex.cell, ex.spf_file),
                         ("xcalibre", "", "", "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf"))
        self.assertEqual((ex.cdl_file, ex.gds_file, ex.cfg_file),
                         ("./CDLOUT/{cell}.cdl", "./STREAMOUT/{cell}.gds", "emir.cfg"))
        self.assertEqual((ex.res, ex.cap, ex.corner, ex.temp, ex.inc, ex.mode),
                         ("10", "10e-15", "rcbest", "125", "lvs_vconn", "ronly"))
        self.assertEqual(ex.steps, {"cdl": True, "gds": True, "lpe": True})
        self.assertEqual(default_setup_path(self.d), self.path("emirtool.json"))
        self.assertTrue(os.path.isabs(Extraction().workdir))

    def test_unknown_keys_are_kept(self):
        self.write("emirtool.json", json.dumps({
            "pwra": {"nets": ["VDD"]}, "version": 1,
            "extraction": {"cell": "c1", "temp": 125, "later": [1]}, "note": "x"}).encode())
        s = Setup.load(self.path("emirtool.json"))
        self.assertEqual((s.extraction.cell, s.extraction.temp), ("c1", "125"))
        s.extraction.cell = "c2"
        s.save()
        d = json.loads(self.read("emirtool.json"))
        self.assertEqual((d["pwra"], d["note"], d["extraction"]["later"]), ({"nets": ["VDD"]}, "x", [1]))
        self.assertEqual(d["extraction"]["cell"], "c2")

    def test_file_of_version_0_1_0(self):
        """Loads unchanged, gives the same commands except -cfg; lpe_output becomes spf_file, new sections get their
        defaults."""
        old = {"version": 1, "extraction": {
            "workdir": ".", "xcalibre": "xcalibre", "lib": "mylib", "cell": "mycell", "schematic_view": "schematic",
            "layout_view": "layout", "cdl_file": "./CDLOUT/{cell}.cdl", "gds_file": "./STREAMOUT/{cell}.gds",
            "mode": "ronly", "res": "10", "cap": "10e-15", "corner": "rcbest", "temp": "125", "inc": "lvs_vconn",
            "cfg_file": "emir.cfg", "lpe_output": "spf/{cell}*.spf", "extra_args": {"cdl": "-q", "gds": "", "lpe": ""},
            "steps": {"cdl": True, "gds": True, "lpe": True}, "cfg": [["NUM_CORES", "8"]],
            "cfg_written_sha256": "ab" * 32}}
        self.write("emirtool.json", json.dumps(old).encode())
        s = Setup.load(self.path("emirtool.json"))
        self.assertEqual([E.command_line(E.step_command(s.extraction, x)) for x in ("cdl", "gds", "lpe")], [
            "xcalibre -cdl -lib mylib -cell mycell -view schematic -s ./CDLOUT/mycell.cdl -q",
            "xcalibre -gds -lib mylib -cell mycell -view layout -l ./STREAMOUT/mycell.gds",
            "xcalibre -lpe -cell mycell -mode ronly -s ./CDLOUT/mycell.cdl -l ./STREAMOUT/mycell.gds -res 10 "
            "-cap 10e-15 -corner rcbest -temp 125 -inc lvs_vconn"])                # no -cfg since 0.8.0
        self.assertEqual((s.extraction.spf_file, s.extraction.target_pwra), ("spf/{cell}*.spf", False))
        new = Setup.new(self.path("x.json"))
        self.assertEqual((s.extraction.verif_dir, s.run.rundir), (".", "."))
        new.run.rundir = "."
        self.assertEqual((s.subckt, s.sig, s.vec, s.run), (new.subckt, new.sig, new.vec, new.run))
        s.save()
        d = json.loads(self.read("emirtool.json"))["extraction"]
        self.assertNotIn("lpe_output", d)
        for key in set(old["extraction"]) - {"lpe_output", "cfg", "cfg_written_sha256"}:
            self.assertEqual(d[key], old["extraction"][key])
        self.assertFalse(set(d) & {"cfg", "cfg_written_sha256"})
        old["extraction"]["lpe_output"] = ""                              # its default: the new default applies
        self.write("emirtool.json", json.dumps(old).encode())
        self.assertEqual(Setup.load(self.path("emirtool.json")).extraction.spf_file,
                         "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf")

    def test_former_default_of_the_spf_file(self):
        """It was a guess: replaced at load, with one note; every other value is kept."""
        new = "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf"
        for key, value, want, notes in (("spf_file", "{cell}.pwr.spf", new, 1),
                                        ("lpe_output", "{cell}.pwr.spf", new, 1),
                                        ("spf_file", "{cell}.spf", "{cell}.spf", 0), ("spf_file", "", "", 0),
                                        ("spf_file", None, new, 0), ("spf_file", new, new, 0)):
            for version in (1, 2):
                self.write("emirtool.json", json.dumps({"version": version, "extraction": {key: value}}).encode())
                s = Setup.load(self.path("emirtool.json"))
                self.assertEqual((s.extraction.spf_file, len(s.notes)), (want, notes + 1), (key, value, version))
        self.write("emirtool.json", b'{"version": 2, "extraction": {"spf_file": "{cell}.pwr.spf"}}')
        s = Setup.load(self.path("emirtool.json"))
        self.assertEqual(s.notes[:1], ["setup %s: spf_file was the former default {cell}.pwr.spf, a guess, and is now "
                                       "LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf" % s.path])
        s.save()
        self.assertEqual(Setup.load(s.path).notes, [])

    def test_sections(self):
        s = Setup(self.ex, self.path("emirtool.json"))
        s.vec.selected, s.sig.scope, s.subckt.instance = True, "tb.u1", "XTOP"
        s.run.windows, s.run.supplies = [["1n", "2n"]], [["VDD", "0.9", True]]
        s.run.rundir, s.run.header = "sim", "a\nb"
        s.save()
        d = json.loads(self.read("emirtool.json"))
        self.assertEqual((d["run"]["rundir"], d["run"]["windows"]), ("sim", [["1n", "2n"]]))
        self.assertEqual(Setup.load(s.path).run, s.run)
        d["run"]["later"], d["sig"]["vih"] = 5, 0.9
        self.write("emirtool.json", json.dumps(d).encode())
        back = Setup.load(s.path)
        self.assertEqual((back.sig.vih, back.vec, back.subckt), ("0.9", s.vec, s.subckt))
        back.save()
        self.assertEqual(json.loads(self.read("emirtool.json"))["run"]["later"], 5)
        back.apply({"cell": "c9", "run.mode": "emir"})
        self.assertEqual((back.extraction.cell, back.run.mode), ("c9", "emir"))
        with self.assertRaises(SetupError):
            back.apply({"run.nope": "1"})

    def test_libraries_folder(self):
        self.ex.lib_dir = "other/libs"
        path = Setup(self.ex).save(self.path("emirtool.json"))
        self.assertEqual(json.loads(self.read("emirtool.json"))["extraction"]["lib_dir"], "other/libs")
        self.assertEqual(Setup.load(path).extraction.lib_dir, "other/libs")
        for version in (1, 2):                                             # written before 0.5.0
            self.write("emirtool.json", json.dumps({"version": version, "extraction": {"cell": "c"}}).encode())
            self.assertEqual(Setup.load(path).extraction.lib_dir, "versic_libs")

    def test_section_of_the_removed_step(self):
        """`config` of 0.2.0 to 0.3.4 is dropped, whatever it holds, and named once when the step was selected."""
        path = self.path("emirtool.json")
        for version in (1, 2):
            for section, notes in (({"selected": True, "tech": "mynode", "cdslib": "../cds.lib", "later": 1}, 1),
                                   ({"selected": False, "tech": "mynode"}, 0), ({}, 0), (None, 0), ("x", 0)):
                self.write("emirtool.json", json.dumps({
                    "version": version, "extraction": {"cell": "c1"}, "config": section, "note": "x",
                    "subckt": {"selected": True}}).encode())
                s = Setup.load(path)
                self.assertEqual((s.extraction.cell, s.subckt.selected, s.extra), ("c1", True, {"note": "x"}))
                self.assertEqual(s.notes[:-1], ["setup %s: the step config was removed in version 0.4.0: the "
                                                "verification folder is expected to exist" % path] * notes)
                s.save()
                d = json.loads(self.read("emirtool.json"))
                self.assertEqual((d["version"], "config" in d, "notes" in d, d["note"]), (5, False, False, "x"))
                self.assertEqual(Setup.load(path).notes, [])

    def test_save_makes_no_folder_in_the_verification_folder(self):
        s = Setup(Extraction(workdir=self.d))
        with self.assertRaisesRegex(SetupError, "makes no folder in the verification folder"):
            s.save(self.path("verification", "a", "x.json"))
        self.assertFalse(os.path.exists(self.path("verification")))
        os.mkdir(self.path("verification"))
        s.save(self.path("verification", "x.json"))
        s.save(self.path("other", "x.json"))
        with self.assertRaises(OSError):
            atomic_write_text(self.path("verification", "a", "x"), "x", make_dir=False)
        self.assertEqual(os.listdir(self.path("verification")), ["x.json"])

    def test_work_directory(self):
        for wd, stored in ((self.d, "."), (self.path("a", "b c"), "a/b c"),
                           (os.path.dirname(self.d), os.path.dirname(self.d)), (self.d + "x", self.d + "x")):
            s = Setup(Extraction(workdir=wd))
            s.save(self.path("emirtool.json"))
            self.assertEqual(json.loads(self.read("emirtool.json"))["extraction"]["workdir"], stored)
            self.assertEqual(Setup.load(self.path("emirtool.json")).extraction.workdir, wd)
        self.write("emirtool.json", b"{}")
        self.assertEqual(Setup.load(self.path("emirtool.json")).extraction.workdir, self.d)

    def test_corrupt_files(self):
        path = self.path("bad.json")
        with self.assertRaisesRegex(SetupError, "bad.json"):
            Setup.load(path)                                                           # missing
        for text in (b"{", b"", b"[1]", b"\xff\xfe", b'{"version": 6}', b'{"version": "1"}', b'{"extraction": 3}',
                     b'{"extraction": {"cell": ["a"]}}', b'{"extraction": {"res": true}}',
                     b'{"extraction": {"steps": {"cdl": "yes"}}}', b'{"extraction": {"steps": {"drc": true}}}',
                     b'{"extraction": {"extra_args": "x"}}', b'{"extraction": {"cfg": {"A": "1"}}}',
                     b'{"extraction": {"cfg": [["A"]]}}', b'{"version": 4, "extraction": {"cfg": [["A", true]]}}',
                     b'{"version": 5, "extraction": {"target_pwra": "yes"}}', b'{"run": 1}',
                     b'{"run": {"use_vec": "yes"}}', b'{"run": {"windows": [["1n"]]}}', b'{"run": {"windows": "x"}}',
                     b'{"run": {"supplies": [["VDD", "1", "on"]]}}', b'{"sig": {"vih": []}}'):
            self.write("bad.json", text)
            with self.assertRaisesRegex(SetupError, "bad.json", msg=text):
                Setup.load(path)
        with self.assertRaises(SetupError):
            Setup().save()
        with self.assertRaisesRegex(SetupError, "cannot write"):
            Setup().save(self.path("bad.json", "x.json"))

    def test_atomic_write_permissions(self):
        path = self.path("f.txt")
        old = os.umask(0o027)
        try:
            atomic_write_text(path, "a\n")
        finally:
            os.umask(old)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)            # as any new file, not 0600
        os.chmod(path, 0o664)
        atomic_write_text(path, "b\n")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o664)
        self.assertEqual(self.read("f.txt"), b"b\n")


if __name__ == "__main__":
    unittest.main()
