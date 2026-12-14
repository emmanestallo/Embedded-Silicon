#!/usr/bin/env python3
"""Tests for guard.py on synthetic temporary directories only.

Run: python3 .claude/hooks/test_guard.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True  # leave no __pycache__ in the repository
import guard  # noqa: E402

GUARD = os.path.join(HERE, "guard.py")
with open(os.path.join(HERE, "guard_config.json"), encoding="utf-8") as _f:
    BASE_CONFIG = json.load(_f)

TIMING_TEXT = "\n".join([
    "Startpoint: u_core/reg_a (rising edge-triggered flip-flop clocked by clk)",
    "Endpoint: u_core/reg_b (rising edge-triggered flip-flop clocked by clk)",
    "Path Group: clk",
    "Path Type: max",
    "",
    "Point                     Incr       Path",
    "clock clk (rise edge)     0.00       0.00",
    "u_core/reg_a/CK (DFF)     0.00       0.00 r",
    "u_core/reg_b/D (DFF)      0.90       0.90 r",
    "data arrival time                    0.90",
    "data required time                   0.80",
    "slack (VIOLATED)                    -0.10",
])


def cls_home():
    return GuardTest.home


def touch(path, text="synthetic\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class GuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp(prefix="guardtest"))
        t = cls.tmp
        cls.proj = os.path.join(t, "proj with space")
        cls.scratch = os.path.join(t, "scratch")
        cls.outside = os.path.join(t, "outside")
        cls.home = os.path.join(t, "home")
        for rel in ("scripts/run.tcl", "scripts/budget.py", "out/timing.rpt", "runs/drc.rpt",
                    "tests/synthetic/timing.rpt", "tests/synthetic/drc.rpt", "PDK/models/x.txt",
                    "kit/m.txt", ".claude/hooks/guard.py", ".claude/hooks/guard_config.json",
                    ".claude/settings.json", "scripts/a.py"):
            touch(os.path.join(cls.proj, rel))
        # a project without protected files outside tests/synthetic and pruned directories
        cls.clean = os.path.join(t, "clean")
        for rel in ("scripts/a.py", "scripts/b.tcl", "tests/synthetic/x.rpt", ".git/logs/x.log",
                    "node_modules/m/y.log"):
            touch(os.path.join(cls.clean, rel))
        os.makedirs(os.path.join(cls.scratch, "work"))
        touch(os.path.join(cls.scratch, "a.log"))
        touch(os.path.join(cls.outside, "x.txt"))
        touch(os.path.join(cls.outside, "secret.txt"))
        os.makedirs(os.path.join(cls.home, ".claude"))
        os.symlink(os.path.join(cls.outside, "secret.txt"), os.path.join(cls.proj, "link.txt"))
        cls.config = dict(BASE_CONFIG, allowed_roots=["{project}", cls.scratch, "~/.claude"],
                          scratch_roots=[cls.scratch])
        cls.env = {"HOME": cls.home}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def decide(self, payload, env=None, config=None):
        payload.setdefault("cwd", self.proj)
        result = guard.decide(payload, config or self.config, env or self.env, self.proj)
        return result[0] if result else None

    def bash(self, command, **kw):
        return self.decide({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                            "tool_input": {"command": command}}, **kw)

    def tool(self, name, **tool_input):
        env = tool_input.pop("_env", None)
        return self.decide({"hook_event_name": "PreToolUse", "tool_name": name,
                            "tool_input": tool_input}, env=env)

    def prompt(self, text):
        return self.decide({"hook_event_name": "UserPromptSubmit", "prompt": text})

    def p(self, rel):
        return os.path.join(self.proj, rel)

    def check(self, cases, fn):
        for arg, expected in cases:
            with self.subTest(arg=arg):
                self.assertEqual(fn(arg), expected)

    # ---- Bash -------------------------------------------------------------------
    def test_bash_acceptance(self):
        self.check([
            ("virtuoso -nograph", "deny"),
            ("cd x && PDK=1 env FOO=1 dc_shell -f a.tcl", "deny"),
            ("echo $(pt_shell -v)", "deny"),
            ("python3 -c \"import subprocess; subprocess.run(['spectre','a.scs'])\"", "deny"),
            ("grep -rn virtuoso scripts/", None),
            ("python3 scripts/budget.py", None),
            ("ls $PDK_ROOT", "deny"),
            ("cat %s/x.txt" % self.outside, "ask"),
            ("cat /usr/share/dict/words", None),
            ("cat runs/drc.rpt", "deny"),
            ("cat tests/synthetic/drc.rpt", None),
            ("curl -s https://example.com", "ask"),
            ("git status", None),
            ("git -C . commit -m x", "ask"),
            ("git push origin main", "ask"),
            ("git push --force origin main", "deny"),
            ("git push origin +main", "deny"),
            ("sed -i s/a/b/ .claude/settings.json", "ask"),
            ("cat .claude/hooks/guard.py", None),
        ], self.bash)

    def test_bash_more(self):
        self.check([
            ("/opt/tools/bin/Virtuoso &", "deny"),
            ("sudo -u eda timeout 10 xvfb-run -a -s '-screen 0 1x1x8' calibre -drc x", "deny"),
            ("nohup nice -n 5 ./simv +ntb", "deny"),
            ("which innovus", "deny"),
            ("`genus -batch`", "deny"),
            ("diff <(klayout -v) a.txt", "deny"),
            ("bash -lc 'yosys -p synth'", "deny"),
            ("eval \"magic -dnull\"", "deny"),
            ("make all 2>&1 | tee build.txt", None),
            ("ls -la . > /dev/null 2>&1", None),
            ("python3 - <<'EOF'\nprint(\"don't\")\nEOF\nvcs -full64 top.v", "deny"),
            ("cat > notes.txt <<EOF\nvirtuoso is started by the engineer\nEOF", None),
            ("git commit -m \"fix parser; virtuoso notes; drc.rpt\"", "ask"),
            ("echo ${CDS_INST_DIR}/tools", "deny"),
            ("python3 -c \"open('out/timing.rpt').read()\"", "deny"),
            ("zcat out/top.gds.gz", "deny"),
            ("tail runs/run.log.1", "deny"),
            ("cat %s/a.log" % self.scratch, None),
            ("ls PDK/models", "deny"),
            ("echo hi > .claude/settings.json", "ask"),
            ("cat .claude/settings.json > /dev/null", None),
            ("git diff .claude/hooks/guard.py", None),
            ("git push -uf origin main", "deny"),
            ("git push --force-with-lease", "deny"),
            ("git filter-repo --path x", "deny"),
            ("git log --oneline -5", None),
            ("ssh build-host ls", "ask"),
            ("cat ~/.claude/notes.txt", None),
            ("cat ~/elsewhere.txt", "ask"),
            ("ls ..", "ask"),
            ("cp scripts/run.tcl --target-directory=%s" % self.outside, "ask"),
            ("grep -E '^(a|b)/c$' scripts/run.tcl", None),
            ("rm -rf tests/synthetic/tmp && mkdir -p tests/synthetic/tmp", None),
            ("cat $HOME/elsewhere.txt", "ask"),
            ("cat \"${HOME}/.claude/x\"", None),
            ("echo 'a;b' ; virtuoso", "deny"),
            ("echo \"it's; fine\" && ls", None),
            ("sed -n 's/pdk/x/p' scripts/run.tcl", None),
            ("ls %s" % os.path.join(os.path.dirname(cls_home()), "outside"), "ask"),
            ("", None),
        ], self.bash)

    def test_bash_protected_paths_glob(self):
        config = dict(self.config, protected_paths=["{project}/vendor_kit/**/models"])
        self.assertEqual(self.bash("cat vendor_kit/a/b/models/x.txt", config=config), "deny")
        self.assertEqual(self.bash("cat vendor_kit/a/b/other.txt", config=config), None)
        self.assertEqual(self.bash("cat vendor_kit/models", config=config), "deny")
        config = dict(self.config, protected_paths=["{project}/secret"])
        self.assertEqual(self.tool_cfg("Read", config, file_path=self.p("secret/a/b.txt")), "deny")
        self.assertEqual(self.tool_cfg("Read", config, file_path=self.p("secretive.txt")), None)

    def in_clean(self, name, **tool_input):
        """A tool call in the project that has no protected files (only tests/synthetic)."""
        r = guard.decide({"hook_event_name": "PreToolUse", "tool_name": name, "cwd": self.clean,
                          "tool_input": tool_input}, self.config, self.env, self.clean)
        return r[0] if r else None

    def tool_cfg(self, name, config, **tool_input):
        return self.decide({"hook_event_name": "PreToolUse", "tool_name": name,
                            "tool_input": tool_input}, config=config)

    # ---- file tools -------------------------------------------------------------
    def test_file_tools_acceptance(self):
        pdk_env = dict(self.env, PDK_ROOT=self.p("kit"))
        self.assertEqual(self.tool("Read", file_path=self.p("scripts/run.tcl")), None)
        self.assertEqual(self.tool("Read", file_path=self.p("out/timing.rpt")), "deny")
        self.assertEqual(self.tool("Read", file_path=self.p("tests/synthetic/timing.rpt")), None)
        self.assertEqual(self.tool("Read", file_path=os.path.join(self.scratch, "a.log")), None)
        self.assertEqual(self.tool("Read", file_path=os.path.join(self.outside, "x.txt")), "deny")
        self.assertEqual(self.tool("Read", file_path=self.p("link.txt")), "deny")
        self.assertEqual(self.tool("Read", file_path=self.p("PDK/models/x.txt")), "deny")
        self.assertEqual(self.tool("Read", file_path=self.p("kit/m.txt"), _env=pdk_env), "deny")
        self.assertEqual(self.tool("Read", file_path=self.p("kit/m.txt")), None)
        self.assertEqual(self.tool("Write", file_path=self.p(".claude/hooks/guard_config.json"),
                                   content="{}"), "ask")
        self.assertEqual(self.tool("Write", file_path=self.p("scripts/a.py"), content="x"), None)
        self.assertEqual(self.tool("Grep", pattern="x", glob="**/*.log"), "deny")
        self.assertEqual(self.tool("Glob", pattern="**/*.gds"), "deny")
        # the project holds runs/drc.rpt, so an unrestricted search of it is refused (F9)
        self.assertEqual(self.tool("Grep", pattern="x", path=self.proj), "deny")
        self.assertEqual(self.in_clean("Grep", pattern="x", path=self.clean), None)

    def test_file_tools_more(self):
        self.assertEqual(self.tool("Read", file_path=self.p(".claude/hooks/guard.py")), None)
        self.assertEqual(self.tool("Edit", file_path=self.p(".claude/settings.json"),
                                   old_string="a", new_string="b"), "ask")
        self.assertEqual(self.tool("Write", file_path=self.p("out/new.rpt"), content="x"), "deny")
        self.assertEqual(self.tool("Write", file_path=self.p("tests/synthetic/new.rpt"),
                                   content="x"), None)
        self.assertEqual(self.tool("NotebookEdit", notebook_path=self.p("foundry/a.ipynb"),
                                   new_source="x"), "deny")
        self.assertEqual(self.tool("Read", file_path="/usr/share/dict/words"), "deny")
        self.assertEqual(self.tool("Grep", pattern="x", glob="*.{txt,rpt}"), "deny")
        self.assertEqual(self.tool("Grep", pattern="x", type="log"), "deny")
        self.assertEqual(self.tool("Grep", pattern="x", glob="*.rpt",
                                   path=self.p("tests/synthetic")), None)
        self.assertEqual(self.tool("Grep", pattern="x", path=self.outside), "deny")
        self.assertEqual(self.tool("Glob", pattern="**/*.py"), None)
        self.assertEqual(self.tool("Glob", pattern="pdk/**"), "deny")
        self.assertEqual(self.tool("Glob", pattern=self.outside + "/**/*.txt"), "deny")
        self.assertEqual(self.tool("WebSearch", query="x"), "ask")

    # ---- second pass: heredocs, code, cd, globs, recursive search, external tools ----
    def test_second_pass_items(self):
        commit = ("git commit -m \"$(cat <<'EOF'\nLayout skill now supports the Cadence flow\n"
                  "Magic numbers removed; DRC/LVS scripts self-check. Don't panic (really).\n\n"
                  "Co-Authored-By: x <x@example.com>\nEOF\n)\"")
        notes = ("cat > notes.md <<'EOF'\nLayout checklist\nsta corner list\n"
                 "report_timing > $env(OUT_DIR)/timing.rpt\nEOF")
        self.check([
            ("python3 - <<'EOF'\nimport numpy as np\nprint(np.sum([1,2]), np.log(3.0))\nEOF", None),
            ("python3 -c \"import math; print(math.log(2))\"", None),
            ("python3 - <<'EOF'\nlayout = [1,2]\nskill = 'x'\nprint(layout, skill)\nEOF", None),
            (commit, "ask"),
            ("git commit -m 'Guard denies subprocess calls of virtuoso'", "ask"),
            (notes, None),
            ("grep -rn 'subprocess.*spectre' scripts/", None),
            ("cd %s && python3 gen.py > out.log 2>&1; tail -3 out.log"
             % os.path.join(self.scratch, "work"), None),
            ("sed -n '/^def /p' scripts/a.py", None),
            ("pip install numpy", "ask"),
            ("python3 -m pip install x", "ask"),
            ("gh pr create --title x", "ask"),
            ("cat runs/*", "deny"),
            ("grep -rn foo .", "deny"),
        ], self.bash)

    def test_second_pass_heredoc_and_code(self):
        self.check([
            ("python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['spectre','a.scs'])\nEOF", "deny"),
            ("python3 - <<'EOF'\nprint(open('out/timing.rpt').read())\nEOF", "deny"),
            ("python3 - <<'EOF'\nimport glob\nprint(glob.glob('runs/*.rpt'))\nEOF", "deny"),
            ("bash <<'EOF'\nvirtuoso -nograph\nEOF", "deny"),
            ("cat <<'EOF' | bash\nvirtuoso\nEOF", "deny"),
            ("cat <<'EOF' | sudo sh\nvirtuoso\nEOF", "deny"),
            ("cat <<EOF\n$(pt_shell -v)\nEOF", "deny"),
            ("cat <<'EOF'\n$(pt_shell -v)\nEOF", None),
            ("tclsh <<'EOF'\nset layout 1\nputs $layout\nEOF", None),
            ("python3 -c \"print(open('drc.rpt').read())\"", None),  # no such file, no glob
            ("python3 -c \"print(open('runs/drc.rpt').read())\"", "deny"),
            ("cd '%s' && python3 -c \"open('drc.rpt')\"" % self.p("runs"), "deny"),  # exists there
            ("perl -ne 'print if /x/' scripts/a.py", None),
            ("echo \"see drc.rpt in the notes\"", None),
            ("cat drc.rpt", "deny"),  # a bare shell word stays strict
        ], self.bash)
        r = guard.decide({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.proj,
                          "tool_input": {"command": "bash <<'EOF'\nvirtuoso\nEOF"}},
                         self.config, self.env, self.proj)
        self.assertTrue(r[1].endswith("write the file with the Write tool."))

    def test_second_pass_cd_glob_search(self):
        self.check([
            ("cd %s && cat x.txt" % self.outside, "ask"),
            ("cd %s && cd - && cat scripts/a.py" % self.outside, "ask"),  # the first cd asks
            ("cd runs; cat ../scripts/a.py", None),
            ("cd runs && cat *", "deny"),
            ("cat scripts/*", None),
            ("grep -rn foo scripts/", None),
            ("grep -rn --include='*.py' foo .", None),
            ("grep -r -e foo -- scripts", None),
            ("grep -d recurse foo .", "deny"),
            ("grep foo scripts/a.py", None),
            ("rg foo", "deny"),
            ("rg -g '*.tcl' foo", None),
            ("rg -g '*.rpt' foo", "deny"),
            ("rg --type py foo", None),
            ("rg foo scripts", None),
            ("git grep foo", "deny"),
            ("git grep foo -- '*.py'", None),
            ("ag foo", "deny"),
        ], self.bash)
        clean = dict(self.config, allowed_roots=self.config["allowed_roots"] + [self.clean])
        for cmd, expected in (("rg foo", None), ("grep -rn foo .", None)):
            with self.subTest(cmd=cmd):
                r = guard.decide({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                  "cwd": self.clean, "tool_input": {"command": cmd}},
                                 clean, self.env, self.clean)
                self.assertEqual(r, expected)
        small = dict(self.config, walk_max_entries=3)
        r = guard.decide({"hook_event_name": "PreToolUse", "tool_name": "Grep", "cwd": self.clean,
                          "tool_input": {"pattern": "x", "path": self.clean}}, small, self.env,
                         self.clean)
        self.assertEqual(r[0], "deny")
        self.assertIn("more than 3 entries", r[1])

    def test_second_pass_tools(self):
        self.assertEqual(self.tool("Grep", pattern="x", path=self.proj), "deny")
        self.assertEqual(self.tool("Grep", pattern="x", path=self.proj, glob="*.py"), None)
        self.assertEqual(self.tool("Grep", pattern="x", path=self.proj, type="py"), None)
        self.assertEqual(self.in_clean("Grep", pattern="x", path=self.clean), None)
        self.assertEqual(self.tool("WebSearch", query="x"), "ask")
        self.assertEqual(self.tool("WebFetch", url="https://example.com", prompt="x"), "ask")
        self.assertEqual(self.tool("mcp__claude_ai_Google_Slides__update_presentation"), None)
        self.assertEqual(self.tool("mcp__claude-artifacts__publish_version"), "ask")
        self.assertEqual(self.tool("Agent", prompt="x"), None)

    def test_malformed_raises(self):
        for payload in ([], {}, {"hook_event_name": "PreToolUse", "tool_name": "Read",
                                 "tool_input": {}},
                        {"hook_event_name": "PreToolUse", "tool_name": "Bash"},
                        {"hook_event_name": "UserPromptSubmit"}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                guard.decide(payload, self.config, self.env, self.proj)

    # ---- prompts ----------------------------------------------------------------
    def test_prompt(self):
        self.assertEqual(self.prompt(TIMING_TEXT), "block")
        self.assertEqual(self.prompt("#allow " + TIMING_TEXT), None)
        self.assertEqual(self.prompt("Why would slack (VIOLATED) show on a hold path?"), None)
        self.assertEqual(self.prompt("Write a Tcl script that reports the worst setup slack "
                                     "per path group\nfor every corner,\nand prints pass\nor "
                                     "fail.\nThanks."), None)
        r = guard.decide({"hook_event_name": "UserPromptSubmit", "prompt": TIMING_TEXT},
                         self.config, self.env, self.proj)
        self.assertIn("timing startpoint", r[1])
        self.assertIn("#allow ", r[1])

    # ---- command line -----------------------------------------------------------
    def run_cli(self, stdin):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.proj, HOME=self.home)
        start = time.perf_counter()
        proc = subprocess.run([sys.executable, GUARD], input=stdin, capture_output=True,
                              text=True, env=env, cwd=self.proj, timeout=30)
        return proc, time.perf_counter() - start

    def test_cli(self):
        proc, _ = self.run_cli("{not json")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("refusing", proc.stderr)

        deny = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.proj,
                "tool_input": {"command": "virtuoso -nograph"}}
        proc, _ = self.run_cli(json.dumps(deny))
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual(set(out), {"hookSpecificOutput"})
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("script", hso["permissionDecisionReason"])

        allow = dict(deny, tool_input={"command": "ls scripts"})
        proc, elapsed = self.run_cli(json.dumps(allow))
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        print("\nCLI call (allowed Bash): %.1f ms" % (elapsed * 1000), file=sys.stderr)

        big = os.path.join(self.tmp, "big")
        for k in range(5000):
            touch(os.path.join(big, "d%02d" % (k % 50), "f%04d.py" % k), "x = 1\n")
        env = dict(os.environ, CLAUDE_PROJECT_DIR=big, HOME=self.home)
        grep = dict(deny, cwd=big, tool_input={"command": "grep -rn foo ."})
        start = time.perf_counter()
        proc = subprocess.run([sys.executable, GUARD], input=json.dumps(grep), capture_output=True,
                              text=True, env=env, cwd=big, timeout=30)
        elapsed = time.perf_counter() - start
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))
        print("CLI call (grep -rn foo . over 5000 files): %.1f ms" % (elapsed * 1000),
              file=sys.stderr)

        block = {"hook_event_name": "UserPromptSubmit", "cwd": self.proj, "prompt": TIMING_TEXT}
        proc, _ = self.run_cli(json.dumps(block))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["decision"], "block")


if __name__ == "__main__":
    unittest.main(verbosity=1)
