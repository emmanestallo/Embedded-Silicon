"""Tests of hspicetool.netlist (scanner, tokenizer, library sections, body rewriter)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from hspicetool import netlist as N  # noqa: E402


class TmpDir(object):
    """Temporary directory whose path contains a space (the repository path has one too)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="hsp tool ")
        self.dir = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def write(self, name, text, binary=False):
        p = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb" if binary else "w", **({} if binary else {"newline": ""})) as fh:
            fh.write(text)
        return p


class Tokenizer(unittest.TestCase):
    def test_quotes_parens_and_equals(self):
        t = N.tokenize(".param a = 'x + y = 2' b= \"c d\" e ={f g} m1 v(out, ref) w =2u")
        self.assertEqual(t, [".param", "a='x + y = 2'", 'b="c d"', "e={f g}", "m1", "v(out, ref)", "w=2u"])

    def test_commas_separate_outside_parens(self):
        self.assertEqual(N.tokenize(".hb tones=1g, 2g nharms=2,2"), [".hb", "tones=1g", "2g", "nharms=2", "2"])

    def test_unbalanced_falls_back(self):
        t = N.tokenize("v1 a b pulse(0 1 2")
        self.assertEqual(t[:3], ["v1", "a", "b"])

    def test_split_kv(self):
        self.assertEqual(N.split_kv("w=2u"), ("w", "2u"))
        self.assertEqual(N.split_kv("v(out)=0.5"), ("v(out)", "0.5"))
        self.assertIsNone(N.split_kv("v(out)"))
        self.assertEqual(N.split_kv("a='b=c'"), ("a", "'b=c'"))

    def test_dollar_comment(self):
        self.assertEqual(N.strip_comment("r1 a b 1k $ load"), "r1 a b 1k ")
        self.assertEqual(N.strip_comment(".param a=1k$c"), ".param a=1k")
        self.assertEqual(N.strip_comment("r1 net$1 b 1k"), "r1 net$1 b 1k")
        self.assertEqual(N.strip_comment(".param s='$x' $ c"), ".param s='$x' ")

    def test_wrap_line_keeps_dollar_comment(self):                     # item 9
        comment = "$ " + " ".join("word%d" % i for i in range(40))          # longer than the limit
        line = ".probe tran " + " ".join("v(n%d)" % i for i in range(60)) + " " + comment
        w = N.wrap_line(line, 100)
        self.assertTrue(w[-1].endswith(comment))
        self.assertFalse(any("word" in x for x in w[:-1]))
        self.assertEqual(N.tokenize(N.strip_comment(" ".join(x.lstrip("+ ") for x in w))),
                         N.tokenize(N.strip_comment(line)))
        q = ".param a='x  y  " + "z " * 200 + "'"
        self.assertEqual(N.wrap_line(q, 100)[1], "+ " + q[len(".param "):])

    def test_wrap_line(self):
        line = ".probe tran " + " ".join("v(n%d)" % i for i in range(400))
        w = N.wrap_line(line, 100)
        self.assertTrue(all(len(x) <= 100 for x in w))
        self.assertTrue(all(x.startswith("+ ") for x in w[1:]))
        self.assertEqual(N.tokenize(" ".join(x.lstrip("+ ") for x in w)), N.tokenize(line))
        q = ".param x='" + "a+" * 600 + "b'"
        w = N.wrap_line(q, 100)                               # the long token stays whole
        self.assertEqual(w, [".param", "+ " + q[len(".param "):]])


