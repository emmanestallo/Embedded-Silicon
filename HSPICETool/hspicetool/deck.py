"""
deck.py -- expand a Setup into runs and write the complete HSPICE deck(s) of each run (no Qt).

expand_runs(setup)                  -> [RunSpec]: enabled corner x temperature (x Monte chunk)
analysis_parts(setup)               -> [[analysis entry]]: the enabled analyses of each deck part
build_deck(setup, netlist, run)     -> DeckResult(text, report, problems, notes, parts)
write_run(setup, netlist, run)      -> [path of every part deck], <netlist dir>/output/<label>/<stem>[__p<k>].sp
job_label(run_label, part)          -> label of the simulator job of one part
deck_preview(result)                -> the text of every part, one after another (the GUI's deck view)

Deck parts. A repeated analysis type is written into a deck of its own and run as a simulator job of its
own, so that every job holds at most one statement of a type and its result files are numbered 0 (the
installed HSPICE, 2020 or newer, wrote no .mt0 for the first of two .TRAN in one deck, only .mt1).
The enabled analyses without a requirement (AnalysisDef.requires empty, "primary"; .LIN and LINNF
excepted) are grouped by type in setup order: part 1 holds the first primary analysis of every type,
part k (k >= 2) the k-th one of every type that has one. Analyses with a requirement (NOISE, FFT, HBAC,
...) and the .LIN entries (they reuse the first .AC entry or write their own .AC) stay in part 1, where
the first analysis of every type is, so they run with the first analysis of their host type only.
Every part holds the same title, .TEMP, model files, .PARAM, netlist body, extra lines and .OPTION
line; its own analysis statements; and the .PROBE / .MEASURE lines whose keyword an analysis of that
part provides (part 1 holds all of them, as the single deck did). A setup without a repeated primary
type gives one part with exactly the deck text of earlier versions. Part 1 is <stem>.sp, part k
<stem>__p<k>.sp, all in the run directory; a netlist whose own stem ends in __p<digits> is refused.

DeckResult.text is the text of part 1 (the whole deck when there is one part); DeckResult.parts is
[DeckPart(index, stem, types, text)] with parts[0].text == text. Problems and notes are those of the
whole setup (the same for every part).

Deck layout (each block under a `* ---- <block> ----` comment): title line, .TEMP, model files,
.PARAM (one definition per name, corner wins; before the body so netlist expressions can use
them), the rewritten netlist body, extra lines, .OPTION (after everything the user supplies, so
the tool's options win: the last .OPTION wins [sa p.48]), analyses, .PROBE, .MEASURE, .END.
Netlist-body and user lines are written as given; only generated lines are wrapped. The same
setup gives byte-identical decks except for the one `* generated <time>` line (timestamp=False
drops it).

Generated decks are not netlists. Every deck starts with the header
    * <title> | HSPICETool <run label>[ | deck k of n (<types>)]
    * generated <ISO time>                  (absent with timestamp=False)
    * netlist: <absolute path of the netlist>
    * corner <name>, temperature <t> C[, Monte Carlo samples a-b]
generated_deck_info(path) recognises this header (the same constants build the header and detect it) and
returns DeckOrigin(path, label, source, netlist); the setup window and the command line refuse such a file
as a netlist (wrapping a deck again nests its results under output/<run>/output/<run>/).
"""
import datetime
import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from . import analyses as an
from .netlist import rewrite_body, tokenize, wrap_line, MAX_LINE, OWNED_OPTION_KEYS
from .setup import Corner, atomic_write_text

__all__ = ["RunSpec", "DeckResult", "DeckPart", "expand_runs", "monte_plan", "build_deck", "write_run", "run_dir",
           "deck_stem", "output_root", "temp_label", "safe_name", "owned_option_keys", "param_lines",
           "model_lines", "merged_params", "param_order_notes", "analysis_parts", "part_stem", "job_label",
           "deck_preview", "PART_SUFFIX", "DeckOrigin", "generated_deck_info", "generated_deck_source",
           "generated_deck_message"]

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PART_SUFFIX = re.compile(r"__p(\d+)$")          # <stem>__p<k>: the deck of part k >= 2 of a run

