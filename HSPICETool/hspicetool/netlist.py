"""
netlist.py -- read, scan and rewrite a schematic-only HSPICE netlist (no Qt).

scan(path)          -> Netlist: title, instances by element letter, nodes, .GLOBAL nodes, top-level
                       .PARAMs, .SUBCKT/.MACRO definitions (lazy hierarchy via children()),
                       .INCLUDE/.LIB/.HDL/.VEC references, every control statement, warnings.
lib_sections(path)  -> section names defined in a library file (.LIB name ... .ENDL), streamed.
rewrite_body(...)   -> (text, report): the netlist text for embedding into a generated deck.
tokenize(text)      -> statement tokens (quotes, braces and parentheses kept whole, `a = b` -> `a=b`).

Parsing rules follow the HSPICE netlist rules (reference section H): the first line of the top
file is the title; `+` continues a statement (comment and blank lines may sit in between), and
so does a trailing ` \\` or ` \\\\`; `*` starts a comment line; `$` starts an in-line comment
when it follows whitespace, a comma or a number; names compare case-insensitively.
The engineer's file is never modified.
"""
import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "scan", "lib_sections", "rewrite_body", "tokenize", "split_kv", "strip_comment", "wrap_line",
    "read_text_lines", "Netlist", "Instance", "SubcktDef", "FileRef", "Statement", "ParamDef",
    "Child", "Change", "NetlistError", "STRIP_PREFIX", "OWNED_OPTION_KEYS", "GROUND_NAMES",
    "MAX_LINE",
]

MAX_INCLUDE_BYTES = 5 * 1024 * 1024
MAX_INCLUDE_DEPTH = 8
MAX_LINE = 1000                       # generated lines longer than this are wrapped with `+`
STRIP_PREFIX = "*HSPICETool* "
GROUND_NAMES = ("0", "gnd", "gnd!", "ground", "!gnd")

# .OPTION keys the tool always owns (output format); deck.py adds the keys it sets itself.
OWNED_OPTION_KEYS = ("post", "post_version", "probe", "psf", "csdf", "wdf", "artist", "measform")

# statements that are output/control commands besides the analyses of the registry
OUTPUT_KEYWORDS = (".probe", ".print", ".plot", ".graph", ".lprint", ".measure", ".meas",
                   ".temp", ".temperature")
OPTION_KEYWORDS = (".option", ".options", ".opt", ".opts")
PARAM_KEYWORDS = (".param", ".parameter", ".parameters")
INCLUDE_KEYWORDS = (".include", ".inc", ".incl")
REF_KEYWORDS = INCLUDE_KEYWORDS + (".lib", ".hdl", ".vec")

# reserved words of independent sources and port elements (end of the node list)
_SOURCE_WORDS = {"dc", "ac", "aci", "am", "exp", "pat", "pe", "pl", "pu", "pulse", "pwl", "r", "rd",
                 "sffm", "sin", "hb", "hbac", "snac", "vmrf", "lfsr", "port"}
# 2-node elements whose rest is a value or a control specification
_TWO_NODE = set("rclvifheg")
_E_G_WORDS = {"vcvs", "vccs", "poly", "vol", "cur", "delay", "opamp", "and", "or", "nand", "nor",
              "pwl", "npwl", "ppwl", "distribution", "laplace", "pole", "freq", "foster", "transformer",
              "cccs", "ccvs", "vcr", "vcch", "noise"}
_NUMLIKE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?[A-Za-z]*$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class NetlistError(Exception):
    """A netlist cannot be read; the message names the file and the reason."""


# ======================================================================== low-level text helpers
def read_text_lines(path):
    """Physical lines of a file: bytes decoded as UTF-8 with errors='replace', CR/LF/CRLF endings."""
    with open(str(path), "rb") as fh:
        data = fh.read()
    text = data.decode("utf-8", errors="replace")
    lines = re.split(r"\r\n|\r|\n", text)
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def strip_comment(line):
    """Code part of a line: the text before an HSPICE `$` in-line comment (not inside quotes).

    `$` starts a comment at the line start, after whitespace or a comma, or right after a number
    (`.PARAM a=1k$c` -> `a=1k`); inside a name (`net$1`) it is a normal character.
    """
    quote = None
    for idx, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "{":
            quote = "}"
        elif ch == "$":
            prev = line[:idx]
            if not prev or prev[-1] in " \t,":
                return prev
            word = re.search(r"[^\s,=(]*$", prev).group(0)
            if _NUMLIKE.match(word):
                return prev
    return line


