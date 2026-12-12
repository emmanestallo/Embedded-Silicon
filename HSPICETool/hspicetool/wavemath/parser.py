"""
parser.py -- tokenizer, recursive-descent parser and evaluator of calculator expressions (no eval).

Grammar (lowest precedence first):
    expr    := term (('+' | '-') term)*
    term    := unary (('*' | '/') unary)*
    unary   := ('-' | '+') unary | power
    power   := primary (('^' | '**') unary)?          right-associative; -2^2 = -4, 2^-1 = 0.5
    primary := number | "string" | 'quoted name' | name | name '(' args ')' ['[' … ']'] | '(' expr ')'
    args    := [arg (',' arg)*],  arg := [ident '='] expr
Numbers take SPICE suffixes (1k, 10meg, 5n, 1e-9, 10ns). A name followed by '(' is first offered to
the resolver as one signal name, the whole balanced text (v(out), i(x1.m3), v(a,b), par(gmid),
v(out)[2]); only if the resolver does not know it, it is a function call. A bare name is looked up
in `variables`, then the constants (pi, twopi, kb, q), then the resolver.
"""
import difflib
import re

import numpy as np

from ..results.dataset import WaveError, Waveform, canonical_name, PHASE_NOISE_REQUEST, phase_noise_signals
from ..units import parse_eng
from . import core
from .registry import FUNCTIONS, py_signature

__all__ = ["parse", "evaluate", "table_resolver", "describe", "CONSTANTS"]

CONSTANTS = {"pi": np.pi, "twopi": 2.0 * np.pi, "kb": 1.380649e-23, "q": 1.602176634e-19}

_NUM = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[^\W\d_]*")
_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_.#:$@!]*")
_KW = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)")


class _Node(object):
    __slots__ = ("kind", "a", "b", "c", "d", "src")

    def __init__(self, kind, src, a=None, b=None, c=None, d=None):
        self.kind, self.src, self.a, self.b, self.c, self.d = kind, src, a, b, c, d


