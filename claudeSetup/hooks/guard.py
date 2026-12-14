#!/usr/bin/env python3
"""Claude Code hook that enforces the engineer-in-the-middle rules of CLAUDE.md.

Started for PreToolUse and UserPromptSubmit with one JSON object on stdin.
It refuses ("deny") or hands to the engineer ("ask") tool calls that would
start an EDA tool, touch NDA-protected files, leave the allowed directories,
reach the network or an external service, or commit, push or rewrite git
history; it blocks prompts that look like pasted tool output. All lists and
patterns are in guard_config.json next to this file.

This is a guard against accidental access, not a sandbox. It sees only the
text of a tool call: it cannot see what a script, Makefile or program does
once it runs, nor shell aliases, functions or paths computed at run time.
Any internal error fails closed: message on stderr, exit code 2.
"""
import fnmatch
import glob
import itertools
import json
import os
import re
import shlex
import sys

FILE_TOOLS = {"Read": "file_path", "Edit": "file_path", "Write": "file_path",
              "NotebookEdit": "notebook_path"}
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}
KEYWORDS = {"!", "{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while",
            "until", "for", "in", "case", "esac", "select", "function", "coproc"}
SHELL_FEEDERS = {"source", ".", "eval"}
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
OPTION_VALUE = re.compile(r"^(?:-{1,2}[\w\-]+=|[A-Za-z_]\w*=|-[A-Za-z](?=/))(.*)$", re.S)
REDIRECT = re.compile(r"^\d*[<>&]+\|?$")
CODE_CHARS = re.compile(r"[\s'\"(){}\[\],;=<>`|&]")
SUBWORD = re.compile(r"[^\s'\"(){}\[\],;=<>`|&]+")
GLOB_CHARS = re.compile(r"[*?\[]")
SED_LIKE = re.compile(r"^[sy]([/|#:,]).*\1.*\1[a-zA-Z0-9]*$")
HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([^\s'\"<>|&;()]+)\2")
PATH_START = ("/", "~", "./", "../")
SUBST = "_subst_"

R_EDA = ("The engineer runs every EDA tool ('{}'); the AI does not start or look for one. "
         "Write the command into a script for the engineer to run instead.")
R_SPAWN = ("This command starts the EDA tool '{}' from code; the engineer runs every EDA tool. "
           "Write the command into a script for the engineer to run instead.")
R_ENV = ("The command uses ${}, a protected PDK or tool installation root. Scripts refer to it "
         "by parameter and the engineer runs them; the AI does not list or read it.")
R_PROT = ("'{}' is protected material ({}); the AI does not open, list, search or copy it. Ask the "
          "engineer a question they can answer in their own words, or use synthetic data in a "
          "'synthetic' folder or the scratch directory.")
R_TREE = ("The search would read '{}', protected material ({}) in the searched tree. Restrict the "
          "search to code, e.g. --include='*.py' or -g '*.tcl', or to a source directory.")
R_TREE_BIG = ("The searched tree '{}' has more than {} entries, too many to check for protected "
              "files. Restrict the search to code, e.g. --include='*.py' or -g '*.tcl', or to a "
              "source directory.")
R_OUT_FILE = ("'{}' is outside the allowed roots. If it is needed, ask the engineer to add the path "
              "to allowed_roots in .claude/hooks/guard_config.json.")
R_OUT_BASH = ("The command refers to '{}', outside the allowed roots, so the engineer confirms it. "
              "If it is needed routinely, ask the engineer to add it to allowed_roots in "
              ".claude/hooks/guard_config.json.")
R_SELF = "'{}' belongs to the guard; the guard's own files change only with the engineer's confirmation."
R_NET = "'{}' reaches the network; nothing leaves the machine without the engineer's confirmation."
R_WEB = ("'{}' sends a request off the machine; nothing leaves the machine without the engineer's "
         "confirmation, and no design data, project details or tool output go into a query.")
R_MCP = ("'{}' is an external service; the approved external destination is the company Google "
         "Slides deck, so this needs the engineer's confirmation.")
R_GIT_DENY = ("History is never rewritten or force-pushed ('git {}'). Report the exact command for "
              "the engineer instead.")
R_GIT_ASK = "The engineer decides every commit, push and remote access ('git {}'); this needs confirmation."
R_CODE = " If this text is file content and not a command, write the file with the Write tool."
R_PROMPT = ("This prompt looks like pasted tool output (matched: {}). Protected content such as "
            "reports, logs and PDK data is not given to the AI: describe the result in your own words "
            "(a count, pass or fail, the name of a failing check), or resend the prompt starting with "
            "'{}' if the text is not protected.")


def under(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def in_code(hits):
    return [(d, r if r.endswith(R_CODE) else r + R_CODE) for d, r in hits]


def brace_expand(pattern):
    m = re.search(r"\{([^{}]*)\}", pattern)
    if not m:
        return [pattern]
    return [x for alt in m.group(1).split(",")
            for x in brace_expand(pattern[:m.start()] + alt + pattern[m.end():])]


def _read_bodies(text, i, pending):
    """Collect the heredoc bodies that start at text[i]; returns (next index, [lines per body])."""
    bodies = []
    for delim, strip_tabs in pending:
        lines = []
        while i < len(text):
            j = text.find("\n", i)
            j = len(text) if j < 0 else j
            line, i = text[i:j], j + 1
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                break
            lines.append(line)
        bodies.append(lines)
    return i, bodies


def _match_paren(text, i):
    """Index of the ')' closing the '(' at text[i]; quote- and heredoc-aware, len(text) if unbalanced."""
    depth, quote, j, pending = 0, None, i, []
    while j < len(text):
        ch = text[j]
        m = HEREDOC.match(text, j) if not quote and not text.startswith("<<<", j) else None
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"':
                j += 1
        elif m:
            pending.append((m.group(3), m.group(1) == "-"))
            j = m.end()
            continue
        elif ch == "\n" and pending:
            j, _ = _read_bodies(text, j + 1, pending)
            pending = []
            continue
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            j += 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return len(text)


def substitutions(text):
    """Inner texts of $(...) and `...` in a heredoc body with an unquoted delimiter."""
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text.startswith("$(", i):
            j = _match_paren(text, i + 1)
            out.append(text[i + 2:j])
            i = j + 1
        elif text[i] == "`":
            j = text.find("`", i + 1)
            j = len(text) if j < 0 else j
            out.append(text[i + 1:j])
            i = j + 1
        else:
            i += 1
    return out


def split_commands(text, out=None):
    """Split shell text into simple commands [(text, [(body lines, delimiter quoted)])].
    Quote-aware. Command and process substitutions become commands of their own because
    they run like the outer command; heredoc bodies stay with the command they feed, which
    decides whether they are commands, code or data."""
    out = [] if out is None else out
    cur, pending, bodies, quote, i, n = [], [], [], None, 0, len(text)

    def flush():
        nonlocal bodies
        if "".join(cur).strip():
            out.append(("".join(cur).strip(), bodies))
            bodies = []
        cur.clear()

    while i < n:
        c = text[i]
        if (quote == "'" and c != "'") or (quote == '"' and c not in "`$\\\""):
            cur.append(c)
            i += 1
        elif c == quote:
            quote = None
            cur.append(c)
            i += 1
        elif c == "\\":
            cur.append(text[i:i + 2])
            i += 2
        elif c == "`":
            j = text.find("`", i + 1)
            j = n if j < 0 else j
            split_commands(text[i + 1:j], out)
            cur.append(SUBST)
            i = j + 1
        elif text.startswith("$(", i) or (quote is None and c in "<>" and text.startswith("(", i + 1)):
            j = _match_paren(text, i + 1)
            split_commands(text[i + 2:j], out)
            cur.append(SUBST)
            i = j + 1
        elif quote == '"':
            cur.append(c)
            i += 1
        elif c in "'\"":
            quote = c
            cur.append(c)
            i += 1
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("<<", i) and not text.startswith("<<<", i) and HEREDOC.match(text, i):
            m = HEREDOC.match(text, i)
            body = []
            bodies.append((body, bool(m.group(2))))
            pending.append((m.group(3), m.group(1) == "-", body))
            cur.append(m.group(0))
            i = m.end()
        elif c == "\n":
            flush()
            i, filled = _read_bodies(text, i + 1, [(d, s) for d, s, _ in pending])
            for (_, _, body), lines in zip(pending, filled):
                body.extend(lines)
            pending = []
        elif c in ";|&()" and not (c in "&|" and (text[i - 1:i] in ("<", ">")
                                                 or text[i + 1:i + 2] == ">")):
            flush()
            i += 1
        else:
            cur.append(c)
            i += 1
    flush()
    return out


def tokenize(chunk):
    try:
        lex = shlex.shlex(chunk, posix=True, punctuation_chars="<>&|")
        lex.whitespace_split, lex.commenters = True, ""
        return list(lex)
    except ValueError:
        return chunk.split()


class Guard:
    def __init__(self, config, env, project_root, cwd):
        self.cfg, self.env = config, env
        self.project = os.path.realpath(project_root)
        self.cwd = self.orig_cwd = os.path.abspath(cwd or self.project)
        self.exts = {e.lower() for e in config["protected_extensions"]}
        self.compress = {e.lower() for e in config["compression_extensions"]}
        self.dirnames = {d.lower() for d in config["protected_dir_names"]}
        self.synthetic = {d.lower() for d in config["synthetic_dir_names"]}
        self.globs = [(g, p) for g in config["protected_paths"] for e in [self.expand(g)]
                      if "$" not in e for p in (e, e.replace("**/", ""))]
        self.env_roots = [(name, os.path.realpath(os.path.join(self.cwd, self.expand(env[name]))))
                          for name in config["protected_env_roots"] if env.get(name)]
        self.allowed, self.scratch, self.system = (
            self.roots(config[k]) for k in ("allowed_roots", "scratch_roots", "system_roots"))
        eda = config["eda_commands"]
        names = [x for group in eda.values() for x in group] if isinstance(eda, dict) else eda
        self.eda = {x.lower() for x in names}
        self.shells, self.text_cmds = set(config["shell_commands"]), set(config["text_commands"])
        self.hooks_dir = os.path.join(self.project, ".claude", "hooks")
        self.settings = {os.path.join(self.project, ".claude", f)
                         for f in ("settings.json", "settings.local.json")}

    def expand(self, s):
        s = s.replace("{project}", self.project)
        if s == "~" or s.startswith("~/"):
            s = self.env.get("HOME", os.path.expanduser("~")) + s[1:]
        elif s.startswith("~"):
            s = os.path.expanduser(s)
        return re.sub(r"\$\{(\w+)\}|\$(\w+)",
                      lambda m: self.env.get(m.group(1) or m.group(2), m.group(0)), s)

    def roots(self, entries):
        expanded = (self.expand(e) for e in entries)
        return [os.path.realpath(p) for p in expanded if p and "$" not in p and os.path.isabs(p)]

    # ---- path classification (rule A) --------------------------------------------
    def ext_of(self, name):
        name = name.lower()
        candidates = [name]
        last = os.path.splitext(name)[1]
        if last in self.compress or last[1:].isdigit():  # .gds.gz, run.log.1
            candidates.append(name[:-len(last)])
        for c in candidates:  # every dotted suffix, longest first, so .gds.gz entries also work
            i = c.find(".")
            while i >= 0:
                if c[i:] in self.exts:
                    return c[i:]
                i = c.find(".", i + 1)
        return None

    def exempt(self, real):
        """Scratch and the project's synthetic test data may carry protected extensions."""
        if any(under(real, r) for r in self.scratch):
            return True
        return under(real, self.project) and any(
            c.lower() in self.synthetic for c in os.path.relpath(real, self.project).split(os.sep))

    def name_hit(self, path, name, exempt):
        """Rules of section A that depend on one path component and the full path."""
        ext = None if exempt else self.ext_of(name)
        if ext:
            return "extension " + ext
        if name.lower() in self.dirnames:
            return "directory named '%s'" % name
        hit = next((g for g, p in self.globs if fnmatch.fnmatchcase(path, p)), None)
        if hit:
            return "protected_paths entry '%s'" % hit
        return next(("under $" + n for n, root in self.env_roots if under(path, root)), None)

    def protected(self, absp, real):
        exempt = self.exempt(real)
        for path in ((absp, real) if absp != real else (real,)):
            # every component: directory-format databases (.ndm, .nlib) hold plain-named files
            prefix = ""
            for comp in path.split("/")[1:]:
                prefix += "/" + comp
                why = self.name_hit(prefix, comp, exempt)
                if why:
                    return why
        return None

    def classify(self, raw):
        absp = os.path.normpath(os.path.join(self.cwd, self.expand(raw)))
        real = os.path.realpath(absp)
        why = self.protected(absp, real)
        if why:
            return "protected", why, real
        if not any(under(real, r) for r in self.allowed):
            return ("system" if any(under(real, r) for r in self.system) else "outside"), "", real
        if any(under(p, self.hooks_dir) or p in self.settings for p in (absp, real)):
            return "self", "", real
        return "ok", "", real

    def walk(self, top):
        """First protected entry below directory top as (path, reason); (top, None) if the tree
        is too large; None if clean. Depth-first in sorted order, so the result is deterministic."""
        real = os.path.realpath(top)
        if not os.path.isdir(real):
            return None
        why = self.protected(os.path.normpath(top), real)
        if why:
            return top, why
        prune, limit = set(self.cfg["walk_prune_dirs"]), self.cfg["walk_max_entries"]
        stack, count = [(real, self.exempt(real))], 0
        while stack:
            d, exempt = stack.pop()
            try:
                entries = sorted(os.scandir(d), key=lambda e: e.name)
            except OSError:
                continue
            subdirs = []
            for e in entries:
                count += 1
                if count > limit:
                    return top, None
                if e.is_symlink():
                    why = self.protected(e.path, os.path.realpath(e.path))
                else:
                    why = self.name_hit(e.path, e.name, exempt)
                if why:
                    return e.path, why
                if e.is_dir(follow_symlinks=False) and e.name not in prune:
                    subdirs.append((e.path, exempt or (e.name.lower() in self.synthetic
                                                       and under(e.path, self.project))))
            stack.extend(reversed(subdirs))
        return None

    def check_tree(self, top):
        hit = self.walk(top)
        if hit is None:
            return []
        if hit[1] is None:
            return [("deny", R_TREE_BIG.format(hit[0], self.cfg["walk_max_entries"]))]
        return [("deny", R_TREE.format(*hit))]

    # ---- file tools (rule B) ------------------------------------------------------
    def check_file(self, path, write):
        kind, why, real = self.classify(path)
        if kind == "protected":
            return [("deny", R_PROT.format(real, why))]
        if kind in ("outside", "system"):
            return [("deny", R_OUT_FILE.format(real))]
        if kind == "self" and write:
            return [("ask", R_SELF.format(real))]
        return []

    def pattern_hit(self, pattern, check_ext):
        for alt in brace_expand(pattern):
            for comp in alt.split("/"):
                if comp.lower() in self.dirnames:
                    return "directory named '%s'" % comp
                ext = check_ext and self.ext_of(comp)
                if ext:
                    return "extension " + ext
        return None

    def check_search(self, tool, ti):
        path = ti.get("path") or self.cwd
        if not isinstance(path, str):
            raise ValueError("%s: path is not a string" % tool)
        hits = self.check_file(path, False)
        real = self.classify(path)[2]
        check_ext = not self.exempt(real)
        pattern = ti.get("glob") if tool == "Grep" else ti.get("pattern")
        if tool == "Glob" and not isinstance(pattern, str):
            raise ValueError("Glob: pattern missing")
        if isinstance(pattern, str) and pattern:
            why = self.pattern_hit(pattern, check_ext)
            if why:
                hits.append(("deny", R_PROT.format(pattern, why)))
            if tool == "Glob" and pattern.startswith(("/", "~")):
                prefix = re.split(r"[*?\[{]", pattern, maxsplit=1)[0].rsplit("/", 1)[0] or "/"
                hits += self.check_file(prefix, False)
        ftype = ti.get("type")
        if tool == "Grep" and isinstance(ftype, str) and ftype and check_ext and self.ext_of("x." + ftype):
            hits.append(("deny", R_PROT.format("type " + ftype, "extension ." + ftype.lower())))
        if tool == "Grep" and not hits and not pattern and not ftype:
            hits += self.check_tree(real)  # an unrestricted search reads every file below path
        return hits

    # ---- Bash (rule C) ------------------------------------------------------------
    def check_bash(self, command, depth=0):
        entries = [(t, tokenize(t), b) for t, b in split_commands(command.replace("\\\n", " "))]
        words = [self.command_word(tokens)[1] for _, tokens, _ in entries]
        # a text heredoc becomes commands when the same command line feeds a shell
        fed = any(w in self.shells or w in SHELL_FEEDERS for w in words)
        hits = []
        for (text, tokens, bodies), word in zip(entries, words):
            hits += self.check_simple(text, tokens, depth)
            for lines, quoted in bodies:
                hits += self.check_body(word, "\n".join(lines), quoted, fed, depth)
        return hits

    def check_body(self, word, body, quoted, fed, depth):
        if word in self.text_cmds and not fed:
            subs = [] if quoted else substitutions(body)  # unquoted: $(...) runs
            hits = [h for s in subs for h in self.check_bash(s, depth + 1)]
        elif word in self.text_cmds or word in self.shells or word in SHELL_FEEDERS or not word:
            hits = self.check_bash(body, depth + 1)
        else:  # an interpreter (python3, tclsh, perl, ...) reads the body as code
            hits = self.spawn_env(body, True)
            hits += [h for w in self.code_words(body) for h in self.check_token(w, False)]
        return in_code(hits)

    def spawn_env(self, text, spawn):
        hits = []
        if spawn and any(m in text for m in self.cfg["spawn_markers"]):
            name = next((x for x in sorted(self.eda) if re.search(
                r"(?<![\w.\-])" + re.escape(x) + r"(?![\w.\-])", text, re.I)), None)
            if name:
                hits.append(("deny", R_SPAWN.format(name)))
        for name in self.cfg["protected_env_roots"]:
            if re.search(r"\$\{?!?" + re.escape(name) + r"(?!\w)", text):
                hits.append(("deny", R_ENV.format(name)))
        return hits

    def command_word(self, tokens):
        wrappers, i = self.cfg["wrappers"], 0
        while i < len(tokens):
            t = tokens[i]
            if ASSIGN.match(t) or t in KEYWORDS:
                i += 1
                continue
            if REDIRECT.match(t):
                i += 2
                continue
            base = os.path.basename(t).lower()
            spec = wrappers.get(base)
            if spec is None:
                return i, base
            i += 1
            while i < len(tokens) and tokens[i].startswith("-"):
                i += 1
                if tokens[i - 1] == "--":
                    break
                if tokens[i - 1] in spec.get("options_with_argument", []):
                    i += 1
            i += spec.get("positional", 0)
        return len(tokens), ""

    def check_git(self, tokens, start):
        """Returns hits, subcommand, index of its first argument, token indices of commit messages."""
        i = start
        while i < len(tokens) and tokens[i].startswith("-"):
            i += 2 if tokens[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
        if i >= len(tokens):
            return [], "", i, set()
        sub, rest, hits = tokens[i].lower(), tokens[i + 1:], []
        if sub in self.cfg["git_deny_subcommands"]:
            hits.append(("deny", R_GIT_DENY.format(sub)))
        if sub == "push":
            force = next((a for a in rest if a.startswith(("--force", "+"))
                          or (re.fullmatch(r"-[A-Za-z]+", a) and "f" in a)), None)
            if force:
                hits.append(("deny", R_GIT_DENY.format("push " + force)))
        if sub in self.cfg["git_ask_subcommands"]:
            hits.append(("ask", R_GIT_ASK.format(sub)))
        skip = set()
        for j, a in enumerate(rest, i + 1):
            if a.startswith("--message=") or re.fullmatch(r"-[A-Za-z]*m.+", a):
                skip.add(j)
            elif a == "--message" or re.fullmatch(r"-[A-Za-z]*m", a):
                skip.add(j + 1)
        return hits, sub, i + 1, skip

    def search_dirs(self, key, args):
        """Directories a recursive, unrestricted search reads ([] if restricted or not recursive)."""
        spec = self.cfg["search_commands"][key]
        rec, restricted, pattern_opt, pos, i = spec.get("always_recursive", False), False, False, [], 0
        with_arg, short_rec = set(spec.get("options_with_argument", [])), spec.get("recursive_short", "")
        while i < len(args):
            a, i = args[i], i + 1
            if a == "--":
                pos += args[i:]
                break
            if not a.startswith("-") or a == "-":
                pos.append(a)
                continue
            if a.startswith("--"):
                name, eq, val = a.partition("=")
                opts = [(name, val if eq else (args[i] if name in with_arg and i < len(args) else ""))]
                i += 1 if name in with_arg and not eq else 0
            else:  # a cluster of short options; one taking an argument ends it
                opts = []
                for k, ch in enumerate(a[1:], 2):
                    if ch in short_rec:
                        rec = True
                    if "-" + ch in with_arg:
                        val = a[k:] or (args[i] if i < len(args) else "")
                        i += 0 if a[k:] else 1
                        opts.append(("-" + ch, val))
                        break
                    opts.append(("-" + ch, ""))
            for name, val in opts:
                rec = rec or name in spec.get("recursive_options", []) or (
                    name in ("-d", "--directories") and val == "recurse")
                restricted = restricted or name in spec.get("restrict_options", [])
                pattern_opt = pattern_opt or name in spec.get("pattern_options", [])
        paths = pos if pattern_opt else pos[1:]
        if not rec or restricted:
            return []
        dirs = [p for p in paths if os.path.isdir(os.path.join(self.cwd, self.expand(p)))]
        return dirs if paths else [self.cwd]

    def shell_words(self, tok):
        """Path candidates of a plain shell word: strict, a bare drc.rpt or a glob counts."""
        return [tok] if (tok.startswith(PATH_START) or tok in (".", "..") or self.pathlike(tok)
                         or GLOB_CHARS.search(tok)) else []

    def code_words(self, tok):
        """Path candidates inside code or quoted text: a word without '/' counts only if it has a
        protected extension and exists or is a glob, so np.sum or math.log are not files."""
        if os.path.lexists(os.path.join(self.cwd, tok)):
            return [tok]
        out = []
        for w in SUBWORD.findall(tok):
            if w.startswith("~") or ("/" in w and "://" not in w):
                if not (re.search(r"[\^$\\|+]", w) and not os.path.lexists(os.path.join(self.cwd, w))):
                    out.append(w)
            elif self.ext_of(w) and (GLOB_CHARS.search(w) or os.path.lexists(os.path.join(self.cwd, w))):
                out.append(w)
        return out

    def pathlike(self, w):
        return (w.startswith(PATH_START) or ("/" in w and "://" not in w)
                or bool(self.ext_of(w.rsplit("/", 1)[-1])))

    def check_simple(self, text, tokens, depth):
        idx, word = self.command_word(tokens)
        if word in self.eda:
            return [("deny", R_EDA.format(word))]
        readonly_word = word in self.cfg["readonly_commands"]
        hits = self.spawn_env(text, not (word in self.text_cmds or readonly_word or word == "git"))
        pip = any(t == "-m" and u in ("pip", "pip3") for t, u in zip(tokens[idx:], tokens[idx + 1:]))
        if word in self.cfg["network_commands"] or (re.fullmatch(r"python[\d.]*", word) and pip):
            hits.append(("ask", R_NET.format(word)))
        sub, args_at, skip, code = "", idx + 1, set(), set()
        if word == "git":
            git_hits, sub, args_at, skip = self.check_git(tokens, idx + 1)
            hits += git_hits
        if word in self.shells:
            for j in range(idx + 1, len(tokens) - 1):
                if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", tokens[j]):
                    hits += self.check_bash(tokens[j + 1], depth + 1)
                    skip.add(j + 1)
                    break
        elif word == "eval":
            hits += self.check_bash(" ".join(tokens[idx + 1:]), depth + 1)
            skip.update(range(idx + 1, len(tokens)))
        else:  # python3 -c, perl -e, ... take code
            code = {j + 1 for j in range(idx + 1, len(tokens) - 1)
                    if re.fullmatch(r"-[A-Za-z]*[ce]", tokens[j])}
        readonly = readonly_word or (word == "git" and sub in self.cfg["readonly_git_subcommands"])
        for i, tok in enumerate(tokens):
            if i in skip or REDIRECT.match(tok) or tok == SUBST:
                continue
            write = i > 0 and REDIRECT.match(tokens[i - 1]) and ">" in tokens[i - 1]
            m = OPTION_VALUE.match(tok)
            val = self.expand(m.group(1) if m else tok)  # ${VAR} would otherwise look like code
            if i in code or (CODE_CHARS.search(val) and not val.startswith(PATH_START)):
                hits += in_code([h for w in self.code_words(val)
                                 for h in self.check_token(w, readonly and not write)])
            else:
                for cand in self.shell_words(val):
                    hits += self.check_token(cand, readonly and not write)
        key = "git grep" if sub == "grep" else word
        if key in self.cfg["search_commands"]:
            for d in self.search_dirs(key, tokens[args_at:]):
                hits += self.check_tree(os.path.join(self.cwd, self.expand(d)))
        if word in ("cd", "pushd", "popd"):  # later simple commands resolve against the new directory
            args = [t for t in tokens[idx + 1:] if not t.startswith("-") or t == "-"]
            if word == "popd" or not args or args[0] == "-":
                self.cwd = self.orig_cwd
            else:
                self.cwd = os.path.normpath(os.path.join(self.cwd, self.expand(args[0])))
        return hits

    def token_hits(self, path, readonly):
        kind, why, real = self.classify(path)
        if kind == "protected":
            return [("deny", R_PROT.format(real, why))]
        if kind == "outside":
            return [("ask", R_OUT_BASH.format(real))]
        if kind == "self" and not readonly:
            return [("ask", R_SELF.format(real))]
        return []

    def check_token(self, cand, readonly):
        exp = self.expand(cand)
        full = os.path.join(self.cwd, exp)
        if (not exp.startswith("/") and (re.search(r"[\^$\\()|+]", exp) or SED_LIKE.match(exp))
                and not os.path.lexists(full) and under(os.path.realpath(full), self.project)):
            return []  # a sed or regex expression, not a file
        if exp.startswith("/") and not os.path.lexists("/" + exp.split("/")[1]):
            return []  # e.g. the sed address /^def /p: no such top-level directory
        hits = self.token_hits(exp, readonly)
        if GLOB_CHARS.search(exp):  # the shell expands it: check what it would expand to
            pattern = exp if exp.startswith("/") else glob.escape(self.cwd) + "/" + exp
            for match in itertools.islice(glob.iglob(pattern), self.cfg["glob_max_matches"]):
                hits += self.token_hits(match, readonly)
                if any(d == "deny" for d, _ in hits):
                    break
        return hits

    def check_tool(self, tool, ti):
        if tool in FILE_TOOLS:
            path = ti.get(FILE_TOOLS[tool])
            if not isinstance(path, str) or not path:
                raise ValueError("%s: %s missing" % (tool, FILE_TOOLS[tool]))
            return self.check_file(path, tool in WRITE_TOOLS)
        if tool in ("Grep", "Glob"):
            return self.check_search(tool, ti)
        if tool == "Bash":
            if not isinstance(ti.get("command"), str):
                raise ValueError("Bash: command missing")
            return self.check_bash(ti["command"])
        if tool in self.cfg["external_ask_tools"]:
            return [("ask", R_WEB.format(tool))]
        if tool.startswith("mcp__") and not tool.startswith(tuple(self.cfg["external_allowed_prefixes"])):
            return [("ask", R_MCP.format(tool))]
        return []


def check_prompt(prompt, cfg):
    prefix = cfg["prompt_override_prefix"]
    if prompt.lstrip().startswith(prefix) or len(prompt.splitlines()) < cfg["prompt_min_lines"]:
        return None
    labels = []
    for p in cfg["prompt_patterns"]:
        flags = sum({"i": re.I, "m": re.M, "s": re.S}[ch] for ch in set(p.get("flags", "")))
        if p["label"] not in labels and re.search(p["regex"], prompt, flags):
            labels.append(p["label"])
    if len(labels) >= cfg["prompt_min_hits"]:
        return "block", R_PROMPT.format(", ".join(labels), prefix)
    return None


def decide(payload, config, env, project_root):
    """Return ("deny"|"ask"|"block", reason) or None to let the call through."""
    if not isinstance(payload, dict):
        raise ValueError("hook input is not a JSON object")
    event = payload.get("hook_event_name")
    if event == "UserPromptSubmit":
        if not isinstance(payload.get("prompt"), str):
            raise ValueError("UserPromptSubmit: prompt missing")
        return check_prompt(payload["prompt"], config)
    if event != "PreToolUse":
        if not isinstance(event, str):
            raise ValueError("hook_event_name missing")
        return None
    tool, ti = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(tool, str) or not isinstance(ti, dict):
        raise ValueError("PreToolUse: tool_name or tool_input missing")
    hits = Guard(config, env, project_root, payload.get("cwd") or project_root).check_tool(tool, ti)
    for level in ("deny", "ask"):
        reasons = [r for d, r in hits if d == level]
        if reasons:
            return level, reasons[0]
    return None


def main():
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "guard_config.json"), encoding="utf-8") as f:
            config = json.load(f)
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        env = dict(os.environ)
        result = decide(payload, config, env,
                        env.get("CLAUDE_PROJECT_DIR") or os.path.dirname(os.path.dirname(here)))
    except Exception as exc:  # fail closed on anything unexpected
        print("guard.py: %s: %s (refusing the call)" % (type(exc).__name__, exc), file=sys.stderr)
        return 2
    if result:
        kind, reason = result
        if kind == "block":
            out = {"decision": "block", "reason": reason}
        else:
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": kind,
                                          "permissionDecisionReason": reason}}
        sys.stdout.write(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