def _raw_tokens(text, group_parens=True):
    """Split at whitespace/commas outside quotes, braces (and parentheses); `=` is its own token."""
    toks, cur = [], []
    depth, quote = 0, None

    def flush():
        if cur:
            toks.append("".join(cur))
            del cur[:]

    for ch in text:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch == "{":
            quote = "}"
            cur.append(ch)
        elif ch in "([" and group_parens:
            depth += 1
            cur.append(ch)
        elif ch in ")]" and group_parens and depth:
            depth -= 1
            cur.append(ch)
        elif depth == 0 and (ch.isspace() or ch == ","):
            flush()
        elif depth == 0 and ch == "=":
            flush()
            toks.append("=")
        else:
            cur.append(ch)
    flush()
    return toks, (depth == 0 and quote is None)


def tokenize(text):
    """Tokens of one statement (logical line, comments already removed).

    Quoted expressions ('...', "...", {...}), parenthesised groups (`v(a, b)`, `PULSE(0 1 ..)`) and
    RF index groups (`v(out)[1,-1]`) are single tokens; commas outside them separate like blanks; `name = value` becomes `name=value`.
    Unbalanced parentheses fall back to a split that only honours quotes.
    """
    toks, ok = _raw_tokens(text)
    if not ok:
        toks, _ = _raw_tokens(text, group_parens=False)
    out = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "=" and out:
            if i + 1 < len(toks) and toks[i + 1] != "=":
                out[-1] = out[-1] + "=" + toks[i + 1]
                i += 2
            else:
                out[-1] = out[-1] + "="
                i += 1
            continue
        out.append(t)
        i += 1
    return out


def balanced(text):
    """True when quotes, braces and parentheses of a statement are balanced."""
    return _raw_tokens(text)[1]


def split_kv(tok):
    """('key', 'value') for a `key=value` token (first `=` outside quotes/parentheses), else None."""
    depth, quote = 0, None
    for i, ch in enumerate(tok):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "{":
            quote = "}"
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == "=" and depth == 0:
            if i == 0 or tok[i - 1] in "<>!" or tok[i + 1:i + 2] == "=":
                return None
            return tok[:i], tok[i + 1:]
    return None


def unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


def _chunks(line):
    """Original-text pieces of a line split at blanks outside quotes, braces and parentheses."""
    out, cur, depth, quote = [], [], 0, None
    for ch in line:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "{":
            quote = "}"
        elif ch in "([":
            depth += 1
        elif ch in ")]" and depth:
            depth -= 1
        elif ch.isspace() and depth == 0:
            if cur:
                out.append("".join(cur))
                cur = []
            continue
        cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def wrap_line(line, limit=MAX_LINE):
    """Lines of at most `limit` characters, cut at token boundaries and continued with `+ `.

    Comment lines and short lines are returned unchanged; a single token longer than the limit
    stays on its own line (the caller may report it). Leading blanks are dropped when wrapping.
    Cuts are made only outside quotes, braces and parentheses, and never inside a `$` comment:
    the comment stays at the end of the last line.
    """
    if len(line) <= limit or line.lstrip().startswith("*"):
        return [line]
    code = strip_comment(line)
    comment = line[len(code):]
    pieces = _chunks(code)
    out, cur = [], ""
    for p in pieces:
        if not cur:
            cur = p if not out else "+ " + p
        elif len(cur) + 1 + len(p) <= limit:
            cur += " " + p
        else:
            out.append(cur)
            cur = "+ " + p
    if cur:
        out.append(cur)
    if comment.strip():
        if out:
            out[-1] = out[-1].rstrip() + " " + comment.strip()
        else:
            out = [comment.strip()]
    return out


def _is_ground(node):
    return node.lower() in GROUND_NAMES


def _is_numeric(tok):
    return bool(_NUMLIKE.match(tok))


# ======================================================================== data model
@dataclass
class Instance:
    """One element line. `model` = model / subcircuit name (M, X, D, Q, J, S, U), or ''."""
    name: str
    letter: str
    nodes: list
    model: str = ""
    params: list = field(default_factory=list)     # [(key as written, value text)]
    value: str = ""                                # remaining positional text (source spec, R value ...)
    raw: str = ""
    file: str = ""
    line: int = 0
    conditional: bool = False
    owner: str = ""                                # subckt name ('' = top level)
    kind: str = "element"                          # 'element' | 'other' (unknown letter)

    def param(self, key, default=None):
        k = key.lower()
        for name, val in self.params:
            if name.lower() == k:
                return val
        return default

    @property
    def port(self):
        """port= number of a P element (int) or None."""
        v = self.param("port")
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None


