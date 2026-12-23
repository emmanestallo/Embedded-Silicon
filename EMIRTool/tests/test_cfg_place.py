"""The config file of the extraction is the engineer's: it lies at the top of the work area, the tool looks for it
there, passes the text of the field as typed and never writes it (engineer's decisions of 2026-12-23 and 2026-12-24).
That `-cfg emir.cfg`, typed in the verification folder, takes the file at the top is the engineer's statement; the stub
models it with FAKE_XCALIBRE_CFG_DIR."""
import hashlib
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import CFG, OUT_FOLDERS  # noqa: E402
from test_layout import SPF, Area  # noqa: E402

from emirtool import extract as E  # noqa: E402
from emirtool import prep as P  # noqa: E402
from emirtool.setup import COPY_SUFFIX, Setup, SetupError  # noqa: E402

THREE = ["cdl", "gds", "lpe"]
PLAIN = SPF.replace(".pwr.spf", ".spf")
OLD = b"NUM_CORES: 4\nTARGET_PWRA: YES\n"                      # what an older version left in the verification folder


class Base(Area):
    """The engineer's layout with the box on; only the extraction is selected."""

    def setUp(self):
        super(Base, self).setUp()
        self.ex, self.top = self.s.extraction, os.path.join(self.area, "emir.cfg")
        for step in P.INTERNAL + ("vec",):
            P.set_step(self.s, step, False)

    def issues(self, steps=THREE):
        """(problems, warnings) of the field Config file, without the one on the blank in the test directory."""
        return tuple([i.text for i in found if i.field == "cfg_file" and "holds white space" not in i.text]
                     for found in P.validate(self.s, steps))

    def identity(self, path):
        st = os.stat(path)
        with open(path, "rb") as fh:
            return fh.read(), st.st_mtime_ns, st.st_ino, st.st_mode

    def cfg_files(self):
        return [f for f in self.files() if f.endswith("emir.cfg")]


class AtTheTop(Base):
    def test_whole_extraction(self):
        """No problem, no warning, no question; the file is passed as typed and is the same file afterwards."""
        os.utime(self.top, (10 ** 9, 10 ** 9))
        before = self.identity(self.top)
        self.assertEqual(self.issues(), ([], []))
        self.assertEqual((P.validate(self.s, THREE)[0], P.confirmations(self.s, THREE)), ([], []))
        self.s.save()
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertFalse([x for x in out if x.startswith("needs ") or "cfg_file" in x], out)
        calls = self.trace()
        self.assertEqual([(c["step"], c["cwd"]) for c in calls], [(s, self.verif) for s in THREE])
        self.assertEqual(["-cfg" in c["argv"] for c in calls], [False, False, True])
        self.assertEqual((calls[2]["argv"][-2:], calls[2]["cfg"].encode()), (["-cfg", "emir.cfg"], CFG))
        self.assertEqual(self.identity(self.top), before)
        self.assertEqual(self.cfg_files(), ["emir.cfg"])
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertEqual((self.identity(self.top), self.cfg_files()), (before, ["emir.cfg"]))
        record = json.loads(self.read("workareas/me/emirtool_runs/prep/mycell/run.json"))
        self.assertEqual(record["cfg"], {"path": self.top, "sha256": hashlib.sha256(CFG).hexdigest()})

    @unittest.skipIf(os.geteuid() == 0, "root may write everything")
    def test_read_only_file(self):
        os.chmod(self.top, 0o444)
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertEqual(self.read("workareas/me/emir.cfg"), CFG)

    def test_no_file(self):
        """A problem with the full path; nothing is started and nothing is made."""
        os.unlink(self.top)
        self.s.save()
        before = self.files() + self.dirs(self.area)
        (text,), warnings = self.issues()
        self.assertEqual(warnings, [])
        self.assertTrue(text.startswith(
            "cfg_file: the config file %s does not exist. EMIRTool does not write this file and expects it at the top "
            "of the work area" % self.top), text)
        for args in ([], ["--force"], ["--force", "--overwrite"]):
            rc, out = self.emir_py("--prep", *args)
            self.assertEqual((rc, out[-1]), (1, "PREP FAIL: not started, 1 problem(s)"))
            self.assertIn("problem: " + text, out)
        with self.assertRaisesRegex(E.ExtractError, "does not exist"):
            P.build_run(self.s, THREE)
        self.assertEqual((self.trace(), self.files() + self.dirs(self.area)), ([], before))
        self.assertEqual(self.issues(["cdl", "gds"]), ([], []))           # only the extraction needs it

    def test_what_is_no_file(self):
        os.unlink(self.top)
        os.mkdir(self.top)
        self.assertIn("%s is a folder. EMIRTool" % self.top, self.issues()[0][0])
        os.rmdir(self.top)
        os.symlink(os.path.join(self.area, "gone"), self.top)
        self.assertIn("%s does not exist" % self.top, self.issues()[0][0])
        os.unlink(self.top)
        os.mkfifo(self.top)                                   # opening it would block
        self.assertIn("%s is no regular file" % self.top, self.issues()[0][0])
        os.unlink(self.top)
        self.put("real.cfg", CFG)
        os.symlink("real.cfg", self.top)
        self.assertEqual((self.issues(), self.go(THREE)), (([], []), "PREP PASS: 3 of 3 steps ok"))

    @unittest.skipIf(os.geteuid() == 0, "root may read everything")
    def test_unreadable_file(self):
        os.chmod(self.top, 0)
        (text,), _ = self.issues()
        self.assertIn("%s cannot be read (no permission). EMIRTool does not write this file" % self.top, text)
        self.s.save()
        self.assertEqual((self.emir_py("--prep")[0], self.trace()), (1, []))

    def test_switch_off(self):
        """No -cfg, a missing file is no problem, the SPF file is expected, nothing is recorded."""
        os.unlink(self.top)
        self.put("verification/emir.cfg", OLD)
        self.ex.target_pwra = False
        self.assertEqual(self.issues(), ([], []))
        self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok")
        self.assertFalse([c for c in self.trace() if "-cfg" in c["argv"]])
        self.assertIn("verification/" + PLAIN, self.files())
        self.assertNotIn("lpe.cfg", [c.name for c in self.results[-1].checks])
        self.assertIsNone(json.loads(self.read("workareas/me/emirtool_runs/prep/mycell/run.json"))["cfg"])

    def test_changed_during_the_step(self):
        os.environ["FAKE_XCALIBRE"] = "edit-cfg"
        old, new = (hashlib.sha256(x).hexdigest()[:12] for x in (CFG, CFG + b"EDITED: YES\n"))
        self.assertIn("PREP FAIL: lpe failed: lpe.cfg got %s expected %s, the SHA-256 at the start of the step" % (
            new, old), self.go(THREE))
        self.assertEqual(self.read("workareas/me/emir.cfg"), CFG + b"EDITED: YES\n")