class _Parser(object):
    def __init__(self, text):
        self.s = text
        self.i = 0

    # -------------------------------------------------------------- scanning
    def error(self, msg, at=None):
        at = self.i if at is None else at
        raise WaveError("syntax error at column %d of '%s': %s" % (at + 1, self.s, msg))

    def ws(self):
        s, i = self.s, self.i
        while i < len(s) and s[i].isspace():
            i += 1
        self.i = i

    def peek(self):
        self.ws()
        return self.s[self.i] if self.i < len(self.s) else ""

    def match_close(self, i, open_, close):
        """Index after the bracket closing the one at s[i] (quotes respected)."""
        s, depth, j = self.s, 0, i
        while j < len(s):
            c = s[j]
            if c in "\"'":
                k = s.find(c, j + 1)
                if k < 0:
                    self.error("unterminated %s" % ("string" if c == '"' else "quoted name"), j)
                j = k + 1
                continue
            if c == open_:
                depth += 1
            elif c == close:
                depth -= 1
                if depth == 0:
                    return j + 1
            j += 1
        self.error("'%s' is not closed" % open_, i)

    def src(self, start):
        return self.s[start:self.i].strip()

    # -------------------------------------------------------------- grammar
    def parse(self):
        node = self.expr()
        self.ws()
        if self.i < len(self.s):
            self.error("unexpected '%s'" % self.s[self.i])
        return node

    def expr(self):
        start = self.i
        node = self.term()
        while self.peek() in ("+", "-"):
            op = self.s[self.i]
            self.i += 1
            rhs = self.term()
            node = _Node("bin", self.src(start), op, node, rhs)
        return node

    def term(self):
        start = self.i
        node = self.unary()
        while True:
            c = self.peek()
            if c == "/" or (c == "*" and not self.s.startswith("**", self.i)):
                self.i += 1
                rhs = self.unary()
                node = _Node("bin", self.src(start), c, node, rhs)
            else:
                return node

    def unary(self):
        start = self.i
        c = self.peek()
        if c == "-":
            self.i += 1
            inner = self.unary()
            return _Node("neg", self.src(start), inner)
        if c == "+":
            self.i += 1
            return self.unary()
        return self.power()

    def power(self):
        start = self.i
        base = self.primary()
        c = self.peek()
        if c == "^" or self.s.startswith("**", self.i):
            self.i += 1 if c == "^" else 2
            exp = self.unary()
            return _Node("bin", self.src(start), "^", base, exp)
        return base

    def primary(self):
        c = self.peek()
        start = self.i
        s = self.s
        if not c:
            self.error("expected a value but the expression ends")
        if c == "(":
            self.i += 1
            node = self.expr()
            if self.peek() != ")":
                self.error("expected ')'")
            self.i += 1
            return node
        if c == '"':
            j = s.find('"', start + 1)
            if j < 0:
                self.error("unterminated string", start)
            self.i = j + 1
            return _Node("str", s[start:self.i], s[start + 1:j])
        if c == "'":
            j = s.find("'", start + 1)
            if j < 0:
                self.error("unterminated quoted name", start)
            self.i = j + 1
            return _Node("name", s[start:self.i], s[start + 1:j], True)
        m = _NUM.match(s, start)
        if m and (c.isdigit() or c == "."):
            self.i = m.end()
            try:
                v = parse_eng(m.group(0))
            except ValueError:
                self.error("bad number '%s'" % m.group(0), start)
            return _Node("num", m.group(0), v)
        m = _IDENT.match(s, start)
        if not m:
            self.error("unexpected '%s'" % c)
        ident = m.group(0)
        self.i = m.end()
        save = self.i
        if self.peek() == "(":
            open_at = self.i
            close_at = self.match_close(open_at, "(", ")")
            raw = s[start:close_at]
            # the call alternative: parse the argument list in place
            self.i = open_at + 1
            args, perr = None, None
            try:
                args = self.arglist()
                if self.i != close_at:
                    self.error("unexpected '%s'" % s[self.i])
            except WaveError as e:
                perr = str(e)
                args = None
            self.i = close_at
            cands = [raw]
            if self.i < len(s) and s[self.i] == "[":
                end = self.match_close(self.i, "[", "]")
                cands = [s[start:end]]
                self.i = end
            return _Node("call", self.src(start), ident, args, cands, perr)
        self.i = save
        if self.i < len(s) and s[self.i] == "[":
            self.i = self.match_close(self.i, "[", "]")
        return _Node("name", s[start:self.i], s[start:self.i], False)

    def arglist(self):
        args = []
        if self.peek() == ")":
            self.i += 1
            return args
        while True:
            kw = None
            m = _KW.match(self.s, self.i)
            if m:
                kw = m.group(1).lower()
                self.i = m.end()
            if self.peek() in (",", ")"):
                self.error("missing argument")
            node = self.expr()
            args.append((kw, node))
            c = self.peek()
            if c == ",":
                self.i += 1
                continue
            if c == ")":
                self.i += 1
                return args
            self.error("expected ',' or ')' in the argument list")


_CACHE = {}


def parse(text):
    """Parse an expression -> syntax tree (cached by text). Raises WaveError on a syntax error."""
    if not isinstance(text, str):
        raise WaveError("expression must be text, got %r" % (text,))
    node = _CACHE.get(text)
    if node is None:
        if not text.strip():
            raise WaveError("empty expression")
        try:
            node = _Parser(text).parse()
        except RecursionError:
            raise WaveError("expression nested too deeply: '%s…'" % text[:40])
        if len(_CACHE) > 512:
            _CACHE.clear()
        _CACHE[text] = node
    return node