@dataclass
class SubcktDef:
    name: str
    ports: list
    params: list = field(default_factory=list)     # [(name, default text)]
    instances: list = field(default_factory=list)
    internal_nodes: list = field(default_factory=list)
    nested: dict = field(default_factory=dict)     # lower name -> SubcktDef defined inside
    parent: object = None
    file: str = ""
    line: int = 0
    macro: bool = False


@dataclass
class FileRef:
    kind: str            # 'include' | 'lib' | 'hdl' | 'vec'
    text: str            # path text as written (quotes removed)
    path: str            # resolved absolute path
    exists: bool
    section: str = ""    # .LIB section
    file: str = ""
    line: int = 0
    followed: bool = False


@dataclass
class Statement:
    keyword: str         # lower case with the dot, e.g. '.tran'
    text: str            # logical text (comments removed, continuations joined)
    file: str
    line: int
    in_subckt: str = ""
    conditional: bool = False


@dataclass
class ParamDef:
    name: str
    value: str
    file: str
    line: int
    conditional: bool = False


@dataclass
class Child:
    """One entry of the lazy hierarchy: path = 'x1.x2.m3' or 'x1.net'."""
    path: str
    kind: str            # 'instance' | 'node'
    name: str
    instance: object = None
    expandable: bool = False


@dataclass
class Change:
    """One line of the rewrite report: nothing in the body changes without an entry here."""
    line: int
    action: str          # 'title' | 'removed' | 'commented' | 'rewritten' | 'moved' | 'error' | 'warning' | 'note'
    reason: str
    text: str = ""
    file: str = ""

    def __str__(self):
        where = ("%s:%d" % (os.path.basename(self.file), self.line)) if self.file else ("line %d" % self.line)
        return "%s: %s -- %s%s" % (where, self.action, self.reason, (": " + self.text) if self.text else "")


@dataclass
class _Logical:
    kind: str                   # 'title' | 'blank' | 'comment' | 'stmt'
    lines: list                 # physical line indices (0-based) of the statement itself
    inside: list = field(default_factory=list)    # comment/blank lines between its continuation lines
    code: str = ""              # joined code text (statement only)
    keyword: str = ""
    depth: int = 0              # subckt nesting depth at the statement
    in_data: bool = False
    in_libdef: bool = False
    cond: bool = False

    @property
    def first(self):
        return self.lines[0]


class Netlist(object):
    """Result of scan(): read-only view of the netlist for the GUI pickers and the deck writer."""

    def __init__(self, path):
        self.path = str(path)
        self.dir = os.path.dirname(self.path)
        self.title = ""
        self.lines = []             # physical lines of the top file
        self.logicals = []          # _Logical of the top file (for rewrite_body)
        self.instances = []         # top-level instances (top file and followed includes)
        self.subckts = OrderedDict()   # lower name -> SubcktDef (nested ones too; first wins)
        self.nodes = []
        self.globals = []
        self.params = OrderedDict()    # lower name -> ParamDef (top level; last definition wins)
        self.models = []            # .MODEL names
        self.refs = []
        self.statements = []
        self.warnings = []          # (file, line, text)
        self.files = []             # files read (top first)
        self.end_line = None        # 1-based line of the first .END in the top file
        self.after_end = []         # 1-based lines with content after .END

    # ---- pickers
    def by_letter(self, letter):
        letter = letter.lower()
        return [i for i in self.instances if i.letter == letter]

    def sources(self, kind="vi"):
        return [i for i in self.instances if i.letter in kind]

    def ports(self):
        return self.by_letter("p")

    def mosfets(self):
        return self.by_letter("m")

    def subckt_calls(self):
        return self.by_letter("x")

    def instance(self, name):
        """Top-level instance by name (case-insensitive) or None."""
        k = name.lower()
        for i in self.instances:
            if i.name.lower() == k:
                return i
        return None

    def find_subckt(self, name, scope=None):
        """Definition visible from `scope` (a SubcktDef or None = top): nested ones first."""
        k = name.lower()
        d = scope
        while d is not None:
            if k in d.nested:
                return d.nested[k]
            d = d.parent
        return self.subckts.get(k)

    def children(self, path=""):
        """Children of a hierarchical path ('' = top level): instances and internal nodes.

        children('x1') lists 'x1.m3', 'x1.x2', 'x1.net', ...; unknown paths give []. Lazy: one
        level per call, so recursive definitions cannot loop.
        """
        if not path:
            insts, nodes, scope = self.instances, self.nodes, None
            prefix = ""
        else:
            scope = None
            container = self.instances
            for part in path.split("."):
                inst = next((i for i in container if i.name.lower() == part.lower()), None)
                if inst is None or inst.letter != "x":
                    return []
                d = self.find_subckt(inst.model, scope)
                if d is None:
                    return []
                scope, container = d, d.instances
            insts, nodes = scope.instances, scope.internal_nodes
            prefix = path + "."
        out = []
        for i in insts:
            exp = i.letter == "x" and self.find_subckt(i.model, scope) is not None
            out.append(Child(prefix + i.name, "instance", i.name, i, exp))
        for n in nodes:
            out.append(Child(prefix + n, "node", n))
        return out