class SecondFile(Base):
    def test_in_the_verification_folder(self):
        """One warning with both paths; the run is not held up and both files stay as they are."""
        other = self.put("verification/emir.cfg", OLD)
        before = [self.identity(p) for p in (self.top, other)]
        problems, (text,) = self.issues()
        self.assertEqual(problems, [])
        for part in ("another file of this name exists: %s, beside the expected %s. " % (other, self.top),
                     "xcalibre is started in the verification folder; which of the two it reads is not known. ",
                     "EMIRTool up to version 0.13.0 wrote its own config file there: remove or rename it if it is not "
                     "wanted"):
            self.assertIn(part, text)
        self.s.save()
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertEqual(out.count("warning: " + text), 1)
        self.assertEqual([self.identity(p) for p in (self.top, other)], before)

    def test_only_the_second_file(self):
        """The case after the update from 0.13.0: the file at the top is missing, the old one lies below."""
        self.put("verification/emir.cfg", OLD)
        os.unlink(self.top)
        problems, warnings = self.issues()
        self.assertEqual((len(problems), len(warnings)), (1, 1))

    def test_one_file_by_two_names(self):
        self.ex.verif_dir = "."
        self.assertEqual(self.issues(), ([], []))
        self.ex.verif_dir = "verification"
        os.symlink(self.top, os.path.join(self.verif, "emir.cfg"))
        self.assertEqual(self.issues(), ([], []))
        os.unlink(os.path.join(self.verif, "emir.cfg"))
        os.mkdir(os.path.join(self.verif, "emir.cfg"))                    # a folder is nothing the wrapper could read
        self.assertEqual(self.issues(), ([], []))