# deck header (build_deck writes it, generated_deck_info recognises it)
TITLE_TAG = " | HSPICETool "                    # title line: * <title> | HSPICETool <run label>
GENERATED_PREFIX = "* generated "
NETLIST_PREFIX = "* netlist: "
CORNER_PREFIX = "* corner "
HEAD_BYTES = 16384                              # generated_deck_info reads at most this much of a file
PART_TITLE = "%s | deck %d of %d (%s)"           # title line of part k of n: <title line> | deck k of n (<types>)
# ' | HSPICETool <label>' (labels are filesystem-safe), followed by the end of the line, the part suffix or the tag of
# a deck written from this deck
_LABEL_TAG = re.compile(re.escape(TITLE_TAG) + r"([A-Za-z0-9_+-]+)(?=$| \| deck \d+ of \d+ \(|%s)"
                        % re.escape(TITLE_TAG))


@dataclass
class RunSpec:
    label: str
    corner_name: str
    temp: float
    model_lines: list
    params: dict                       # the corner's parameters (name -> value text)
    monte_chunk: tuple = None          # (firstrun, count) or None
    problems: list = field(default_factory=list)


@dataclass
class DeckPart:
    index: int                         # 1-based part number
    stem: str                          # file stem: <stem> for part 1, <stem>__p<k> for part k
    types: tuple                       # analysis keys of the part, in setup order, each once
    text: str


@dataclass
class DeckResult:
    text: str                          # part 1 (the whole deck when there is one part)
    report: list                       # netlist.Change entries of the body rewrite
    problems: list                     # blocking: the deck is not expected to run as intended
    notes: list = field(default_factory=list)   # non-blocking remarks
    parts: list = field(default_factory=list)   # [DeckPart], at least one when built by build_deck


# ======================================================================== names
def safe_name(text, fallback="run"):
    s = re.sub(r"[^A-Za-z0-9_+-]", "_", str(text).strip())
    return s or fallback


def temp_label(t):
    """27 -> '27', -40 -> 'm40', 27.5 -> '27p5', -0.25 -> 'm0p25'."""
    t = float(t)
    s = ("%d" % abs(t)) if t == int(t) else ("%g" % abs(t)).replace(".", "p")
    return ("m" if t < 0 else "") + safe_name(s, "0")


def fmt_temp(t):
    t = float(t)
    return "%d" % t if t == int(t) else "%g" % t


def deck_stem(netlist_path):
    return safe_name(Path(str(netlist_path)).stem, "deck")


def part_stem(stem, index):
    """File stem of part `index` (1-based) of a run: <stem> for part 1, <stem>__p<index> after."""
    return stem if index <= 1 else "%s__p%d" % (stem, index)


def job_label(run_label, part):
    """Label of the simulator job of one DeckPart: the run label for part 1, '<label> [TRAN #2, AC #2]' after."""
    if part.index <= 1:
        return run_label
    return "%s [%s]" % (run_label, ", ".join("%s #%d" % (t, part.index) for t in part.types))


def deck_preview(result):
    """Text of every part of a DeckResult, one after another, each under a comment header naming its file;
    the plain deck text when there is one part."""
    parts = getattr(result, "parts", None) or []
    if len(parts) <= 1:
        return result.text
    out = []
    for p in parts:
        out.append("* ==== deck %d of %d: %s.sp (%s) ====\n" % (p.index, len(parts), p.stem,
                                                                " ".join(p.types) or "-"))
        out.append(p.text)
    return "".join(out)


def output_root(netlist_path):
    return os.path.join(os.path.dirname(os.path.abspath(str(netlist_path))), "output")


def run_dir(netlist_path, label, out_root=None):
    return os.path.join(out_root or output_root(netlist_path), label)


# ======================================================================== runs
def model_lines(setup, corner):
    """(.LIB/.INCLUDE lines, problems) of the enabled model files for one corner."""
    lines, probs = [], []
    secs = corner.sections if corner is not None else {}
    for m in setup.models:
        if not m.enabled:
            continue
        sec = (secs.get(m.id, "") or "").strip()
        if sec == "-":
            continue
        section = sec or (m.section or "").strip()
        path = os.path.abspath(m.path) if m.path else ""
        if not path:
            probs.append("model file %s has no path" % m.id)
            continue
        if "'" in path:
            probs.append("model file path contains a single quote, which cannot be written in "
                         ".LIB/.INCLUDE: %s" % path)
            continue
        if m.kind == "lib":
            if not section:
                probs.append("model library %s needs a section (set a default section or one in corner %s)"
                             % (path, corner.name if corner is not None else "nominal"))
                continue
            lines.append(".LIB '%s' %s" % (path, section))
        else:
            if sec:
                probs.append("corner %s names section %r for %s, which is an .INCLUDE file (no sections)"
                             % (corner.name, sec, path))
            lines.append(".INCLUDE '%s'" % path)
    for mid, sec in secs.items():
        m = setup.model(mid)
        if m is None:
            probs.append("corner %s names a section for model id %r, which does not exist" % (corner.name, mid))
        elif not m.enabled and (sec or "").strip() not in ("", "-"):
            probs.append("corner %s names section %r for the disabled model file %s"
                         % (corner.name, sec, m.path))
    return lines, probs