# ======================================================================== logical lines
def _logical_lines(lines, top):
    """Group physical lines into statements, comments, blanks (and the title for a top file)."""
    out = []
    cur = None          # open statement
    held = []           # comment/blank lines after `cur`, waiting for a possible `+` line
    backslash = False
    in_data = False

    def code_of(idx, cont):
        c = strip_comment(lines[idx])
        if cont:
            s = c.lstrip()
            c = s[1:] if s.startswith("+") else c
        return c

    def ends_backslash(c):
        return bool(re.search(r"\s\\\\?\s*$", c))

    def add_code(lg, c):
        c2 = re.sub(r"\s\\\\?\s*$", " ", c) if ends_backslash(c) else c
        lg.code = (lg.code + " " + c2.strip()).strip()

    def flush_held():
        for h in held:
            out.append(_Logical(h[1], [h[0]]))
        del held[:]

    for idx, raw in enumerate(lines):
        if top and idx == 0:
            out.append(_Logical("title", [0], code=raw))
            continue
        s = raw.strip()
        if backslash and cur is not None:
            cur.lines.append(idx)
            c = strip_comment(raw)
            add_code(cur, c)
            backslash = ends_backslash(c)
            continue
        if in_data and cur is not None and not re.match(r"(?i)^\.enddata\b", s):
            if s and not s.startswith("*"):
                cur.lines.append(idx)
                c = code_of(idx, s.startswith("+"))
                cur.code = (cur.code + " " + c.strip()).strip()
            else:
                cur.inside.append(idx)
            continue
        if not s:
            held.append((idx, "blank"))
            continue
        if s.startswith("*"):
            held.append((idx, "comment"))
            continue
        if s.startswith("+") and cur is not None:
            cur.inside.extend(h[0] for h in held)
            del held[:]
            cur.lines.append(idx)
            c = code_of(idx, True)
            add_code(cur, c)
            backslash = ends_backslash(c)
            continue
        flush_held()
        cur = _Logical("stmt", [idx])
        c = code_of(idx, False)
        add_code(cur, c)
        backslash = ends_backslash(c)
        out.append(cur)
        first = cur.code.split(None, 1)[0].lower() if cur.code else ""
        if first == ".data":
            in_data = True
        elif first == ".enddata":
            in_data = False
    flush_held()
    for lg in out:
        if lg.kind == "stmt":
            lg.keyword = lg.code.split(None, 1)[0].lower() if lg.code else ""
    return out


# ======================================================================== scanner
class _State(object):
    def __init__(self, nl):
        self.nl = nl
        self.stack = []            # open SubcktDef
        self.cond = 0              # .IF depth
        self.libdef = None         # open .LIB definition name
        self.protect = 0
        self.visited = set()
        self.topnodes = OrderedDict()
        self.seen_names = {}       # (owner lower, name lower) -> (file, line)


def _warn(st, file, line, text):
    st.nl.warnings.append((file, line, text))