# ---------------------------------------------------------------------------- evaluation
class _Ctx(object):
    def __init__(self, resolver, variables):
        self.resolver = resolver
        self.vars = {}
        for k, v in (variables or {}).items():
            self.vars[str(k)] = v
        self.vars_ci = dict((str(k).lower(), v) for k, v in self.vars.items())

    def resolve(self, name):
        if self.resolver is None:
            return None
        w = self.resolver(name)
        if w is None:
            return None
        if not isinstance(w, Waveform):
            if core.is_number(w):
                return core.to_python(w)
            raise WaveError("the resolver returned %s for %r; expected a Waveform or None" % (type(w).__name__, name))
        return w

    def suggestions(self, name):
        names = getattr(self.resolver, "names", None)
        if names is None:
            return ""
        try:
            pool = list(names())
        except Exception:                                 # a broken names() must not hide the real error
            return ""
        low = dict((canonical_name(n), n) for n in pool)
        if canonical_name(name) == PHASE_NOISE_REQUEST:
            pn = phase_noise_signals(pool)
            if len(pn) > 1:
                return "; several phase-noise signals are stored (%s): name one of them" % ", ".join(pn)
        close = difflib.get_close_matches(canonical_name(name), list(low.keys()), n=5, cutoff=0.6)
        return ("; close matches: " + ", ".join(low[c] for c in close)) if close else ""


def _value(v, src):
    """Variables may hold numbers or Waveforms."""
    if isinstance(v, Waveform):
        return v
    if core.is_number(v):
        return core.to_python(v)
    raise WaveError("variable %s has the value %r; expected a number or a waveform" % (src, v))


def _eval(node, ctx):
    k = node.kind
    if k == "num":
        return float(node.a)
    if k == "str":
        return node.a
    if k == "name":
        name, quoted = node.a, node.b
        if not quoted:
            if name in ctx.vars:
                return _value(ctx.vars[name], name)
            if name.lower() in ctx.vars_ci:
                return _value(ctx.vars_ci[name.lower()], name)
            if name.lower() in CONSTANTS:
                return float(CONSTANTS[name.lower()])
        w = ctx.resolve(name)
        if w is not None:
            return w
        if not quoted and name.lower() in FUNCTIONS:
            raise WaveError("%s is a function; call it with arguments: %s" % (name, FUNCTIONS[name.lower()].signature))
        raise WaveError("unknown signal or name '%s'%s" % (name, ctx.suggestions(name)))
    if k == "neg":
        v = _eval(node.a, ctx)
        if isinstance(v, str):
            raise WaveError('cannot negate the string "%s"' % v)
        if core.is_wave(v):
            return core.derived(v, -v.y, unit=v.unit, name=node.src)
        return core.to_python(-np.asarray(v)[()])
    if k == "bin":
        a = _eval(node.b, ctx)
        b = _eval(node.c, ctx)
        r = core.binop(node.a, a, b, what="'%s'" % node.src)
        if core.is_wave(r):
            r.name = node.src
        return r
    if k == "call":
        return _call(node, ctx)
    raise WaveError("internal error: unknown node %r" % k)


def _call(node, ctx):
    ident, args, cands, perr = node.a, node.b, node.c, node.d
    for cand in cands:
        w = ctx.resolve(cand)
        if w is not None:
            return w
    fname = ident.lower()
    info = FUNCTIONS.get(fname)
    if info is None:
        raise WaveError("unknown signal '%s' ('%s' is not a function either, see the function menu)%s"
                        % (cands[0], ident, ctx.suggestions(cands[0])))
    if cands[0].endswith("]"):                            # name(...)[...] can only be a signal
        raise WaveError("unknown signal '%s'%s" % (cands[0], ctx.suggestions(cands[0])))
    if args is None:
        raise WaveError("%s; and no signal is named '%s'%s" % (perr, cands[0], ctx.suggestions(cands[0])))
    pos, kw, srcs = [], {}, []
    for key, a in args:
        v = _eval(a, ctx)
        srcs.append(a.src)
        if key is None:
            if kw:
                raise WaveError("%s: positional argument after a named one in '%s'" % (fname, node.src))
            pos.append(v)
        else:
            if key in kw:
                raise WaveError("%s: argument %s given twice" % (fname, key))
            kw[key] = v
    sig = py_signature(fname)
    try:
        bound = sig.bind(*pos, **kw)
    except TypeError as e:
        raise WaveError("%s: %s; usage: %s" % (fname, e, info.signature))
    if "srcs" in bound.arguments:
        raise WaveError("%s: unknown argument srcs; usage: %s" % (fname, info.signature))
    if info.wants_src:
        bound.arguments["srcs"] = srcs
    with np.errstate(all="ignore"):
        r = info.fn(*bound.args, **bound.kwargs)
    if core.is_wave(r):
        if any(r is v for v in pos) or any(r is v for v in kw.values()):
            r = r.copy()
        if not (info.wants_src and r.name):
            r.name = node.src
    elif isinstance(r, (np.floating, np.complexfloating, np.integer)):
        r = core.to_python(r)
    return r


