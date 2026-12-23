"""The text files of the block folders: listing, reading and writing (no Qt). All names and contents are invented."""
import os
import random
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402,F401  (puts the tool on the path)

from emirtool import blockfiles as F  # noqa: E402
from emirtool.core import FlowError  # noqa: E402

BOM = b"\xef\xbb\xbf"
ROOT_USER = hasattr(os, "geteuid") and os.geteuid() == 0


class Folder(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="emir blocks ")
        self.addCleanup(td.cleanup)
        self.d = os.path.realpath(td.name)
        self.root = os.path.join(self.d, "emir_runs")
        os.mkdir(self.root)

    def write(self, name, data=b"x\n"):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def bytes(self, path):
        with open(path, "rb") as fh:
            return fh.read()

    def closed(self, path, mode):
        """Permission bits for this test only."""
        old = stat.S_IMODE(os.stat(path).st_mode)
        os.chmod(path, mode)
        self.addCleanup(lambda: os.path.exists(path) and os.chmod(path, old))


class ScanTest(Folder):
    def names(self):
        return [(b.name, [f.name for f in b.files]) for b in F.scan(self.root).blocks]

    def whys(self, block=0):
        return dict((f.name, f.why) for f in F.scan(self.root).blocks[block].files)

    def test_natural_order(self):
        for name in ("blk10/a", "blk2/f10", "blk2/f9", "blk2/B", "blk2/a", "blk1/a"):
            self.write(name)
        self.assertEqual(self.names(), [("blk1", ["a"]), ("blk2", ["a", "B", "f9", "f10"]), ("blk10", ["a"])])
        self.assertEqual(F.scan(self.root), F.scan(self.root))

    def test_only_files_directly_in_a_block(self):
        self.write("blk_a/ra.ratcl")
        self.write("blk_a/out/run.log")
        self.write("loose.txt")
        self.write(".hidden/a")
        os.mkdir(os.path.join(self.root, "blk_b"))
        self.write("blk_a/.rc")
        os.symlink(os.path.join(self.root, "blk_a", "out"), os.path.join(self.root, "blk_a", "latest"))
        self.assertEqual(self.names(), [("blk_a", [".rc", "ra.ratcl"]), ("blk_b", [])])

    def test_root_of_a_work_area(self):
        """One line of the code spells the name of the folder; comments and docstrings may name it."""
        self.assertEqual(F.root_of(self.d), self.root)
        self.assertEqual((F.root_of(""), F.root_of(" ")), (None, None))
        found = []
        for d, _, names in os.walk(os.path.join(common.ROOT, "emirtool")):
            for path in (os.path.join(d, n) for n in names if n.endswith(".py")):
                with open(path, encoding="utf-8") as fh:
                    found += [line.split("  ")[0] for line in fh if "emir_runs" in line]
        self.assertEqual(found, ['FOLDER = "emir_runs"'])

    def test_empty_missing_and_wrong_root(self):
        self.assertEqual(F.scan(self.root), F.Scan(self.root, ()))
        missing = os.path.join(self.d, "none")
        with self.assertRaisesRegex(FlowError, "the folder .*/none does not exist"):
            F.scan(missing)
        with self.assertRaisesRegex(FlowError, "file is not a folder"):
            F.scan(self.write("file"))

    def test_skipped_files_have_a_reason(self):
        with open(self.write("blk_a/large"), "wb") as fh:
            fh.truncate(F.LIMIT + 1)
        self.write("blk_a/limit", b"a" * F.LIMIT)
        self.write("blk_a/nul", b"text\0")
        self.write("blk_a/noise", b"\xff\x01\x02\xfe")           # neither UTF-8 nor a Latin-1 text
        self.write("blk_a/latin", b"caf\xe9\t1\n")
        self.write("blk_a/late", b"a" * F.PROBE + b"\0")         # not seen by the scan, refused by read()
        self.write("blk_a/cut", b"a" * (F.PROBE - 1) + "é".encode())      # the probe ends within a character
        self.write("blk_a/empty", b"")
        os.mkfifo(os.path.join(self.root, "blk_a", "pipe"))
        self.assertEqual(self.whys(), {
            "large": "larger than 2 MiB", "limit": "", "nul": "binary file", "noise": "binary file", "latin": "",
            "late": "", "cut": "", "empty": "", "pipe": "not a regular file"})
        block = F.scan(self.root).blocks[0]
        self.assertEqual([f.name for f in block.editable()], ["cut", "empty", "late", "latin", "limit"])
        self.assertEqual([f.size for f in block.files if f.name == "large"], [F.LIMIT + 1])
        for name, why in (("large", "larger than 2 MiB"), ("nul", "binary"), ("late", "binary"), ("noise", "binary"),
                          ("pipe", "not a regular file")):
            with self.assertRaisesRegex(FlowError, why):
                F.read(os.path.join(block.path, name))

    @unittest.skipIf(ROOT_USER, "root reads everything")
    def test_unreadable(self):
        self.closed(self.write("blk_a/secret"), 0)
        self.write("blk_b/x")
        self.closed(os.path.join(self.root, "blk_b"), 0)
        self.assertEqual(self.whys(), {"secret": "cannot be read: Permission denied"})
        block = F.scan(self.root).blocks[1]
        self.assertEqual((block.name, block.files, block.why),
                         ("blk_b", (), "folder cannot be read: Permission denied"))
        with self.assertRaisesRegex(FlowError, "secret cannot be read: Permission denied"):
            F.read(os.path.join(self.root, "blk_a", "secret"))

    def test_links(self):
        target = self.write("../shared/rules.tcl")
        folder = os.path.dirname(self.write("blk_a/plain"))
        os.symlink(target, os.path.join(folder, "rules.tcl"))
        os.symlink("nowhere", os.path.join(folder, "broken"))
        os.symlink("circle", os.path.join(folder, "circle"))
        os.symlink(folder, os.path.join(self.root, "blk_b"))          # a link to a folder is a block
        found = F.scan(self.root)
        self.assertEqual([b.name for b in found.blocks], ["blk_a", "blk_b"])
        files = dict((f.name, f) for f in found.blocks[0].files)
        self.assertEqual((files["rules.tcl"].why, files["rules.tcl"].link), ("", os.path.realpath(target)))
        self.assertEqual((files["plain"].why, files["plain"].link), ("", ""))
        self.assertEqual(files["broken"].why, "the link leads to no file")
        self.assertTrue(files["circle"].why.startswith("cannot be read: "), files["circle"].why)

    def test_unicode_and_blanks(self):
        self.write("blk ä b/ra 1 µ.ratcl", "µ\n".encode())
        (block,) = F.scan(self.root).blocks
        self.assertEqual([f.why for f in block.files], [""])
        self.assertEqual(F.read(block.files[0].path)[0], "µ\n")
        self.assertEqual(F.printable("a\udce9b\nc ä"), "a\ufffdb\ufffdc ä")

    def test_ten_thousand_files(self):
        folder = os.path.dirname(self.write("blk_a/f0"))
        for k in range(1, 10000):
            with open(os.path.join(folder, "f%d" % k), "wb") as fh:
                fh.write(b"abc 1\n" * 20)
        t0 = time.perf_counter()
        (block,) = F.scan(self.root).blocks
        took = time.perf_counter() - t0
        self.assertEqual([f.name for f in block.editable()], ["f%d" % k for k in range(10000)])
        self.assertLess(took, 2.0)                                    # about 0.3 s; the margin is for a loaded machine