def _parse_element(tokens, file, line, cond, owner):
    name = tokens[0]
    letter = name[0].lower()
    pos, params, after = [], [], []
    for t in tokens[1:]:
        kv = split_kv(t)
        if kv is not None and kv[0] and kv[0][0] not in "'\"(":
            params.append((kv[0], kv[1]))
        elif params:
            after.append(t)
        else:
            pos.append(t)
    inst = Instance(name, letter, [], params=params, raw=" ".join(tokens), file=file, line=line,
                    conditional=cond, owner=owner)
    if letter == "x":
        if pos:
            inst.model, inst.nodes = pos[-1], pos[:-1]
        inst.value = " ".join(after)
    elif letter in "mqjs":
        rest = list(pos)
        while len(rest) > 1 and _is_numeric(rest[-1]) and letter != "s":
            rest.pop()                      # trailing area / L W positional values
        if rest:
            inst.model, inst.nodes = rest[-1], rest[:-1]
        inst.value = " ".join(pos[len(rest):] + after)
    elif letter == "d":
        inst.nodes = pos[:2]
        inst.model = pos[2] if len(pos) > 2 else ""
        inst.value = " ".join(pos[3:] + after)
    elif letter == "k":
        inst.value = " ".join(pos + after)
    elif letter == "p":
        nodes = []
        for t in pos:
            if t.lower() in _SOURCE_WORDS or _is_numeric(t) and len(nodes) >= 2 or len(nodes) >= 3:
                break
            nodes.append(t)
        inst.nodes = nodes
        inst.value = " ".join(pos[len(nodes):] + after)
    elif letter in _TWO_NODE:
        inst.nodes = pos[:2]
        rest = pos[2:]
        if letter in "eg" and len(rest) >= 3 and rest[0].lower() not in _E_G_WORDS \
                and not _is_numeric(rest[0]):
            inst.nodes = pos[:4]            # linear controlled source: in+ in-
            rest = pos[4:]
        inst.value = " ".join(rest + after)
        if letter in "rc" and rest and not _is_numeric(rest[0]) and rest[0][0] not in "'\"{(" \
                and len(rest) > 1:
            inst.model = rest[0]
    elif letter in "tuwb":
        inst.nodes = pos
        inst.value = " ".join(after)
    else:
        inst.kind = "other"
        inst.nodes = pos
        inst.value = " ".join(after)
    return inst


def _resolve(text, base_dir):
    p = os.path.expanduser(text) if text.startswith("~") else text
    if not os.path.isabs(p):
        p = os.path.join(base_dir, p)
    return os.path.normpath(os.path.abspath(p))


def _add_ref(st, kind, toks, file, line, base_dir):
    if len(toks) < 2:
        _warn(st, file, line, "%s without a file name" % toks[0])
        return None
    text = unquote(toks[1])
    if not text:
        _warn(st, file, line, "%s with an empty file name" % toks[0])
        return None
    path = _resolve(text, base_dir)
    ref = FileRef(kind, text, path, os.path.isfile(path), file=file, line=line)
    if kind == "lib":
        ref.section = toks[2] if len(toks) > 2 else ""
    st.nl.refs.append(ref)
    return ref