def evaluate(expr, resolver, variables=None):
    """Evaluate an expression -> Waveform, float (a Measure carrying .unit for measures) or complex.

    resolver(name) -> Waveform or None supplies the signals (see table_resolver); variables maps
    names to numbers (or Waveforms). Every error is a WaveError.
    """
    node = parse(expr)
    ctx = _Ctx(resolver, variables)
    with np.errstate(all="ignore"):
        r = _eval(node, ctx)
    if isinstance(r, str):
        raise WaveError('the expression is the string "%s", not a value' % r)
    if core.is_wave(r):
        return r.copy()
    if isinstance(r, core.Measure):
        return r
    return core.to_python(r)


def describe(result):
    """('scalar' | 'wave', unit) of an evaluate() result, for the GUI."""
    if core.is_wave(result):
        return "wave", result.unit
    if core.is_number(result):
        return "scalar", getattr(result, "unit", "")
    raise WaveError("describe: %r is not a calculator result" % (result,))


# ---------------------------------------------------------------------------- resolver of a ResultTable
_DIFF = re.compile(r"^\s*([a-z][a-z0-9]*)\s*\((.*)\)\s*$", re.IGNORECASE | re.DOTALL)
_GROUND = ("0", "gnd", "gnd!")


class TableResolver(object):
    """resolver(name) over one sweep member of a ResultTable, case- and whitespace-insensitive.

    Tries, in order: the name as stored; v(x) <-> x (HSPICE may store node voltages by node name);
    i(x) <-> 'i(x' and 'x#branch'; then the differential form v(a,b) = v(a) - v(b) (ground 0/gnd as 0
    volts). names() lists the stored signals and the x name (for close-match suggestions).
    """

    def __init__(self, table, member=0):
        self.table = table
        self.member = member
        self._cache = {}

    def names(self):
        return list(self.table.names) + [self.table.xname]

    def _stored(self, name):
        t = self.table
        r = t.resolve(name)
        if r is not None:
            return r
        m = _DIFF.match(name)
        if m:
            f, inner = m.group(1).lower(), m.group(2).strip()
            if "," not in inner:
                if f == "v":
                    return t.resolve(inner)
                if f == "i":
                    return t.resolve("i(" + inner) or t.resolve(inner + "#branch")
            return None
        return t.resolve("v(%s)" % name)

    def __call__(self, name):
        key = canonical_name(name)
        if key in self._cache:
            return self._cache[key]
        stored = self._stored(name)
        w = None
        if stored is not None:
            w = self.table.wave(stored, self.member)
        else:
            m = _DIFF.match(name)
            if m and m.group(1).lower() == "v" and "," in m.group(2):
                parts = [p.strip() for p in m.group(2).split(",")]
                if len(parts) == 2 and all(parts):
                    a, b = [None if p.lower() in _GROUND else self("v(%s)" % p) for p in parts]
                    if (parts[0].lower() in _GROUND or a is not None) and (parts[1].lower() in _GROUND or b is not None):
                        if a is None and b is None:
                            w = None
                        elif b is None:
                            w = a.copy(name="v(%s,%s)" % tuple(parts))
                        elif a is None:
                            w = core.derived(b, -b.y, unit=b.unit, name="v(%s,%s)" % tuple(parts))
                        else:
                            w = core.binop("-", a, b, what="v(%s,%s)" % tuple(parts))
                            w.name = "v(%s,%s)" % tuple(parts)
                            w.unit = a.unit if a.unit == b.unit else ""
        self._cache[key] = w
        return w


def table_resolver(table, member=0):
    """A resolver for evaluate() over `table` (a ResultTable), sweep member `member`."""
    return TableResolver(table, member)
