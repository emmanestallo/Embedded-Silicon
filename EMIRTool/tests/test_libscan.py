"""The libraries folder: scanner and the warnings of the selection. Synthetic folder trees only."""
import os
import time
import unittest
from unittest import mock

from common import FlowDir, WorkDir

from emirtool import libscan as S
from emirtool import prep as P
from emirtool.setup import Extraction


class Scanner(WorkDir):
    def test_order(self):
        names = ["c10", "c2", "C1", "b", "B", "a_2b", "a_2", "a_10", "2x", "10x"]
        with mock.patch.object(S.os, "scandir") as scan:               # some file systems have no names in both cases
            entries = [mock.Mock(is_dir=lambda: True) for _ in names]
            for e, name in zip(entries, names):
                e.name = name
            want = ("2x", "10x", "a_2", "a_2b", "a_10", "B", "b", "C1", "c2", "c10")
            for order in (entries, entries[::-1]):
                scan.return_value.__enter__.return_value = iter(order)
                self.assertEqual(S.listing("x").names, want)

    def test_only_folders(self):
        top = self.libs({"mylib": {"mycell": "schematic"}, ".hidden": {}, "a#0ab": {}})
        for name in ("cdsinfo.tag", "data.dm", ".oalib"):
            self.write("versic_libs/" + name, b"x")
        elsewhere = self.libs({"linked": {"c": ""}}, "elsewhere")
        os.symlink(os.path.join(elsewhere, "linked"), os.path.join(top, "linked"))
        os.symlink(os.path.join(elsewhere, "gone"), os.path.join(top, "broken"))
        os.symlink("circle", os.path.join(top, "circle"))
        found = S.listing(top)
        self.assertEqual((found.names, found.why, found.path), (("linked", "mylib"), "", top))
        self.ex.lib = "linked"
        self.assertEqual(S.cells(self.ex).names, ("c",))

    def test_nothing_is_opened(self):
        self.libs({"mylib": {"mycell": "schematic"}})
        with mock.patch("builtins.open", side_effect=AssertionError), mock.patch.object(
                S.os, "scandir", side_effect=os.scandir) as scan:
            S.libraries(self.ex)
            S.cells(self.ex)
        self.assertEqual([c[0][0] for c in scan.call_args_list], [
            self.path("versic_libs"), self.path("versic_libs", "mylib")])

    def test_coded_characters(self):
        self.assertEqual([S.decode(n) for n in ("my#2dcell", "a#2Eb#2ec", "a#2", "#zz", "plain")],
                         ["my-cell", "a.b.c", "a#2", "#zz", "plain"])
        top = self.libs({"my#2dlib": {"my#2dcell": "schematic", "x-y": "", "x#2dy": ""}})
        self.ex.lib = "my-lib"
        found = S.cells(self.ex)
        self.assertEqual(found.names, ("my-cell", "x-y"))
        self.assertEqual(found.paths["my-cell"], os.path.join(top, "my#2dlib", "my#2dcell"))
        self.assertEqual(found.paths["x-y"], os.path.join(top, "my#2dlib", "x-y"))
        self.ex.lib = "my#2dlib"                                       # the name on disk is not the library name
        self.assertEqual(S.library(self.ex), "")

    def test_find_agrees_with_the_listing(self):
        top = self.libs({"a": {}, "a#2db": {}, "a-c": {}, "a#zz": {}})
        self.write("versic_libs/file", b"x")
        for name in ("a", "a-b", "a-c", "a#zz", "a#2db", "file", "none", "no-ne", "", ".", "..", "a/../a", "/"):
            self.assertEqual(S.find(top, name), S.listing(top).paths.get(name, ""), name)
        self.assertEqual(S.find("", "a"), "")

    def test_no_list(self):
        """Never an exception, always one line that says why."""
        self.assertEqual(S.libraries(self.ex).why, "folder does not exist")
        self.assertEqual(S.cells(self.ex).why, "no libraries folder")
        self.write("file", b"x")
        self.assertEqual((S.listing(self.path("file")).names, S.listing(self.path("file")).why), ((), "not a folder"))
        self.assertIn("cannot be read", S.listing(self.path("a\0b")).why)
        self.libs({"mylib": {}})
        self.assertEqual((S.cells(self.ex).names, S.cells(self.ex).why), ((), ""))
        for lib, why in (("", "no library is entered"), ("none", "library not found"), ("..", "library not found")):
            self.ex.lib = lib
            self.assertEqual(S.cells(self.ex).why, why)
        self.ex.lib_dir = " "
        self.assertEqual({S.libraries(self.ex).why, S.cells(self.ex).why}, {"no libraries folder is named"})

    def test_unreadable_folder(self):
        top = self.libs({"mylib": {"mycell": ""}})
        os.chmod(top, 0)
        self.addCleanup(os.chmod, top, 0o755)
        if os.access(top, os.R_OK):
            self.skipTest("this user reads every folder")
        self.assertEqual((S.libraries(self.ex).names, S.libraries(self.ex).why),
                         ((), "folder cannot be read: Permission denied"))
        self.assertEqual(_warned(self.ex), [])

    def test_time_of_5000_cells(self):
        """About 11 ms on a local disk; the limit only catches a scan that opens files or grows faster than n log n."""
        top = self.libs({"mylib": {}})
        for n in range(5000):
            os.mkdir(os.path.join(top, "mylib", "cell_%d" % n))
        times = []
        for _ in range(5):
            t0 = time.perf_counter()
            found = S.cells(self.ex)
            times.append(time.perf_counter() - t0)
        self.assertEqual((len(found.names), found.names[:3], found.names[-1]),
                         (5000, ("cell_0", "cell_1", "cell_2"), "cell_4999"))
        self.assertLess(min(times), 0.5)