def _monte_sweeps(setup):
    out = []
    for e in setup.analyses:
        if e.enabled and e.sweep is not None and e.sweep.kind == "monte":
            out.append((e, e.sweep))
    return out


def monte_plan(setup):
    """([(first, count), ...] or None, note). Chunks cover samples 1..N exactly once."""
    k = setup.monte.split_jobs
    sweeps = _monte_sweeps(setup)
    if k <= 1 or not sweeps:
        return None, ""
    if not all(an.monte_is_plain(s) for _, s in sweeps):
        return None, ("Monte Carlo not split: split needs plain sample counts (no firstrun, no list) "
                      "in every Monte Carlo sweep")
    counts = {int(s.count) for _, s in sweeps}
    if len(counts) != 1:
        return None, ("Monte Carlo not split: the Monte Carlo sweeps use different sample counts (%s)"
                      % ", ".join(str(c) for c in sorted(counts)))
    n = counts.pop()
    k = min(k, n)
    base, extra = divmod(n, k)
    chunks, first = [], 1
    for i in range(k):
        c = base + (1 if i < extra else 0)
        chunks.append((first, c))
        first += c
    return chunks, ""


def expand_runs(setup, split_monte=True):
    """One RunSpec per enabled corner x temperature (no corners: one 'nominal' run)."""
    corners = [c for c in setup.corners if c.enabled] if setup.corners else [Corner("nominal")]
    runs, used = [], set()
    chunks = monte_plan(setup)[0] if split_monte else None
    for c in corners:
        temps = list(c.temps) if c.temps else [setup.temp_nominal]
        lines, probs = model_lines(setup, c)
        for t in temps:
            base = "%s_%sC" % (safe_name(c.name, "corner"), temp_label(t))
            label, n = base, 2
            while label.lower() in used:
                label = "%s_%d" % (base, n)
                n += 1
            used.add(label.lower())
            if chunks:
                for first, cnt in chunks:
                    lab = "%s__mc%d-%d" % (label, first, first + cnt - 1)
                    used.add(lab.lower())
                    runs.append(RunSpec(lab, c.name, float(t), list(lines), OrderedDict(c.params),
                                        (first, cnt), list(probs)))
            else:
                runs.append(RunSpec(label, c.name, float(t), list(lines), OrderedDict(c.params), None,
                                    list(probs)))
    return runs


def analysis_parts(setup):
    """[[enabled analysis entry, ...] per deck part] (at least one part, possibly empty). Part 1: every entry
    except the 2nd, 3rd, ... primary entry of a type (analyses.splits_repeats); part k: the k-th primary entry of
    every type that has one. Setup order within a part. An entry of unknown type stays in part 1. O(entries)."""
    parts = [[]]
    seen = {}
    for e in setup.analyses:
        if not e.enabled:
            continue
        try:
            d = an.get(e.type)
        except KeyError:
            d = None
        if d is None or not an.splits_repeats(d):
            parts[0].append(e)
            continue
        k = seen.get(d.key, 0)
        seen[d.key] = k + 1
        while len(parts) <= k:
            parts.append([])
        parts[k].append(e)
    return parts


def _part_types(entries):
    out = []
    for e in entries:
        t = str(e.type).upper()
        if t not in out:
            out.append(t)
    return tuple(out)