class Field(Base):
    def test_other_texts(self):
        """Seen from the work area; the command gets the text as typed, with {cell} and {lib} replaced."""
        away = self.write("away/my.cfg", CFG)
        self.put("cfg/emir.cfg", CFG)
        self.put("mylib_mycell.cfg", CFG)
        for text, path, given in (("cfg/emir.cfg", "cfg/emir.cfg", "cfg/emir.cfg"),
                                  ("./cfg/../emir.cfg", "emir.cfg", "./cfg/../emir.cfg"), (away, away, away),
                                  ("{lib}_{cell}.cfg", "mylib_mycell.cfg", "mylib_mycell.cfg")):
            self.ex.cfg_file = text
            self.assertEqual((E.cfg_path(self.ex), self.issues()), (os.path.join(self.area, path), ([], [])), text)
            self.assertEqual(self.go(THREE), "PREP PASS: 3 of 3 steps ok", text)
            self.assertEqual((self.trace()[-1]["argv"][-2:], self.trace()[-1]["cfg"].encode()), (["-cfg", given], CFG))
        self.assertEqual(P.base(self.s, "cfg_file"), self.area)
        for field in ("cdl_file", "gds_file", "spf_file"):
            self.assertEqual(P.base(self.s, field), self.verif)

    def test_not_seen_from_the_verification_folder(self):
        """`../emir.cfg` was the text for this layout in 0.13.0: it now leads out of the work area."""
        self.ex.cfg_file = "../emir.cfg"
        self.assertIn("the config file %s does not exist" % self.path("workareas", "emir.cfg"), self.issues()[0][0])

    def test_the_file_of_another_field(self):
        """The CDL step would write into it: a problem, also with the switch off."""
        self.ex.cdl_file = "../emir.cfg"
        for on in (True, False):
            self.ex.target_pwra = on
            self.assertIn("same file", "\n".join(p.text for p in P.validate(self.s, THREE)[0]))


class CommandLine(Base):
    def test_print(self):
        self.s.save()
        tail = "text emir.cfg; path %s%%s; not written by EMIRTool" % self.top
        for args, want in ((["--target-pwra", "yes"], "passed; " + tail % " (exists)"),
                           (["--target-pwra", "no"], "not passed, the switch is off (--target-pwra no); " + tail % "")):
            rc, out = self.emir_py("--print", *args)
            self.assertEqual((rc, [x for x in out if x.startswith("config file")]), (0, ["config file: " + want]))
            self.assertEqual([x.endswith(" -cfg emir.cfg") for x in out if x.startswith("lpe (in ")], ["yes" in args])
            self.assertNotIn("TARGET_PWRA: YES", out)                     # the text of the file is not shown
        os.unlink(self.top)
        rc, out = self.emir_py("--print")
        self.assertEqual(rc, 1)
        self.assertIn("config file: passed; " + tail % " (does not exist: EMIRTool does not write it)", out)
        self.ex.cfg_file = ""
        self.s.save()
        self.assertIn("config file: passed; text empty; path none, cfg_file is empty; not written by EMIRTool",
                      "\n".join(self.emir_py("--print")[1]))

    def test_removed_option(self):
        self.s.save()
        before = self.files()
        for args in (["--write-cfg"], ["--write-cfg", "--force"]):
            self.assertEqual(self.emir_py(*args), (2, []))
        self.assertEqual(self.files(), before)

    def test_the_setup_file_is_only_read(self):
        self.s.save()
        before = self.identity(self.s.path)
        self.assertEqual(self.emir_py("--prep")[0], 0)
        self.assertEqual(self.identity(self.s.path), before)


