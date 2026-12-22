"""Setup model and JSON file."""
import json
import os
import unittest

from common import WorkDir

from emirtool.setup import Extraction, Setup, SetupError, atomic_write_text, default_setup_path


class SetupFile(WorkDir):
    def test_round_trip(self):
        s = Setup(self.ex)
        self.ex.res, self.ex.inc, self.ex.temp = "", "", "-40"
        self.ex.steps["gds"] = False
        self.ex.extra_args["lpe"] = "-x 'a b'"
        self.ex.cfg = [["B", "x y"], ["A", "\u00b5"]]
        self.ex.cfg_written_sha256 = "ab" * 32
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
        self.assertEqual((ex.xcalibre, ex.lib, ex.cell, ex.lpe_output), ("xcalibre", "", "", ""))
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
        for text in (b"{", b"", b"[1]", b"\xff\xfe", b'{"version": 2}', b'{"version": "1"}', b'{"extraction": 3}',
                     b'{"extraction": {"cell": ["a"]}}', b'{"extraction": {"res": true}}',
                     b'{"extraction": {"steps": {"cdl": "yes"}}}', b'{"extraction": {"steps": {"drc": true}}}',
                     b'{"extraction": {"extra_args": "x"}}', b'{"extraction": {"cfg": {"A": "1"}}}',
                     b'{"extraction": {"cfg": [["A"]]}}'):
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