def _part_notes(parts, stem):
    """Deck notes of a setup written as several parts (none for one part)."""
    if len(parts) <= 1:
        return []
    counts = OrderedDict()
    for es in parts:
        for t in _part_types([e for e in es if not _dependent(e)]):
            counts[t] = counts.get(t, 0) + 1
    rep = ", ".join("%s x%d" % (t, n) for t, n in counts.items() if n > 1)
    notes = ["repeated analysis types (%s): each run is written as %d decks, run as %d simulator jobs (%s.sp holds the "
             "first analysis of every type, %s__p<k>.sp the k-th one of every repeated type), so that every job "
             "holds one statement of a type and writes its results numbered 0 (.tr0, .mt0, ...)"
             % (rep, len(parts), len(parts), stem, stem)]
    deps = OrderedDict()                                  # type -> host types that repeat
    for e in parts[0]:
        try:
            d = an.get(e.type)
        except KeyError:
            continue
        if an.splits_repeats(d):
            continue
        hosts = ["AC"] if d.key in an.LIN_KEYS else [h for g in d.requires for h in g]
        hosts = [h for h in hosts if counts.get(h, 0) > 1]
        if hosts:
            deps[d.key] = hosts
    if deps:
        notes.append("analyses that depend on another one stay in the first deck and run with the first analysis of "
                     "their host type only: %s" % ", ".join("%s (with the first %s)" % (t, " or ".join(h))
                                                            for t, h in deps.items()))
    return notes


def _dependent(e):
    """True for an entry that stays in part 1 although its type might repeat (a requirement, .LIN, unknown type)."""
    try:
        return not an.splits_repeats(an.get(e.type))
    except KeyError:
        return True


# ======================================================================== deck pieces
def owned_option_keys(setup):
    keys = list(OWNED_OPTION_KEYS) + [k.lower() for k in setup.options.values]
    if setup.monte.seed.strip():
        keys.append("seed")
    if setup.monte.sampling.strip():
        keys.append("sampling_method")
    keys += [k.lower() for k in setup.monte.values]
    return sorted(set(keys))


def _opt(k, v):
    v = (v or "").strip()
    return k if v == "" else "%s=%s" % (k, v)


def option_tokens(setup):
    o = setup.options
    toks = ["POST=%d" % o.post, "POST_VERSION=%d" % o.post_version]
    if o.probe:
        toks.append("PROBE=1")
    toks += [_opt(k, v) for k, v in o.values.items()]
    if setup.monte.seed.strip():
        toks.append(_opt("SEED", setup.monte.seed))
    if setup.monte.sampling.strip():
        toks.append(_opt("SAMPLING_METHOD", setup.monte.sampling))
    toks += [_opt(k, v) for k, v in setup.monte.values.items()]
    return toks


def _param_value(text):
    """(value text for .PARAM, problem or None)."""
    v = (text or "").strip()
    if not v:
        return v, "empty value"
    if (len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"") or (v[0] == "{" and v[-1] == "}"):
        return v, None
    if "µ" in v or "μ" in v:
        return v, "%r: write u instead of µ for micro" % v
    if re.match(r"^[+-]?(\d|\.\d)", v):                    # looks like a number: must be a valid one
        prob = an.number_problem(v)
        if prob is None:
            return v, None
        if re.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?[A-Za-z]*$", v):
            return v, prob                                 # a malformed number, not an expression
    if _IDENT.match(v) or re.match(r"^\w+\(.*\)$", v):         # parameter name or function call
        return v, None
    if "'" in v:
        return v, "value contains a quote; write it as a quoted expression"
    return "'%s'" % v, None


def merged_params(setup, run, exclude=()):
    """[(name, value text, origin, replaced global value or None)]: one entry per name.

    Global design variables in their order, the corner's value replacing a global one in place
    (corner wins), then the corner-only names in the corner's order. Names in `exclude` are left out.
    """
    ex = {e.lower() for e in exclude}
    corner = OrderedDict((k.strip(), v) for k, v in run.params.items() if k.strip())
    cmap = {k.lower(): (k, v) for k, v in corner.items()}
    out, seen = [], set()
    for p in setup.params:
        k = p.name.strip()
        if not p.enabled or not k or k.lower() in ex or k.lower() in seen:
            continue
        seen.add(k.lower())
        if k.lower() in cmap:
            out.append((k, cmap[k.lower()][1], "corner", p.value_text.strip()))
        else:
            out.append((k, p.value_text, "global", None))
    for k, v in corner.items():
        if k.lower() in ex or k.lower() in seen:
            continue
        seen.add(k.lower())
        out.append((k, v, "corner", None))
    return out