class ReadWrite(Folder):
    CASES = (
        ("utf8", "a µ €\nb\n".encode(), "a µ €\nb\n", "utf-8", F.LF, True),
        ("bom", BOM + "a µ\nb\n".encode(), "a µ\nb\n", "utf-8-sig", F.LF, True),
        ("latin", b"caf\xe9 \xa0\nb\n", "café \xa0\nb\n", "latin-1", F.LF, True),
        ("latin crlf", b"\xe9\r\nb\r\n", "é\nb\n", "latin-1", F.CRLF, True),
        ("crlf", b"a\r\n\r\nb\r\n", "a\n\nb\n", "utf-8", F.CRLF, True),
        ("crlf bom, open end", BOM + b"a\r\nb", "a\nb", "utf-8-sig", F.CRLF, False),
        ("mixed", b"a\r\nb\nc\rd\r\r\n", "a\r\nb\nc\rd\r\r\n", "utf-8", F.MIXED, True),
        ("mixed, equal numbers", b"a\n\rb", "a\n\rb", "utf-8", F.MIXED, False),
        ("open end", b"a\nb", "a\nb", "utf-8", F.LF, False),
        ("empty", b"", "", "utf-8", F.LF, True),
        ("only a BOM", BOM, "", "utf-8-sig", F.LF, True),
        ("one line end", b"\n", "\n", "utf-8", F.LF, True),
        ("tabs and form feed", b"\ta\t\x0c\x1b\n", "\ta\t\x0c\x1b\n", "utf-8", F.LF, True),
    )

    def test_round_trips(self):
        for name, data, text, encoding, newline, end in self.CASES:
            with self.subTest(name):
                path = self.write("blk_a/f", data)
                got, state = F.read(path)
                self.assertEqual((got, state.encoding, state.newline, state.final_newline),
                                 (text, encoding, newline, end))
                after = F.write(path, got, state)
                self.assertEqual(self.bytes(path), data)
                self.assertEqual(F.read(path), (got, after))

    def test_random_bytes_round_trip(self):
        rnd = random.Random(1)
        for _ in range(500):
            data = b"".join(rnd.choice((b"\r", b"\n", b"\r\n", b"a", b"\xe9", "é".encode(), BOM, b"\t"))
                            for _ in range(rnd.randrange(8)))
            path = self.write("blk_a/f", data)
            F.write(path, *F.read(path))
            self.assertEqual(self.bytes(path), data)

    def test_edited_text_keeps_the_style(self):
        for data, text, expected in ((b"a\r\nb\r\n", "a\nnew\nb\n", b"a\r\nnew\r\nb\r\n"),
                                     (BOM + b"a\n", "ä\n", BOM + b"\xc3\xa4\n"),
                                     (b"\xe9\n", "éü\n", b"\xe9\xfc\n")):
            path = self.write("blk_a/f", data)
            F.write(path, text, F.read(path)[1])
            self.assertEqual(self.bytes(path), expected)

    def test_atomic_and_permissions(self):
        path = self.write("blk_a/run.sh", b"one\n")
        os.chmod(path, 0o750)
        inode = os.stat(path).st_ino
        text, state = F.read(path)
        with open(path, "rb") as old:                                 # a reader of the old file is not disturbed
            F.write(path, "two\n", state)
            self.assertEqual(old.read(), b"one\n")
        self.assertNotEqual(os.stat(path).st_ino, inode)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o750)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["run.sh"])

    def test_failure_leaves_the_file(self):
        path = self.write("blk_a/f", b"one\n")
        state = F.read(path)[1]
        for name in ("os.replace", "os.fsync"):
            with mock.patch(name, side_effect=OSError(28, "No space left on device")):
                with self.assertRaisesRegex(FlowError, "f is not written: No space left on device"):
                    F.write(path, "two\n", state)
            self.assertEqual((self.bytes(path), os.listdir(os.path.dirname(path))), (b"one\n", ["f"]))

    def test_conflict_and_force(self):
        path = self.write("blk_a/f", b"one\n")
        state = F.read(path)[1]
        F.check(path, state)
        self.write("blk_a/f", b"theirs\n")
        with self.assertRaisesRegex(F.ChangedError, "f was changed by another program") as e:
            F.write(path, "mine\n", state)
        self.assertNotIsInstance(e.exception, F.GoneError)
        self.assertEqual(e.exception.signature, F.read(path)[1].signature)
        self.assertEqual(self.bytes(path), b"theirs\n")
        state = F.write(path, "mine\n", state, force=True)
        self.assertEqual(self.bytes(path), b"mine\n")
        F.write(path, "again\n", state)                                # the returned state is the one on disk

    def test_same_size_and_time_is_still_a_change(self):
        path = self.write("blk_a/f", b"one\n")
        state = F.read(path)[1]
        other = self.write("blk_a/g", b"two\n")
        os.utime(other, ns=(state.signature[0], state.signature[0]))
        os.replace(other, path)
        with self.assertRaises(F.ChangedError):
            F.write(path, "mine\n", state)

    def test_deleted_file(self):
        path = self.write("blk_a/f", b"one\n")
        state = F.read(path)[1]
        os.unlink(path)
        with self.assertRaisesRegex(F.GoneError, "f was deleted"):
            F.write(path, "mine\n", state)
        self.assertFalse(os.path.exists(path))
        with self.assertRaisesRegex(F.GoneError, "does not exist"):
            F.read(path)
        F.write(path, "mine\n", state, force=True)
        self.assertEqual(self.bytes(path), b"mine\n")
        os.unlink(path)
        os.rmdir(os.path.dirname(path))
        with self.assertRaisesRegex(FlowError, "the folder .*blk_a does not exist"):
            F.write(path, "mine\n", state, force=True)
        self.assertFalse(os.path.exists(os.path.dirname(path)))

    def test_character_the_encoding_lacks(self):
        path = self.write("blk_a/f", b"caf\xe9\r\nb\r\n")
        state = F.read(path)[1]
        with self.assertRaisesRegex(FlowError, r"the character € \(U\+20AC\) in line 2 does not exist in Latin-1"):
            F.write(path, "café\nb €\n", state)
        with self.assertRaisesRegex(FlowError, "line 3 holds a NUL character"):
            F.write(path, "a\nb\n\0", state)
        self.assertEqual((self.bytes(path), os.listdir(os.path.dirname(path))), (b"caf\xe9\r\nb\r\n", ["f"]))

    @unittest.skipIf(ROOT_USER, "root writes everything")
    def test_read_only_file_and_folder(self):
        path = self.write("blk_a/f", b"one\n")
        self.assertEqual(F.read_only(path), "")
        self.closed(path, 0o444)
        state = F.read(path)[1]
        for force in (False, True):
            with self.assertRaisesRegex(FlowError, "f is not written: no write permission for the file"):
                F.write(path, "two\n", state, force)
        os.chmod(path, 0o644)
        state = F.read(path)[1]
        self.closed(os.path.dirname(path), 0o555)
        with self.assertRaisesRegex(FlowError, "no write permission in the folder .*blk_a"):
            F.write(path, "two\n", state)
        self.assertEqual(self.bytes(path), b"one\n")

    def test_through_a_link(self):
        target = self.write("../shared/rules.tcl", b"one\n")
        os.chmod(target, 0o640)
        path = os.path.join(os.path.dirname(self.write("blk_a/x")), "rules.tcl")
        os.symlink(os.path.join("..", "..", "shared", "rules.tcl"), path)
        text, state = F.read(path)
        F.write(path, "two\n", state)
        self.assertEqual(os.readlink(path), os.path.join("..", "..", "shared", "rules.tcl"))
        self.assertFalse(os.path.islink(target))
        self.assertEqual((self.bytes(target), stat.S_IMODE(os.stat(target).st_mode)), (b"two\n", 0o640))
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), ["rules.tcl", "x"])

    def test_never_replaces_a_pipe(self):
        path = self.write("blk_a/f")
        state = F.read(path)[1]
        os.unlink(path)
        os.mkfifo(path)
        with self.assertRaisesRegex(FlowError, "not a regular file"):
            F.write(path, "two\n", state, force=True)


if __name__ == "__main__":
    unittest.main()