class Scan(TmpDir, unittest.TestCase):
    def test_edge_cases(self):
        self.write("models/inner sub.inc",
                   "* first line of an include is a normal line\n"
                   ".subckt leaf a b\nr1 a mid 1k\nr2 mid b 1k\n.ends leaf\n")
        p = self.write("top.sp",
                       "test netlist with $ in title\r\n"
                       ".include 'models/inner sub.inc'\r\n"
                       ".param p1=1 $ comment\r\n"
                       "* comment between statement and continuation\r\n"
                       "+ p2='p1 * 2 = x' p3 = 3\r\n"
                       ".global vdd\r\n"
                       ".subckt outer in out vdd w=1u\r\n"
                       ".subckt nested x y\r\n"
                       "xl x y leaf\r\n"
                       ".ends nested\r\n"
                       "xn in n1 nested\r\n"
                       "m1 out n1 0 0 nch l=0.1u w=w\r\n"
                       ".ends outer\r\n"
                       "X1 a b vdd OUTER w=2u m=2\r\n"
                       "R1 a b 1k\r\n"
                       "r1 a 0 2k\r\n"
                       "vin a 0 dc 0 ac 1\r\n"
                       "p1 b 0 port=1 z0=50\r\n"
                       ".if (p1 == 1)\r\n"
                       "c1 a 0 1p\r\n"
                       ".else\r\n"
                       "c2 a 0 2p\r\n"
                       ".endif\r\n"
                       "q9 c b e npn\r\n"
                       "z1 a b strange\r\n"
                       ".lib 'models/lib.l' tt\r\n"
                       ".tran 1n 10n\r\n"
                       "e1 o 0 a b 10\r\n")
        nl = N.scan(p)
        self.assertEqual(nl.title, "test netlist with $ in title")
        self.assertEqual(list(nl.params), ["p1", "p2", "p3"])
        self.assertEqual(nl.params["p2"].value, "'p1 * 2 = x'")
        self.assertEqual(nl.params["p3"].value, "3")
        self.assertEqual(nl.globals, ["vdd"])
        x1 = nl.instance("x1")
        self.assertEqual((x1.model, x1.nodes), ("OUTER", ["a", "b", "vdd"]))
        self.assertEqual(x1.params, [("w", "2u"), ("m", "2")])
        # nested subckts and lazy hierarchy
        self.assertIn("nested", nl.subckts)
        self.assertEqual([c.path for c in nl.children("x1")], ["x1.xn", "x1.m1", "x1.n1"])
        self.assertTrue(nl.children("x1")[0].expandable)
        self.assertEqual([c.path for c in nl.children("x1.xn")], ["x1.xn.xl"])
        self.assertEqual([c.path for c in nl.children("x1.xn.xl")], ["x1.xn.xl.r1", "x1.xn.xl.r2", "x1.xn.xl.mid"])
        self.assertEqual(nl.children("x1.nope"), [])
        self.assertEqual(nl.children("r1"), [])
        # duplicate names differing in case
        self.assertTrue(any("duplicate instance name r1" in w[2] for w in nl.warnings))
        # conditional instances of both branches
        self.assertTrue(nl.instance("c1").conditional and nl.instance("c2").conditional)
        # unknown letter kept as other, warned
        self.assertEqual(nl.instance("z1").kind, "other")
        self.assertTrue(any("unknown element letter 'z'" in w[2] for w in nl.warnings))
        # references: include followed (path with spaces), lib call not followed
        inc = [r for r in nl.refs if r.kind == "include"][0]
        self.assertTrue(inc.exists and inc.followed)
        lib = [r for r in nl.refs if r.kind == "lib"][0]
        self.assertEqual((lib.section, lib.exists, lib.followed), ("tt", False, False))
        self.assertEqual(nl.instance("q9").model, "npn")
        self.assertEqual(nl.instance("p1").port, 1)
        self.assertEqual(nl.instance("e1").nodes, ["o", "0", "a", "b"])
        self.assertIn(".tran", [s.keyword for s in nl.statements])
        self.assertTrue(any("no .END" in w[2] for w in nl.warnings))
        self.assertIn("a", nl.nodes)
        self.assertEqual([i.name for i in nl.sources()], ["vin"])

    def test_empty_and_title_only(self):
        nl = N.scan(self.write("empty.sp", ""))
        self.assertEqual((nl.title, nl.instances, nl.statements), ("", [], []))
        text, rep = N.rewrite_body(nl)
        self.assertEqual(text, "")
        nl = N.scan(self.write("t.sp", "only a title\n"))
        self.assertEqual(nl.title, "only a title")
        self.assertEqual(nl.instances, [])
        text, rep = N.rewrite_body(nl)
        self.assertEqual(text, "* only a title\n")

    def test_title_is_never_a_statement(self):
        nl = N.scan(self.write("t.sp", ".tran 1n 10n\nr1 a 0 1k\n"))
        self.assertEqual(nl.title, ".tran 1n 10n")
        self.assertEqual(nl.statements, [])

    def test_non_utf8_bytes(self):
        nl = N.scan(self.write("b.sp", b"title \xff\xfe\nr1 a b 1k $ \xe9\n.end\n", binary=True))
        self.assertIn("�", nl.title)
        self.assertEqual(nl.instance("r1").nodes, ["a", "b"])

    def test_backslash_continuation(self):
        nl = N.scan(self.write("t.sp", "t\n.param a=1 \\\nb=2\nr1 x 0 'a\\\n'\n.end\n"))
        self.assertEqual(sorted(nl.params), ["a", "b"])

    def test_data_block_rows(self):
        nl = N.scan(self.write("t.sp", "t\n.data d1 a b\n1 2\n3 4\n.enddata\nr1 x 0 1k\n.end\n"))
        self.assertEqual([i.name for i in nl.instances], ["r1"])
        self.assertFalse(nl.warnings)

    def test_lib_definition_vs_call(self):
        p = self.write("t.sp", "t\n.lib tt\nmx a b c d nch\n.subckt s1 a b\nr1 a b 1\n.ends\n.endl tt\n"
                               ".lib 'x.lib' ff\nr2 a 0 1\n.end\n")
        nl = N.scan(p)
        self.assertEqual([i.name for i in nl.instances], ["r2"])     # mx belongs to the library section
        self.assertIn("s1", nl.subckts)
        self.assertEqual([(r.kind, r.section) for r in nl.refs], [("lib", "ff")])

    def test_include_cycle_and_depth(self):
        self.write("a.inc", ".include 'b.inc'\nra a 0 1\n")
        self.write("b.inc", ".include 'a.inc'\nrb b 0 1\n")
        nl = N.scan(self.write("t.sp", "t\n.include 'a.inc'\n.end\n"))
        self.assertEqual(sorted(i.name for i in nl.instances), ["ra", "rb"])
        self.assertTrue(any("cycle" in w[2] for w in nl.warnings))
        for i in range(12):
            self.write("d%d.inc" % i, ".include 'd%d.inc'\nr%d a 0 1\n" % (i + 1, i))
        nl = N.scan(self.write("t2.sp", "t\n.include 'd0.inc'\n.end\n"))
        self.assertEqual(len(nl.instances), 8)
        self.assertTrue(any("depth" in w[2] for w in nl.warnings))

    def test_control_in_include_is_warned(self):
        self.write("c.inc", ".tran 1n 2n\n")
        nl = N.scan(self.write("t.sp", "t\n.include 'c.inc'\n.end\n"))
        self.assertTrue(any("not stripped" in w[2] for w in nl.warnings))
        text, rep = N.rewrite_body(nl)
        self.assertTrue(any(c.action == "warning" and "not stripped" in c.reason for c in rep))

    def test_lib_sections(self):
        p = self.write("m.lib", "* lib\n.LIB TT\n.lib 'other.lib' ss\n.model n nmos\n.ENDL TT\n"
                                ".lib ff $ fast\n.endl\n.lib tt\n.endl\n")
        self.assertEqual(N.lib_sections(p), ["TT", "ff"])