def _warned(ex, steps=("cdl", "gds")):
    out = []
    S.check_selection(ex, steps, out)
    return [w.field for w in out]


class Selection(FlowDir):
    """The four warnings, through the validation the window and the command line use."""

    def found(self, steps=("cdl", "gds", "lpe")):
        problems, warnings = P.validate(self.s, list(steps))
        self.assertEqual(problems, [])
        return [(w.field, w.text) for w in warnings if w.field != "workdir"]

    def test_warnings(self):
        top = self.libs({"mylib": {"mycell": "schematic layout", "only_sch": "schematic", "bare": ""}, "lib2": {}})
        self.assertEqual(self.found(), [])
        self.ex.cell = "only_sch"
        self.assertEqual(self.found(), [("layout_view", "layout_view: the cell only_sch of the library mylib has no "
                                         "view layout (%s)" % os.path.join(top, "mylib", "only_sch"))])
        self.assertEqual(self.found(["cdl"]), [])
        self.ex.layout_view, self.ex.schematic_view = "schematic", "sch2"
        self.assertEqual([f for f, _ in self.found(["cdl", "gds"])], ["schematic_view"])
        self.ex.cell = "bare"
        self.assertEqual([f for f, _ in self.found(["cdl", "gds"])], ["schematic_view", "layout_view"])
        self.ex.cell = "gone"
        self.assertEqual(self.found(), [("cell", "cell: there is no cell gone in the library mylib (%s)"
                                         % os.path.join(top, "mylib"))])
        self.ex.lib = "nolib"
        self.assertEqual(self.found(), [("lib", "lib: there is no library nolib in %s" % top)])

    def test_silent_without_libraries(self):
        self.ex.lib = "nolib"
        self.assertEqual(self.found(), [])                                 # no folder
        os.mkdir(self.path("versic_libs"))
        self.assertEqual(self.found(), [])                                 # an empty one
        self.write("versic_libs/cds.tag", b"x")
        self.assertEqual(self.found(), [])
        self.ex.lib_dir = ""
        self.assertEqual(self.found(), [])
        self.assertEqual(P.folders(self.s)[2], ("lib_dir", "", "not named: no lists"))

    def test_empty_names_stay_a_problem_of_their_fields(self):
        self.libs({"mylib": {}})
        self.ex.cell = ""
        problems, warnings = P.validate(self.s, ["cdl"])
        self.assertEqual(([p.field for p in problems], [w.field for w in warnings]), (["cell"], ["workdir"]))

    def test_defaults(self):
        ex = Extraction(workdir=self.d)
        self.assertEqual(S.folder(ex), self.path("versic_libs"))
        ex.lib_dir = self.path("abs")
        self.assertEqual(S.folder(ex), self.path("abs"))
        self.assertEqual(len(S.unchecked_report()), 4)


if __name__ == "__main__":
    unittest.main()