def param_lines(setup, run, exclude=()):
    """(.PARAM lines, problems, names defined): exactly one definition per name, corner wins."""
    lines, probs, names = [], [], []
    seen = set()
    for p in setup.params:
        k = p.name.strip()
        if p.enabled and k:
            if not _IDENT.match(k):
                probs.append("parameter name %r is not a valid identifier" % p.name)
            if k.lower() in seen:
                probs.append("parameter %s is defined twice in the design variables (the first is used)" % k)
            seen.add(k.lower())
    for k in run.params:
        if k.strip() and not _IDENT.match(k.strip()):
            probs.append("corner %s: parameter name %r is not a valid identifier" % (run.corner_name, k))
    for name, value, origin, replaced in merged_params(setup, run, exclude):
        names.append(name)
        val, err = _param_value(value)
        if err:
            probs.append("%sparameter %s: %s" % ("corner %s: " % run.corner_name if origin == "corner" else "",
                                                  name, err))
        if replaced is not None:
            lines.append("* %s: corner value replaces %s" % (name, replaced))
        lines.append(".PARAM %s=%s" % (name, val))
    return lines, probs, names


_REF = re.compile(r"(?<![\w.])([A-Za-z_]\w*)(?!\s*\()")


def param_order_notes(setup, run, netlist, exclude=()):
    """Notes for tool parameters whose value uses a name defined only later, in the netlist body."""
    notes = []
    defined = set()
    for name, value, origin, _ in merged_params(setup, run, exclude):
        text = value.strip()
        for ref in _REF.findall(text.strip("'\"{}")):
            r = ref.lower()
            if r not in defined and r != name.lower() and r in netlist.params:
                pd = netlist.params[r]
                notes.append("parameter %s=%s uses %s, which is defined only in the netlist (%s:%d) after the "
                             "parameters block: HSPICE needs a parameter defined before it is used in another "
                             "[sa p.49]; add %s to the design variables before %s"
                             % (name, text, pd.name, os.path.basename(pd.file), pd.line, pd.name, name))
        defined.add(name.lower())
    return notes


def _block(out, name):
    out.append(("* ---- %s ----" % name, False))


def _extra_problem(line):
    """Problem text for an extra line that would end or split the deck, else None."""
    s = line.lstrip()
    if s.startswith("+") or s.startswith("*"):
        return None
    if re.match(r"(?i)^\.end(\s|$)", s):
        return "extra lines contain .END; remove it (the deck writer adds the only .END, and HSPICE ignores " \
               "everything after the first one)"
    if re.match(r"(?i)^\.alter(\s|$)", s):
        return "extra lines contain .ALTER; use corners instead"
    return None


def _bare_hertz(exprs):
    """The first bare `hertz` token (any case) of the expressions of one .PROBE line, as written, or None. A token
    with an index group (`hertz[1]`, `hertz[1][1]`, `hertz [1]`) or inside a quoted expression or par(...) is not
    bare. O(length of the line)."""
    toks = tokenize(" ".join(exprs))
    for i, t in enumerate(toks):
        if t.lower() == "hertz" and not (i + 1 < len(toks) and toks[i + 1].startswith("[")):
            return t
    return None


def _hertz_problem(kw, token):
    """Problem text for a bare hertz in a harmonic frequency-domain .PROBE line (observed under SNFD, postfile O8)."""
    where = "" if kw == "SNFD" else " under SNFD"
    f0 = ("The oscillation frequency of .SNOSC is written as column f0 of the .snf# without a probe."
          if kw == "SNFD" else
          "The .hb# of .HBOSC holds the oscillation frequency as column f0 without a probe (observed 2026-12-13).")
    return (".PROBE %s %s: hertz needs a harmonic index (hertz[1]) [rf p.117]; HSPICE stores a bare hertz as "
            "par(hertz) with zeros (observed 2026-12-14%s). %s" % (kw, token, where, f0))