class OldSetup(Base):
    """Setup files that held a config table: the first save keeps them beside the new file."""

    def write_old(self, version=4, text="emir.cfg", value="YES", **more):
        d = {"version": version, "extraction": dict({
            "workdir": ".", "verif_dir": "verification", "cell": "mycell", "cfg_file": text, "later": 1,
            "cfg": [["TARGET_PWRA", value], ["POWER_EXTRACT", value], ["X_MINE", "7"]],
            "cfg_written_sha256": "0" * 64}, **more)}
        self.put("emirtool.json", json.dumps(d).encode())
        return self.read("workareas/me/emirtool.json")

    def copy(self):
        path = "workareas/me/emirtool.json" + COPY_SUFFIX
        return self.read(path) if os.path.lexists(self.path(path)) else None

    def test_versions(self):
        for version, on in ((1, False), (2, False), (3, True), (4, True)):
            old = self.write_old(version, "../x/{cell}.cfg")
            s = Setup.load(self.s.path)
            self.assertEqual((s.extraction.target_pwra, s.extraction.cfg_file), (on, "../x/{cell}.cfg"), version)
            note, = s.notes
            self.assertIn("the config table was removed in version 0.14.0", note)
            self.assertIn("is on" if on else "is off", note)
            self.assertTrue(note.endswith("The first save keeps this file with its table as "
                                          "emirtool.json.before-0.14.0"))
            self.assertIsNone(self.copy())                                # loading writes nothing
            s.save()
            self.assertEqual(self.copy(), old)
            d = json.loads(self.read("workareas/me/emirtool.json"))
            self.assertEqual((d["version"], d["extraction"]["target_pwra"], d["extraction"]["cfg_file"],
                              d["extraction"]["later"]), (5, on, "../x/{cell}.cfg", 1))
            self.assertFalse(set(d["extraction"]) & {"cfg", "cfg_written_sha256"})
            os.unlink(self.s.path + COPY_SUFFIX)

    def test_the_copy_is_made_once(self):
        old = self.write_old()
        os.chmod(self.s.path, 0o640)
        s = Setup.load(self.s.path)
        for cell in ("one", "two"):
            s.extraction.cell = cell
            s.save()
        self.assertEqual((self.copy(), os.stat(self.s.path + COPY_SUFFIX).st_mode & 0o777), (old, 0o640))
        self.write_old(value="NO")                                        # an old file again: the first copy stays
        s = Setup.load(self.s.path)
        self.assertTrue(s.notes[0].endswith("emirtool.json.before-0.14.0 exists already: it stays, and no copy of this "
                                            "file is made"), s.notes)
        s.save()
        self.assertEqual((self.copy(), Setup.load(self.s.path).extraction.target_pwra), (old, False))

    def test_no_table_no_copy(self):
        self.write_old(cfg=None)
        s = Setup.load(self.s.path)
        self.assertNotIn(COPY_SUFFIX, s.notes[0])
        s.save()
        self.s.save()                                                     # a file of version 5
        self.assertIsNone(self.copy())
        self.put("emirtool.json", b"no JSON")
        self.s.save()
        self.assertIsNone(self.copy())

    def test_another_name(self):
        """Save under another name: the old file is not replaced, so no copy is needed."""
        old = self.write_old()
        Setup.load(self.s.path).save(os.path.join(self.area, "new.json"))
        self.assertEqual((self.read("workareas/me/emirtool.json"), self.copy()), (old, None))

    @unittest.skipIf(os.geteuid() == 0, "root may write everything")
    def test_copy_that_cannot_be_made(self):
        old = self.write_old()
        s = Setup.load(self.s.path)
        os.chmod(self.area, 0o555)
        self.addCleanup(os.chmod, self.area, 0o755)
        with self.assertRaisesRegex(SetupError, "its former content cannot be kept as emirtool.json.before-0.14.0: .*"
                                                "Permission denied"):
            s.save()
        os.chmod(self.area, 0o755)
        self.assertEqual((self.read("workareas/me/emirtool.json"), self.copy()), (old, None))

    def test_a_broken_copy_is_not_left(self):
        """A full disk in the middle of the copy: the save fails, the old file stays, no part of a copy is left."""
        old = self.write_old()
        s = Setup.load(self.s.path)
        with mock.patch("emirtool.setup.os.fsync", side_effect=OSError(28, "No space left on device")):
            with self.assertRaisesRegex(SetupError, "cannot be kept as .*No space left"):
                s.save()
        self.assertEqual((self.read("workareas/me/emirtool.json"), self.copy()), (old, None))

    def test_version_5(self):
        self.ex.cfg_file = "a b.cfg"
        self.s.save()
        first = self.read("workareas/me/emirtool.json")
        s = Setup.load(self.s.path)
        self.assertEqual((s.notes, s.extraction), ([], self.ex))
        s.save()
        self.assertEqual((self.read("workareas/me/emirtool.json"), self.copy()), (first, None))
        d = json.loads(first)
        d["version"] = 6
        self.put("emirtool.json", json.dumps(d).encode())
        with self.assertRaisesRegex(SetupError, r"version 6 is not supported \(this tool reads up to 5\)"):
            Setup.load(self.s.path)

    def test_the_way_from_0_13_0(self):
        """Table on, no file at the top, the file of the old version in the verification folder: the run is refused with
        both named, until the engineer puts the file at the top."""
        self.write_old(lib="mylib", xcalibre=self.ex.xcalibre)
        self.put("verification/emir.cfg", OLD)
        os.unlink(self.top)
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, out[-1], self.trace()), (1, "PREP FAIL: not started, 1 problem(s)", []))
        self.assertEqual([x.split(":")[0] for x in out if "emir.cfg" in x and x.startswith(("problem", "warning"))],
                         ["warning", "problem"])
        os.rename(os.path.join(self.verif, "emir.cfg"), self.top)
        rc, out = self.emir_py("--prep")
        self.assertEqual((rc, out[-1]), (0, "PREP PASS: 3 of 3 steps ok"), out)
        self.assertEqual(self.dirs(), sorted(list(OUT_FOLDERS) + ["LPE_RUNS", "LPE_RUNS/mycell_20261223"]))


del Area                                                      # its own tests run in test_layout.py

if __name__ == "__main__":
    unittest.main()