def _scan_file(st, path, top, depth):
    nl = st.nl
    real = os.path.realpath(path)
    st.visited.add(real)
    lines = read_text_lines(path)
    nl.files.append(path)
    if top:
        nl.lines = lines
        nl.title = lines[0] if lines else ""
    base_dir = os.path.dirname(path)
    logicals = _logical_lines(lines, top)
    if top:
        nl.logicals = logicals
    ended = False
    for lg in logicals:
        if lg.kind != "stmt":
            continue
        line = lg.first + 1
        if ended:
            if top:
                nl.after_end.append(line)
            continue
        lg.depth = len(st.stack)
        lg.cond = st.cond > 0
        lg.in_libdef = st.libdef is not None
        code = lg.code
        if not code:
            continue
        if not balanced(code):
            _warn(st, path, line, "unbalanced quotes or parentheses: " + code[:80])
        toks = tokenize(code)
        if not toks:
            continue
        kw = toks[0].lower()
        owner = st.stack[-1].name if st.stack else ""
        if kw.startswith("."):
            nl.statements.append(Statement(kw, code, path, line, owner, st.cond > 0))
            if kw == ".data":
                lg.in_data = True
            if kw == ".end":
                if top:
                    nl.end_line = line
                ended = True
                continue
            if kw in (".subckt", ".macro"):
                if len(toks) < 2:
                    _warn(st, path, line, "%s without a name" % toks[0])
                    continue
                ports, dparams = [], []
                for t in toks[2:]:
                    kv = split_kv(t)
                    if kv:
                        dparams.append(kv)
                    elif t.lower() in ("params:", "param:"):
                        continue
                    elif not dparams:
                        ports.append(t)
                d = SubcktDef(toks[1], ports, dparams, file=path, line=line, macro=(kw == ".macro"))
                key = toks[1].lower()
                if st.stack:
                    d.parent = st.stack[-1]
                    st.stack[-1].nested.setdefault(key, d)
                if key in nl.subckts:
                    if not st.stack:
                        _warn(st, path, line, "subcircuit %s defined again (first definition at %s:%d is used)"
                              % (toks[1], os.path.basename(nl.subckts[key].file), nl.subckts[key].line))
                else:
                    nl.subckts[key] = d
                st.stack.append(d)
                continue
            if kw in (".ends", ".eom"):
                if not st.stack:
                    _warn(st, path, line, "%s without an open .SUBCKT" % toks[0])
                else:
                    d = st.stack.pop()
                    _finish_subckt(d, nl)
                continue
            if kw == ".if":
                st.cond += 1
                continue
            if kw == ".endif":
                st.cond = max(0, st.cond - 1)
                continue
            if kw in (".prot", ".protect"):
                st.protect += 1
                continue
            if kw in (".unprot", ".unprotect"):
                st.protect = max(0, st.protect - 1)
                continue
            if kw == ".endl":
                st.libdef = None
                continue
            if kw == ".lib":
                if len(toks) == 2 and toks[1][0] not in "'\"":
                    st.libdef = toks[1]            # definition: .LIB name ... .ENDL
                    continue
                ref = _add_ref(st, "lib", toks, path, line, base_dir)
                if ref is not None and not ref.section:
                    _warn(st, path, line, ".LIB call without a section name")
                continue
            if kw in INCLUDE_KEYWORDS:
                ref = _add_ref(st, "include", toks, path, line, base_dir)
                if ref is None or st.libdef is not None:
                    continue
                if not ref.exists:
                    _warn(st, path, line, "include file not found: " + ref.path)
                elif os.path.realpath(ref.path) in st.visited:
                    _warn(st, path, line, "include cycle or repeated include not followed: " + ref.path)
                elif depth + 1 > MAX_INCLUDE_DEPTH:
                    _warn(st, path, line, "include depth > %d, not followed: %s" % (MAX_INCLUDE_DEPTH, ref.path))
                elif os.path.getsize(ref.path) > MAX_INCLUDE_BYTES:
                    _warn(st, path, line, "include file larger than 5 MB, not scanned: " + ref.path)
                else:
                    ref.followed = True
                    try:
                        _scan_file(st, ref.path, False, depth + 1)
                    except OSError as e:
                        _warn(st, path, line, "cannot read include file %s: %s" % (ref.path, e))
                continue
            if kw in (".hdl", ".vec"):
                _add_ref(st, kw[1:], toks, path, line, base_dir)
                continue
            if kw == ".global":
                for t in toks[1:]:
                    if t.lower() not in (g.lower() for g in nl.globals):
                        nl.globals.append(t)
                continue
            if kw == ".model" and len(toks) > 1:
                nl.models.append(toks[1])
                continue
            if kw in PARAM_KEYWORDS and not st.stack and st.libdef is None:
                for t in toks[1:]:
                    kv = split_kv(t)
                    if kv:
                        nl.params[kv[0].lower()] = ParamDef(kv[0], kv[1], path, line, st.cond > 0)
                    else:
                        _warn(st, path, line, "%s: not an assignment: %s" % (toks[0], t))
                continue
            if top is False and (kw in OUTPUT_KEYWORDS or kw in OPTION_KEYWORDS or kw == ".alter"
                                 or _is_analysis_keyword(kw)):
                _warn(st, path, line, "control statement in an included file is not stripped: " + code[:80])
            continue
        if st.libdef is not None and not st.stack:
            continue                                   # element inside a library section
        inst = _parse_element(toks, path, line, st.cond > 0, owner)
        if inst.kind == "other" and not st.protect:
            _warn(st, path, line, "unknown element letter %r, kept as 'other': %s" % (inst.letter, code[:80]))
        key = (owner.lower(), inst.name.lower())
        if key in st.seen_names and not inst.conditional:
            f0, l0 = st.seen_names[key]
            _warn(st, path, line, "duplicate instance name %s (names are case-insensitive; first at %s:%d)"
                  % (inst.name, os.path.basename(f0), l0))
        else:
            st.seen_names.setdefault(key, (path, line))
        if st.stack:
            st.stack[-1].instances.append(inst)
        else:
            nl.instances.append(inst)
            if inst.letter != "k":
                for n in inst.nodes:
                    st.topnodes.setdefault(n.lower(), n)
    if top:
        if st.stack:
            _warn(st, path, len(lines), "%d .SUBCKT definition(s) not closed by .ENDS: %s"
                  % (len(st.stack), ", ".join(d.name for d in st.stack)))
            while st.stack:
                _finish_subckt(st.stack.pop(), nl)
        if st.cond:
            _warn(st, path, len(lines), ".IF without .ENDIF")
        if nl.end_line is None and lines:
            _warn(st, path, len(lines), "no .END statement (the deck writer adds one)")