# ======================================================================== deck
def build_deck(setup, netlist, run, timestamp=True):
    """Deck text of every part of one run (see the module docstring for the parts). Block order: title, .TEMP,
    model files, .PARAM, netlist body, extra lines, .OPTION (last, so the tool's options win over any in the body
    or the model files [sa p.48]), analyses, .PROBE, .MEASURE, .END. Netlist-body and user lines are written as
    given; only lines the tool generates are wrapped."""
    problems = list(run.problems)
    notes = []
    out = []                                  # (line, wrappable); the shared head of every part
    stem = deck_stem(netlist.path)
    if PART_SUFFIX.search(stem):
        problems.append("the netlist file name %s ends in __p<number>, which names the extra decks of a run "
                        "(<stem>__p2.sp ...): rename the netlist" % os.path.basename(netlist.path))
    title = (netlist.title or "").strip().lstrip("*").strip() or os.path.basename(netlist.path)
    title_line = "* %s%s%s" % (title, TITLE_TAG, run.label)
    out.append((title_line, False))
    if timestamp:
        out.append(("%s%s" % (GENERATED_PREFIX, datetime.datetime.now().replace(microsecond=0).isoformat()), False))
    out.append(("%s%s" % (NETLIST_PREFIX, netlist.path), False))
    out.append(("%s%s, temperature %s C%s" % (CORNER_PREFIX, run.corner_name, fmt_temp(run.temp),
                (", Monte Carlo samples %d-%d" % (run.monte_chunk[0], sum(run.monte_chunk) - 1))
                if run.monte_chunk else ""), False))

    _block(out, "temperature")
    out.append((".TEMP %s" % fmt_temp(run.temp), True))

    _block(out, "model files")
    out += [(l, True) for l in run.model_lines] if run.model_lines else [("* (none)", False)]
    for m in setup.models:
        sec = (setup_corner_section(setup, run, m.id))
        if m.enabled and sec != "-" and m.path:
            if not os.path.isfile(m.path):
                problems.append("model file not found: %s" % m.path)
            if len(os.path.abspath(m.path)) > 256:
                notes.append("model file path longer than 256 characters (cmdref limit for .LIB/.INCLUDE): %s"
                             % m.path)

    plines, pprobs, pnames = param_lines(setup, run)
    problems += pprobs
    notes += param_order_notes(setup, run, netlist)
    _block(out, "parameters")
    out += [(l, not l.startswith("*")) for l in plines] if plines else [("* (none)", False)]

    _block(out, "netlist %s" % os.path.basename(netlist.path))
    body, report = rewrite_body(netlist, strip=setup.strip_netlist_controls, drop_params=pnames,
                                base_dir=netlist.dir, option_keys=owned_option_keys(setup))
    problems += [str(c) for c in report if c.action == "error"]
    notes += [str(c) for c in report if c.action == "note"]
    out += [(l, False) for l in body.rstrip("\n").split("\n")] if body else []
    if not setup.strip_netlist_controls and any(st.keyword in ("." + k for k in ("option", "options", "opt"))
                                                for st in netlist.statements):
        notes.append("netlist controls are not stripped: the .OPTION statements of the netlist stay in "
                     "place, but the tool's .OPTION line comes later and wins for the keys it sets")

    _block(out, "extra lines")
    extra = [ln.rstrip() for ln in setup.extra_lines.splitlines()]
    while extra and not extra[-1]:
        extra.pop()
    for ln in extra:
        prob = _extra_problem(ln)
        if prob:
            problems.append(prob)
            out.append(("*HSPICETool* " + ln, False))
        else:
            out.append((ln, False))

    _block(out, "options")
    out.append((".OPTION " + " ".join(option_tokens(setup)), True))
    for ln in setup.options.raw_lines:
        if ln.strip():
            out.append((ln.rstrip(), False))

    enabled = [e for e in setup.analyses if e.enabled]
    if not enabled:
        problems.append("no enabled analysis")
    groups_of = analysis_parts(setup)
    part_of = {id(e): k for k, es in enumerate(groups_of) for e in es}
    body_of = [[] for _ in groups_of]          # analysis lines per part
    ctx = an.Context(setup.analyses, netlist, setup.extra_lines, run.monte_chunk,
                     tuple(p.name for p in setup.params if p.enabled) + tuple(run.params))
    for i, e in enumerate(enabled, 1):
        try:
            d = an.get(e.type)
        except KeyError as exc:
            problems.append(str(exc.args[0]))
            continue
        same = [x for x in enabled if x.type.upper() == d.key]
        tag = d.key + (" #%d" % (same.index(e) + 1) if len(same) > 1 else "")
        problems += ["%s: %s" % (tag, m) for m in an.validate(e, ctx)]
        notes += ["%s: %s" % (tag, m) for m in an.notes(e, ctx)]
        body_of[part_of[id(e)]] += [(l, True) for l in an.emit(e, ctx)]
    types = {e.type.upper() for e in enabled}  # the whole setup; part 1 holds every type, so also part 1's
    if types.intersection(an.LIN_KEYS):
        types.add("AC")                       # .LIN writes its own .AC when there is no AC entry
    part_types = [types] + [{e.type.upper() for e in es} for es in groups_of[1:]]

    groups = OrderedDict()
    for p in setup.probes:
        if not p.enabled or not p.expr.strip():
            continue
        kw = p.analysis_keyword.strip().upper()
        groups.setdefault(kw, []).append(" ".join(p.expr.split()))
    probes = []                               # (line, providers or None)
    for kw, exprs in groups.items():
        prov = an.PROBE_KEYWORDS.get(kw)
        if prov is None:
            problems.append(".PROBE %s: unknown analysis keyword" % kw)
        elif not prov & types:
            problems.append(".PROBE %s: no enabled analysis produces it (needs %s)"
                            % (kw, " or ".join(sorted(prov))))
        hz = _bare_hertz(exprs) if kw in an.HARMONIC_PROBE_KEYWORDS else None
        if hz:
            problems.append(_hertz_problem(kw, hz))
        probes.append((".PROBE %s %s" % (kw, " ".join(exprs)), prov))
    sn = [k for k in ("SN", "SNOSC") if k in types]
    if sn and "SNFD" not in groups:
        notes.append("no .PROBE SNFD output with %s: HSPICE writes no spectrum file (.snf#) without one (observed "
                     "for .SNOSC 2026-12-14), so the viewer has no SN spectrum and no f0 column (oscillation "
                     "frequency); add an SNFD probe of a node on the Outputs tab, e.g. v(out)"
                     % " and ".join("." + k for k in sn))

    measures = []                             # (line, providers or None)
    seen = {}
    for m in setup.measures:
        if not m.enabled:
            continue
        kw = m.analysis_keyword.strip().upper()
        name = m.name.strip()
        if not _IDENT.match(name):
            problems.append(".MEASURE name %r is not a valid name" % m.name)
        if name.lower() in seen:
            problems.append("duplicate .MEASURE name %s (names are case-insensitive)" % name)
        seen[name.lower()] = True
        if len(name) > 16:
            notes.append(".MEASURE %s: name longer than 16 characters (cmdref p.186 gives 16 as the limit)" % name)
        prov = an.MEASURE_KEYWORDS.get(kw)
        if prov is None:
            problems.append(".MEASURE %s: unknown analysis keyword %r" % (name, kw))
        elif not prov & types:
            problems.append(".MEASURE %s %s: no enabled analysis for it (needs %s)"
                            % (kw, name, " or ".join(sorted(prov))))
        body = " ".join(m.body_text.split())
        if not body:
            problems.append(".MEASURE %s: empty body" % name)
        measures.append((".MEASURE %s %s %s" % (kw, name, body), prov))

    n = len(groups_of)
    parts = []
    for k in range(n):
        ptypes = _part_types(groups_of[k])
        lines = list(out)
        if n > 1:
            lines[0] = (PART_TITLE % (title_line, k + 1, n, " ".join(ptypes) or "-"), False)
        _block(lines, "analyses")
        lines += body_of[k]
        # part 1 keeps every line (as the single deck did); part k only the lines its analyses provide
        _block(lines, "probes")
        lines += [(l, True) for l, prov in probes if k == 0 or (prov is not None and prov & part_types[k])]
        _block(lines, "measures")
        lines += [(l, True) for l, prov in measures if k == 0 or (prov is not None and prov & part_types[k])]
        lines.append((".END", False))
        final = []
        for ln, wrappable in lines:
            if not wrappable:
                final.append(ln)
                continue
            w = wrap_line(ln)
            if any(len(x) > MAX_LINE for x in w):
                msg = "a token longer than %d characters could not be wrapped: %s..." % (MAX_LINE, ln[:60])
                if k == 0 or msg not in notes:
                    notes.append(msg)
            final += w
        parts.append(DeckPart(k + 1, part_stem(stem, k + 1), ptypes, "\n".join(final) + "\n"))
    note = monte_plan(setup)[1]
    if note:
        notes.append(note)
    notes += an.rf_notes(setup.analyses, [p.expr for p in setup.probes if p.enabled], netlist)
    notes += _part_notes(groups_of, stem)
    return DeckResult(parts[0].text, report, problems, notes, parts)