class Rewrite(TmpDir, unittest.TestCase):
    def test_rewrite(self):
        self.write("sub/s.inc", "r9 a 0 1\n")
        p = self.write("t.sp", "Title line\n"
                               ".param keep=1 drop=2\n"
                               "+ drop2=3\n"
                               ".option post=2 runlvl=5 probe\n"
                               ".option post\n"
                               ".include 'sub/s.inc'\n"
                               ".include 'missing.inc'\n"
                               ".subckt s a\n.param drop=5\n.probe v(a)\n.ends\n"
                               ".tran 1n 10n\n"
                               "* comment\n"
                               "+ 20n 30n\n"
                               ".meas tran x avg v(a)\n"
                               ".temp 50\n"
                               ".op\n"
                               ".options measform=3 accurate\n"
                               "r1 a 0 1k\n"
                               ".end\n"
                               "r2 a 0 1k\n")
        nl = N.scan(p)
        text, rep = N.rewrite_body(nl, drop_params=["DROP", "drop2"], base_dir=self.dir)
        lines = text.splitlines()
        self.assertEqual(lines[0], "* Title line")
        self.assertIn(".param keep=1", lines)
        self.assertIn(".option runlvl=5", lines)
        self.assertIn(".options accurate", lines)
        self.assertIn(".include '%s'" % os.path.join(self.dir, "sub", "s.inc"), lines)
        self.assertIn(".include 'missing.inc'", lines)
        self.assertIn(".param drop=5", lines)                 # inside a subckt: not dropped
        self.assertIn("*HSPICETool* .probe v(a)", lines)
        self.assertIn("*HSPICETool* .tran 1n 10n", lines)
        self.assertIn("*HSPICETool* + 20n 30n", lines)
        self.assertIn("* comment", lines)
        self.assertNotIn("r2 a 0 1k", lines)
        self.assertNotIn(".end", [l.lower() for l in lines])
        # no uncommented control statement left
        for l in lines:
            low = l.strip().lower()
            for kw in (".tran", ".meas", ".temp", ".op ", ".probe"):
                self.assertFalse(low.startswith(kw) and low != ".op", l)
        self.assertNotIn(".op", [l.strip().lower() for l in lines])
        actions = [(c.line, c.action) for c in rep]
        for expected in [(1, "title"), (2, "rewritten"), (4, "rewritten"), (5, "rewritten"), (6, "rewritten"),
                         (7, "warning"), (12, "commented"), (20, "removed")]:
            self.assertIn(expected, actions)
        self.assertTrue(any(c.action == "removed" and "after .END" in c.reason for c in rep))
        # every changed line is reported
        changed = {i + 1 for i, l in enumerate(nl.lines) if l.strip() and l not in lines}
        reported = {c.line for c in rep}
        for ln in changed:
            # continuation lines belong to the statement reported at its first line
            self.assertTrue(any(r <= ln for r in reported), ln)

    def test_alter_is_error(self):
        nl = N.scan(self.write("t.sp", "t\nr1 a 0 1\n.alter second\nr1 a 0 2\n.end\n"))
        text, rep = N.rewrite_body(nl)
        self.assertTrue(any(c.action == "error" and ".ALTER" in c.reason for c in rep))
        self.assertIn("*HSPICETool* .alter second", text)
        self.assertIn("*HSPICETool* r1 a 0 2", text)

    def test_join_mode(self):
        nl = N.scan(self.write("t.sp", "t\nr1 a\n* c\n+ 0 1k\n.data d x\n+ 1\n+ 2\n.enddata\n.end\n"))
        text, rep = N.rewrite_body(nl, join=True)
        self.assertEqual(text.splitlines(), ["* t", "* c", "r1 a 0 1k", ".data d x", "+ 1", "+ 2", ".enddata"])
        self.assertTrue(any(c.action == "moved" for c in rep))

    def test_no_strip(self):
        nl = N.scan(self.write("t.sp", "t\n.tran 1n 2n\n.option post\n.end\n"))
        text, _ = N.rewrite_body(nl, strip=False)
        self.assertIn(".tran 1n 2n", text.splitlines())
        self.assertIn(".option post", text.splitlines())


if __name__ == "__main__":
    unittest.main()