def _finish_subckt(d, nl):
    ports = {p.lower() for p in d.ports}
    glob = {g.lower() for g in nl.globals}
    seen = OrderedDict()
    for i in d.instances:
        if i.letter == "k":
            continue
        for n in i.nodes:
            k = n.lower()
            if k not in ports and k not in glob and not _is_ground(n):
                seen.setdefault(k, n)
    d.internal_nodes = list(seen.values())


_ANALYSIS_KW = None


def _is_analysis_keyword(kw):
    global _ANALYSIS_KW
    if _ANALYSIS_KW is None:
        from . import analyses
        _ANALYSIS_KW = set(analyses.analysis_keywords())
    return kw in _ANALYSIS_KW


def scan(path):
    """Scan a netlist file (never modified) and return a Netlist. Raises NetlistError if unreadable."""
    p = os.path.abspath(str(path))
    if not os.path.isfile(p):
        raise NetlistError("netlist not found: %s" % p)
    nl = Netlist(p)
    st = _State(nl)
    try:
        _scan_file(st, p, True, 0)
    except OSError as e:
        raise NetlistError("cannot read netlist %s: %s" % (p, e))
    nl.nodes = list(st.topnodes.values())
    return nl


# ======================================================================== library sections
def lib_sections(path):
    """Section names defined in a library file (`.LIB name` ... `.ENDL`), in file order.

    Streams the file line by line and keeps only the names (model libraries can be large).
    `.LIB 'file' section` calls inside the library are not sections and are skipped.
    """
    names, seen = [], set()
    rx = re.compile(r"^\s*\.lib\s+(\S+)\s*$", re.IGNORECASE)
    with open(str(path), "rb") as fh:
        for raw in fh:
            if b".lib" not in raw.lower()[:64]:
                continue
            line = strip_comment(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
            m = rx.match(line)
            if m and m.group(1)[0] not in "'\"":
                n = m.group(1)
                if n.lower() not in seen:
                    seen.add(n.lower())
                    names.append(n)
    return names


# ======================================================================== rewriter
def _strip_keywords():
    from . import analyses
    return set(analyses.analysis_keywords()) | set(OUTPUT_KEYWORDS)


def _quote_path(p):
    return "'%s'" % p if "'" not in p else '"%s"' % p


def rewrite_body(netlist, strip=True, drop_params=(), base_dir=None, option_keys=None, join=False):
    """Netlist text for embedding into a generated deck, and the report of every change.

    - the title line (line 1) becomes a comment;
    - `.END` and everything after it are removed;
    - with `strip`: analyses, .TEMP, .PROBE/.PRINT/.PLOT/.GRAPH/.LPRINT and .MEASURE are
      commented out (prefix `*HSPICETool* `), and in .OPTION statements only `option_keys`
      (default OWNED_OPTION_KEYS) are removed, the other keys stay;
    - top-level .PARAM assignments named in `drop_params` are removed from their statement;
    - relative .INCLUDE/.LIB/.HDL/.VEC paths become absolute when the file exists in `base_dir`;
    - `.ALTER` is reported as an error (the tool writes one deck per corner);
    - comment lines between a statement and its `+` lines are moved before the statement.
    A changed statement is kept as a comment followed by its replacement. With `join` every kept
    statement is written as one logical line (wrapped at MAX_LINE), `.DATA` blocks verbatim.
    Returns (text, [Change]).
    """
    nl = netlist
    base = base_dir if base_dir is not None else nl.dir
    drop = {p.lower() for p in drop_params}
    okeys = {k.lower() for k in (OWNED_OPTION_KEYS if option_keys is None else option_keys)}
    skw = _strip_keywords() if strip else set()
    out, rep = [], []
    lines = nl.lines
    f = nl.path

    def comment_out(lg):
        for i in sorted(lg.lines + lg.inside):
            t = lines[i]
            out.append(t if t.strip().startswith("*") or not t.strip() else STRIP_PREFIX + t)

    def emit_kept(lg):
        if lg.inside:
            for i in lg.inside:
                out.append(lines[i])
            rep.append(Change(lg.first + 1, "moved", "comment lines inside a continued statement moved before it",
                              file=f))
        if join and not lg.in_data:
            out.extend(wrap_line(lg.code))
        else:
            for i in lg.lines:
                out.append(lines[i])

    def replace(lg, new_lines, reason):
        if lg.inside:
            for i in lg.inside:
                out.append(lines[i])
            rep.append(Change(lg.first + 1, "moved", "comment lines inside a continued statement moved before it",
                              file=f))
        for i in lg.lines:
            out.append(STRIP_PREFIX + lines[i])
        for nlin in new_lines:
            out.extend(wrap_line(nlin))
        rep.append(Change(lg.first + 1, "rewritten", reason, " | ".join(new_lines) or "(nothing left)", file=f))

    for n, lg in enumerate(nl.logicals):
        if lg.kind == "title":
            t = lines[0] if lines else ""
            if t.strip().startswith("*") or not t.strip():
                out.append(t)
            else:
                out.append("* " + t)
                rep.append(Change(1, "title", "title line turned into a comment", t, file=f))
            continue
        if lg.kind != "stmt":
            out.append(lines[lg.first])
            continue
        kw = lg.keyword
        if kw == ".end" or kw == ".alter":
            rest = [i for x in nl.logicals[n:] for i in (x.lines + x.inside) if lines[i].strip()]
            if kw == ".alter":
                rep.append(Change(lg.first + 1, "error",
                                  ".ALTER is not supported: HSPICETool writes one deck per corner; "
                                  "move the alternatives into corners", lines[lg.first].strip(), file=f))
                for i in sorted(i for x in nl.logicals[n:] for i in (x.lines + x.inside)):
                    t = lines[i]
                    out.append(t if t.strip().startswith("*") or not t.strip() else STRIP_PREFIX + t)
            else:
                rep.append(Change(lg.first + 1, "removed", ".END (the deck writer adds its own)",
                                  lines[lg.first].strip(), file=f))
                extra = [i for i in rest if i != lg.first]
                if extra:
                    rep.append(Change(extra[0] + 1, "removed",
                                      "%d non-blank line(s) after .END (lines %d-%d)"
                                      % (len(extra), extra[0] + 1, extra[-1] + 1), file=f))
            break
        if lg.in_data or not lg.code:
            emit_kept(lg)
            continue
        if kw in skw:
            comment_out(lg)
            rep.append(Change(lg.first + 1, "commented", "%s is set by HSPICETool" % kw.upper(),
                              lg.code[:120], file=f))
            continue
        toks = tokenize(lg.code)
        if strip and kw in OPTION_KEYWORDS:
            keep, gone = [], []
            for t in toks[1:]:
                kv = split_kv(t)
                key = (kv[0] if kv else t).lower()
                (gone if key in okeys else keep).append(t)
            if gone:
                replace(lg, [toks[0] + " " + " ".join(keep)] if keep else [],
                        "option key(s) %s are set by HSPICETool" % ", ".join(gone))
                continue
        if kw in PARAM_KEYWORDS and drop and lg.depth == 0 and not lg.in_libdef:
            keep, gone = [], []
            for t in toks[1:]:
                kv = split_kv(t)
                (gone if kv and kv[0].lower() in drop else keep).append(t)
            if gone:
                replace(lg, [toks[0] + " " + " ".join(keep)] if keep else [],
                        "parameter(s) %s are defined by HSPICETool" % ", ".join(split_kv(g)[0] for g in gone))
                continue
        if kw in REF_KEYWORDS and len(toks) >= 2 and not (kw == ".lib" and len(toks) == 2
                                                           and toks[1][0] not in "'\""):
            text = unquote(toks[1])
            if text and not os.path.isabs(os.path.expanduser(text)):
                cand = os.path.normpath(os.path.join(base, text))
                if os.path.exists(cand):
                    if "'" in cand and '"' in cand:
                        rep.append(Change(lg.first + 1, "warning", "path contains both quote characters, "
                                          "left relative", text, file=f))
                    else:
                        new = toks[0] + " " + _quote_path(cand) + ("" if len(toks) < 3 else " " + " ".join(toks[2:]))
                        replace(lg, [new], "relative path made absolute")
                        if len(cand) > 256:
                            rep.append(Change(lg.first + 1, "note", "absolute path longer than 256 characters "
                                              "(cmdref limit for .INCLUDE/.LIB paths)", cand, file=f))
                        continue
                else:
                    rep.append(Change(lg.first + 1, "warning",
                                      "relative path not found next to the netlist, left unchanged "
                                      "(the deck lives in output/<run>/)", text, file=f))
        emit_kept(lg)
    for (wf, wl, wt) in nl.warnings:
        if "not stripped" in wt:
            rep.append(Change(wl, "warning", wt, file=wf))
    text = "\n".join(out)
    return (text + "\n" if out else ""), rep