def setup_corner_section(setup, run, model_id):
    for c in setup.corners:
        if c.name == run.corner_name:
            return (c.sections.get(model_id, "") or "").strip()
    return ""


# ======================================================================== write
def _remove_previous(dirpath, stem):
    """Delete only the files <stem>.<suffix> and <stem>__p<k>.<suffix> (every part, also of parts the setup no
    longer has) directly in dirpath. Returns the removed names."""
    removed = []
    own = re.compile(r"^%s(?:__p\d+)?\..+" % re.escape(stem), re.S)
    with os.scandir(dirpath) as it:
        entries = sorted(it, key=lambda e: e.name)
    for e in entries:
        if own.match(e.name) and (e.is_symlink() or e.is_file(follow_symlinks=False)):
            os.unlink(e.path)
            removed.append(e.name)
    return removed


def write_run(setup, netlist, run, out_root=None, deck=None, timestamp=True):
    """Write the deck(s) of one run to <out_root>/<label>/<stem>.sp and <stem>__p<k>.sp (out_root default
    <netlist dir>/output).

    The previous result files of this run (<stem>.* and <stem>__p<k>.* in that directory, nothing else, not
    recursive) are removed first. Returns the deck paths in part order ([pathlib.Path], part 1 first).
    """
    if deck is None:
        deck = build_deck(setup, netlist, run, timestamp=timestamp)
    label = run.label
    if not re.match(r"^[A-Za-z0-9_+-]+$", label):
        raise ValueError("run label %r is not filesystem-safe" % label)
    d = run_dir(netlist.path, label, out_root)
    os.makedirs(d, exist_ok=True)
    stem = deck_stem(netlist.path)
    _remove_previous(d, stem)
    parts = deck.parts or [DeckPart(1, stem, (), deck.text)]
    paths = []
    for p in parts:
        path = os.path.join(d, part_stem(stem, p.index) + ".sp")
        atomic_write_text(path, p.text)
        paths.append(Path(path))
    return paths


# ======================================================================== generated decks are not netlists
@dataclass
class DeckOrigin:
    path: str                          # the deck file
    label: str                         # run label of the deck (the last ' | HSPICETool <label>' of the title)
    source: str                        # the netlist named in the deck header
    netlist: str                       # the original netlist: source, followed through decks of decks


def _read_header(path):
    """(run label, source) when the head of the file is a deck header written by build_deck, else None. Reads at
    most HEAD_BYTES. Needs all of: line 1 a comment carrying ' | HSPICETool <label>', an optional '* generated '
    line, then '* netlist: <path>' and '* corner ' lines; a netlist with ordinary comment lines has not all four."""
    try:
        with open(str(path), "rb") as fh:
            head = fh.read(HEAD_BYTES)
    except OSError:
        return None
    lines = [ln.rstrip("\r") for ln in head.decode("utf-8", errors="replace").split("\n")[:5]]
    if not lines or not lines[0].startswith("*"):
        return None
    labels = _LABEL_TAG.findall(lines[0].rstrip())
    if not labels:
        return None
    i = 2 if len(lines) > 1 and lines[1].startswith(GENERATED_PREFIX) else 1
    if len(lines) < i + 2 or not lines[i].startswith(NETLIST_PREFIX) or not lines[i + 1].startswith(CORNER_PREFIX):
        return None
    source = lines[i][len(NETLIST_PREFIX):].strip()
    if not source:
        return None
    return labels[-1], source


def generated_deck_info(path):
    """DeckOrigin when `path` is a deck written by HSPICETool (any part <stem>__p<k>.sp, a Monte Carlo chunk, a deck
    of a deck), else None. `netlist` follows the chain of decks of decks to the first file that is not a deck (or
    that cannot be read); a cycle stops the walk. O(depth x HEAD_BYTES)."""
    head = _read_header(path)
    if head is None:
        return None
    label, source = head
    seen = {os.path.abspath(str(path))}
    netlist = source
    while os.path.abspath(netlist) not in seen:
        seen.add(os.path.abspath(netlist))
        up = _read_header(netlist)
        if up is None:
            break
        netlist = up[1]
    return DeckOrigin(str(path), label, source, netlist)


def generated_deck_source(path):
    """The netlist named in the header when `path` is a deck written by HSPICETool, else None."""
    info = generated_deck_info(path)
    return info.source if info is not None else None


def generated_deck_message(info):
    """The refusal text for a DeckOrigin: what the file is, its run label and the netlist to open instead."""
    msg = "%s is a deck written by HSPICETool for run %s, not a netlist. It was generated from %s" % (
        info.path, info.label, info.source)
    if info.netlist != info.source:
        return msg + ", itself a deck written by HSPICETool; open the original netlist %s instead." % info.netlist
    return msg + "; open that netlist instead."
