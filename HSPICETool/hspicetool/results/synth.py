"""
synth.py -- writers of synthetic HSPICE-style result files, for tests, the fake simulator and a demo mode.

Nothing here comes from a simulator: every waveform is a closed-form expression.

write_post     ASCII waveform file in the layout GMIDTool/gmid_char.py::read_sw0 reads: a header ending
               in `$&%#` whose name list starts with the independent variable (after integer tokens),
               outer-sweep names last; numbers as fixed fields `0.1234567E-03` / `-.1234567E-03`, 3-digit
               exponents without `E` (`0.1234567-101`), packed without separator (or with `sep`); each
               table starts with its sweep value(s) and ends with 0.1000000E+31 (1e30); complex signals
               take two columns (real, imaginary). With record=N the header is instead one character
               stream cut into N-character lines, so a name can straddle a line break (the tool's model
               of the first server run's .ac0 header, not a copy of a real header). With counts=(...) the
               header starts with six 4-digit fields without separators, followed directly by the title.
lin_noise_signals  names and columns of the .LIN noisecalc=1 outputs in the guide form or the observed form
               (see there); write_lin_noise_post writes them as a swept .ac# file.
write_hbosc_post, write_phasenoise_post  the .hb0 (peak harmonic phasors at k*fosc, with n0 f0) and the .pn0
               (nlp_l(f) or phnoise in dBc/Hz against the offset) of an .HBOSC + .PHASENOISE deck, by default in
               the shapes the server wrote (postfile O7; see there).
write_snosc_post  the .snf0 of an .SNOSC with SNFD probes (harmonic phasors at k*fosc, par(hertz) as a complex pair,
               n0 f0) in the layout the engineer described (postfile O8): five count fields, 11-character numbers;
               with sweep_name/sweep_values a swept file (one table per member led by its sweep value; assumed).
write_measure  measure file (.mt#/.ms#/.ma#): `$DATA1` line, `.TITLE` line, names and rows in 16-character
               fields, 4 per line, rows wrapped; `failed` for a failed measure; several sections allowed.
write_lis      listing with the pieces the lis scanner looks for (status: concluded, error, warning,
               aborted, empty).
write_deck     a tool-style deck with the analysis lines that collect.hints_from_deck reads.
demo_run       a small believable run directory; demo_output several runs plus Monte Carlo chunks.
"""
import math
import os

import numpy as np

__all__ = ["format_value", "write_post", "write_measure", "write_lis", "write_deck", "demo_run", "demo_output",
           "quantize", "lin_noise_signals", "write_lin_noise_post", "LIN_NOISE_FORMS", "OBSERVED_PHASE_WORD",
           "write_hbosc_post", "write_phasenoise_post", "PHASENOISE_FORMS", "HBOSC_FORMS", "write_snosc_post",
           "SNOSC_FORMS", "field11"]


def format_value(v, digits=7):
    """One fixed-width field: 0.ddddddd E±dd (digits+6 characters); negative -.ddddddd; |exponent| > 99 as ±ddd."""
    v, digits = float(v), int(digits)
    if not math.isfinite(v):
        raise ValueError("format_value: %r cannot be written" % v)
    if v == 0:
        return "0." + "0" * digits + "E+00"
    s = "%.*e" % (digits - 1, v)
    mant, exp = s.split("e")
    neg = mant.startswith("-")
    d = mant.lstrip("-").replace(".", "")
    e = int(exp) + 1
    tail = ("E%+03d" % e) if -99 <= e <= 99 else ("%+04d" % e)
    return ("-" if neg else "0") + "." + d + tail


def quantize(v, digits=7):
    """The value a reader gets back from format_value(v, digits)."""
    f = format_value(v, digits)
    if f[-4] in "+-" and f[-5] not in "E":
        f = f[:-4] + "e" + f[-4:]
    return float(f)


def _atomic_write(path, text, mode="w"):
    path = str(path)
    d = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(d):
        os.makedirs(d)
    tmp = path + ".tmp_synth"
    with open(tmp, mode, **({"encoding": "latin-1", "newline": "\n"} if "b" not in mode else {})) as fh:
        fh.write(text)
    os.replace(tmp, path)


def _code_tokens(codes, toks):
    """Integer tokens before the names: True -> '1' per name, False/None -> none, a sequence -> as given."""
    if codes is True:
        return ["1"] * len(toks)
    if not codes:
        return []
    return ["%d" % int(c) for c in codes]


def _counts_text(counts):
    """Count fields as 4-digit text: six (POST_VERSION 2001, postfile O4/O6) or five (POST_VERSION 9601, O8)."""
    c = [int(x) for x in counts]
    if len(c) not in (5, 6) or not all(0 <= x <= 9999 for x in c):
        raise ValueError("write_post: counts must be five or six integers 0..9999, got %r" % (counts,))
    return "".join("%04d" % x for x in c)


def _record_header(title, codes, toks, record, straddle, counts=None):
    """Header lines as one character stream (title, integer codes, names, terminator separated by one
    blank) cut into lines of `record` characters; the last line holds the rest. straddle = (token, k):
    blanks are added before that token so that a line break falls after its first k characters. counts: the
    six 4-digit fields written first, followed directly by the title (no '*')."""
    tw = title.split() or [""]
    head = ([_counts_text(counts) + tw[0]] + tw[1:]) if counts is not None else (["*"] + title.split())
    words = head + _code_tokens(codes, toks) + list(toks) + ["$&%#"]
    if straddle is not None:
        tok, k = straddle if isinstance(straddle, (tuple, list)) else (straddle, len(straddle) - 2)
        if tok not in words:
            raise ValueError("write_post: straddle token %r is not in the header" % (tok,))
        if not 0 < int(k) < len(tok):
            raise ValueError("write_post: straddle position %r is not inside %r" % (k, tok))
        k = int(k)
    stream = ""
    for w in words:
        if stream:
            stream += " "
        if straddle is not None and w == tok:
            while (len(stream) + k) % record:
                stream += " "
            tok = None                                       # only its first occurrence
        stream += w
    return [stream[i:i + record] for i in range(0, len(stream), record)]


def write_post(path, xname, names, tables, sweep_names=(), digits=7, per_line=6, sep="",
               title="HSPICETool synthetic data", codes=True, record=None, straddle=None, counts=None):
    """Write an ASCII post file.

    names       signal names in file order (as stored, e.g. 'v(out' or 'onoise')
    tables      list of (sweep, x, columns): sweep = tuple of len(sweep_names) values (or ()), x array,
                columns {name: array}; a complex array is written as two columns (real, imaginary)
    per_line    numbers per line; sep the text between numbers on a line ('' = packed)
    codes       integer tokens before the names (the reader takes the names after the last of them): True one
                '1' per header name, False none, or a sequence of integers written as given
    record      None: free-form header (title lines, a line of codes, names wrapped at whole names, `$&%#`
                on its own line). An int (e.g. 80): the header is written as one character stream -- title,
                codes, names and the terminator separated by single blanks -- cut into lines of `record`
                characters, so a name (or the terminator) can be cut by a line break, as the first server
                run showed for `inoise(mag` (postfile O3). The real layout of the header before the names
                (count fields, title, date) and the real record length are NOT known; this stream is only
                the tool's model of a header cut into fixed-length lines, not a copy of a real one.
    straddle    with record: a header token (a name, or '$&%#') that must be cut by a line break, either
                the token (cut before its last 2 characters, 'inoise(m' + 'ag') or (token, k) to cut it
                after k characters. Blanks are added before the token to place the cut.
    counts      None, or six integers written as 4-digit fields without separators at the very start of the
                header, followed directly by the title (the layout the engineer described for the server's .ac0
                of the nf case, postfile O4/C1: independent, probes, sweeps, 0, 0, post version); five integers
                give the POST_VERSION 9601 form (independent, probes, sweeps, 0, 9601; postfile O8).
    Returns the number of tables written.
    """
    names = list(names)
    sweep_names = list(sweep_names)
    toks = [xname] + names + sweep_names
    if record is not None:
        out = _record_header(title, codes, toks, int(record), straddle, counts)
    else:
        if straddle is not None:
            raise ValueError("write_post: straddle needs record")
        out = [(_counts_text(counts) + title) if counts is not None else "* %s" % title,
               "* written by hspicetool.results.synth"]
        if codes is True:
            out.append(" ".join(["%8d" % 1] * (1 + len(names))))
        elif codes:
            out.append(" ".join("%8s" % t for t in _code_tokens(codes, toks)))
        line = ""
        for t in toks:
            if line and len(line) + 1 + len(t) > 72:
                out.append(line)
                line = ""
            line = (line + " " + t) if line else t
        out.append(line)
        out.append("$&%#")
    sentinel = "0.1" + "0" * (digits - 1) + "E+31"
    for sweep, x, cols in tables:
        sweep = tuple(sweep) if sweep is not None else ()
        if len(sweep) != len(sweep_names):
            raise ValueError("write_post: %d sweep values for %d sweep names" % (len(sweep), len(sweep_names)))
        x = np.asarray(x, dtype=float)
        arrs = []
        for n in names:
            y = np.asarray(cols[n])
            if y.shape != x.shape:
                raise ValueError("write_post: %s has %d points, x has %d" % (n, y.size, x.size))
            arrs.append(y)
        vals = list(sweep)
        for k in range(x.size):
            vals.append(x[k])
            for y in arrs:
                if np.iscomplexobj(y):
                    vals.append(y[k].real)
                    vals.append(y[k].imag)
                else:
                    vals.append(y[k])
        fields = [format_value(v, digits) for v in vals] + [sentinel]
        for i in range(0, len(fields), per_line):
            out.append(sep.join(fields[i:i + per_line]))
    _atomic_write(path, "\n".join(out) + "\n")
    return len(tables)


# ------------------------------------------------------------------------- .LIN noisecalc=1 outputs
LIN_NOISE_FORMS = ("guide", "observed")
# The word written after `gamma_op(` for the phase request gamma_opt(p): `phase`, in degrees (observed on the third
# server run, 2026-12-13, postfile O5; linparams.type_class reads p, pd and every word starting with 'ph' as degrees).
OBSERVED_PHASE_WORD = "phase"


def lin_noise_signals(values, form="observed", phase=True, phase_word=OBSERVED_PHASE_WORD):
    """(names, columns) of the .LIN noisecalc=1 outputs of the default probes in one of two forms.

    values  {name: array} of the physical data in canonical form: nfmin, nf, g_as power ratios; rn in ohms;
            gamma_opt, s21, s11, s22 complex; k_stability_factor. The caller computes them (closed forms).
    form    'guide': the form of the 2008 user guide and of the tool's tests so far -- plain names, nfmin nf g_as
            as power ratios, gamma_opt complex (two columns), s21(db s11(db s22(db = 20*log10|S|.
            'observed': the form the engineer's server wrote (postfile O4, HSPICE 2020 or newer): base names cut
            to 8 characters, a type word after an unclosed parenthesis, one real column each -- nfmin(db nf(db in
            dB (10*log10), rn(mag in ohms, gamma_op(mag = |Gamma_opt|, g_as(mag a linear ratio, s21(db s11(db
            s22(db, k_stabil(mag. Observed facts: the names, the cut, the unclosed parenthesis, dB for nf/nfmin,
            one column per signal. phase=True adds the phase of Gamma_opt in degrees as `gamma_op(<phase_word>`
            after the magnitude, as `.PROBE AC gamma_opt(m) gamma_opt(p)` gives it (observed, postfile O5).
    """
    v = dict((k, np.asarray(a)) for k, a in values.items())
    db20 = lambda a: 20.0 * np.log10(np.abs(a))
    if form == "guide":
        names = ["nfmin", "nf", "rn", "gamma_opt", "g_as", "s21(db", "s11(db", "s22(db", "k_stability_factor"]
        cols = {"nfmin": v["nfmin"], "nf": v["nf"], "rn": v["rn"], "gamma_opt": v["gamma_opt"].astype(complex),
                "g_as": v["g_as"], "s21(db": db20(v["s21"]), "s11(db": db20(v["s11"]), "s22(db": db20(v["s22"]),
                "k_stability_factor": v["k_stability_factor"]}
        return names, cols
    if form != "observed":
        raise ValueError("lin_noise_signals: form must be one of %s" % ", ".join(LIN_NOISE_FORMS))
    ph = "gamma_op(%s" % phase_word
    names = ["nfmin(db", "nf(db", "rn(mag", "gamma_op(mag"] + ([ph] if phase else []) + \
        ["g_as(mag", "s21(db", "s11(db", "s22(db", "k_stabil(mag"]
    g = v["gamma_opt"].astype(complex)
    cols = {"nfmin(db": 10.0 * np.log10(v["nfmin"]), "nf(db": 10.0 * np.log10(v["nf"]), "rn(mag": v["rn"],
            "gamma_op(mag": np.abs(g), ph: np.degrees(np.angle(g)), "g_as(mag": v["g_as"],
            "s21(db": db20(v["s21"]), "s11(db": db20(v["s11"]), "s22(db": db20(v["s22"]),
            "k_stabil(mag": v["k_stability_factor"]}
    return names, dict((n, cols[n]) for n in names)


def write_lin_noise_post(path, sweep_name, sweep_values, freqs, members, form="observed", phase=True,
                         phase_word=OBSERVED_PHASE_WORD, title="HSPICETool synthetic .LIN noisecalc=1 data"):
    """A swept .ac# of .AC ... SWEEP <sweep_name> with .LIN noisecalc=1: members = [values dict per sweep value]
    (lin_noise_signals). The observed form also has the header layout described for the server's file (O4):
    the six count fields (1, signals, 1, 0, 0, 2001) glued to the title, the number of members and one integer
    type code per column name (HERTZ and the signals, none for the sweep name), header lines of 80 characters,
    13-character numbers 6 per line. The guide form uses the free-form header of write_post. Returns the names."""
    freqs = np.asarray(freqs, dtype=float)
    tables, names = [], None
    for sv, vals in zip(sweep_values, members):
        names, cols = lin_noise_signals(vals, form, phase, phase_word)
        tables.append(((sv,), freqs, cols))
    if form == "observed":
        write_post(path, "HERTZ", names, tables, sweep_names=[sweep_name], title=title,
                   codes=[len(tables)] + [1] * (1 + len(names)), record=80,
                   counts=(1, len(names), 1, 0, 0, 2001))
    else:
        write_post(path, "HERTZ", names, tables, sweep_names=[sweep_name], title=title)
    return names


# ------------------------------------------------------------------------- .HBOSC and .PHASENOISE outputs
PHASENOISE_FORMS = ("observed", "plain", "typed")
HBOSC_FORMS = ("observed", "plain")


def write_hbosc_post(path, fosc, phasors, name="v(out)", title="HSPICETool synthetic .HBOSC data", record=None,
                     counts=None, form="observed"):
    """The .hb0 of an .HBOSC with `.PROBE HB v(out)`: x HERTZ = k*fosc for k = 0 .. len(phasors) - 1, the signal
    one complex column pair of PEAK phasors (observed for .HB and .HBOSC, postfile O7). phasors: complex harmonic
    amplitudes, index k = harmonic k. Forms:
        observed  the shape the server wrote (postfile O7): signals v(out) (complex), n0 (harmonic index) and f0
                  (tone frequency, real), count fields 0004 0000 0000 (all four names in field 1), header lines
                  of 80 characters (the header layout itself is the tool's model);
        plain     only the probed signal, free-form header (record/counts as write_post).
    Returns the frequencies written."""
    if form not in HBOSC_FORMS:
        raise ValueError("write_hbosc_post: form must be one of %s" % ", ".join(HBOSC_FORMS))
    ph = np.asarray(phasors, dtype=complex)
    k = np.arange(ph.size, dtype=float)
    f = k * float(fosc)
    if form == "observed":
        write_post(path, "HERTZ", [name, "n0", "f0"], [((), f, {name: ph, "n0": k, "f0": np.full(k.size, float(fosc))})],
                   title=title, codes=[1, 1, 1, 1], record=80 if record is None else record,
                   counts=(4, 0, 0, 0, 0, 2001) if counts is None else counts)
    else:
        write_post(path, "HERTZ", [name], [((), f, {name: ph})], title=title, record=record, counts=counts)
    return f


SNOSC_FORMS = ("observed", "voltage")


def field11(v):
    """One 11-character number of the observed .snf0 (postfile O8): `1.00000e+09`, `-2.1037e-01`, `0.00000e+00`.
    Three-digit exponents are not observed in this format and raise ValueError."""
    v = float(v) + 0.0                                   # -0.0 -> 0.0
    s = ("%.4e" % v) if v < 0 else ("%.5e" % v)
    if not math.isfinite(v) or len(s) != 11:
        raise ValueError("field11: %r does not fit the 11-character format of the observed .snf0" % v)
    return s


def write_snosc_post(path, fosc, phasors, name="v(out)", form="observed", title="HSPICETool synthetic .SNOSC data",
                     sweep_name=None, sweep_values=None):
    """The .snf0 of an .SNOSC with SNFD probes, in the layout the engineer described (postfile O8): x HERTZ = k*fosc
    for k = 0 .. len(phasors) - 1, the voltage one complex pair of the given harmonic phasors, n0 = k and f0 = fosc
    (real). Forms:
        observed  with the frequency probe: names `HERTZ par(hertz) <name> n0 f0`, par(hertz) a complex pair (0.0 in
                  every row, as observed), count fields 0005 0000 0000 0000 9601;
        voltage   without the frequency-probe column: `HERTZ <name> n0 f0`, counts 0004 0000 0000 0000 9601.
    Header: one character stream cut into lines of 80 characters -- the five count fields followed directly by the
    title, date and copyright placeholders, the member count 0, one integer type code per name (placeholders), the
    names in 16-character fields and `$&%#`; data numbers of 11 characters (field11), one row per line, the end marker
    `1.00000e+30` alone on the last line. The placeholders and the line structure of the data are the tool's model;
    the observed facts are the names, the count fields, the widths and the number format.

    Swept (sweep_name given, e.g. an .SNOSC ... SWEEP vcont): fosc and phasors are sequences with one entry per value
    of sweep_values (the oscillation frequency and the harmonic phasors of each member). The file then holds one
    table per member, each led by its sweep value on a line of its own and ended by its own end marker; the sweep
    name is the last header name (no type code for it), the third count field is 1 and the member count is the
    number of members -- the way the swept .tr# (O1, O6) and .ac# (O4) files are written and the reader handles
    them (R5). This swept .snf# layout is NOT observed on a server: it is assumed by analogy with those files (the
    placement of the sweep value on its own line in particular is the tool's model). The engineer reports that a swept
    .snf0 is read on the server (one stem plot per member, 2026-12-14), without describing its layout.
    Returns the frequencies written (as read back); swept: one array per member."""
    if form not in SNOSC_FORMS:
        raise ValueError("write_snosc_post: form must be one of %s" % ", ".join(SNOSC_FORMS))
    if sweep_name is None:
        members = [(None, float(fosc), np.asarray(phasors, dtype=complex).reshape(-1))]
    else:
        sv, fo, phs = list(sweep_values), list(fosc), list(phasors)
        if not (len(sv) == len(fo) == len(phs)) or not sv:
            raise ValueError("write_snosc_post: %d sweep values, %d frequencies, %d phasor sets"
                             % (len(sv), len(fo), len(phs)))
        members = [(float(v), float(f), np.asarray(p, dtype=complex).reshape(-1)) for v, f, p in zip(sv, fo, phs)]
    names = ["HERTZ"] + (["par(hertz)"] if form == "observed" else []) + [name, "n0", "f0"]
    swept = [sweep_name] if sweep_name is not None else []
    head = (_counts_text((len(names), 0, len(swept), 0, 9601)) + "    " + title).ljust(88)
    head += " synthetic date and time placeholder, synthetic copyright placeholder".ljust(99)
    head += ("%d" % (len(members) if swept else 0)).ljust(49)
    head += "".join(("%3d" % c).ljust(8) for c in [2] + [1] * (len(names) - 1))
    head += "".join(n.ljust(16) for n in names + swept + ["$&%#"])
    lines = [head[i:i + 80].ljust(80) for i in range(0, len(head), 80)]
    out = []
    for value, fo, ph in members:
        if value is not None:
            lines.append(field11(value))
        for k in range(ph.size):
            row = [k * fo] + ([0.0, 0.0] if form == "observed" else []) + [ph[k].real, ph[k].imag, float(k), fo]
            lines.append("".join(field11(v) for v in row))
        lines.append(field11(1e30))
        out.append(np.array([float(field11(k * fo)) for k in range(ph.size)]))
    _atomic_write(path, "\n".join(lines) + "\n")
    return out if swept else out[0]


def _observed_pn_text(xname, name, x, y, title, carrier_mag):
    """Text of a .pn0 in the observed layout of postfile O7 (see write_phasenoise_post)."""
    pad = lambda s: (s + " " * 80)[:80] if len(s) <= 80 else s
    tail = " 0carrier_mag:%.6e" % carrier_mag if carrier_mag is not None else " 0"
    lines = [pad("000100010000000000002001" + title),
             pad(" synthetic date and time placeholder"),
             pad(" synthetic copyright placeholder" + tail),
             "%8d%8d  %s  %s  $&%%#" % (2, 166, xname, name)]
    fields = []
    for a, b in zip(x, y):
        fields.append("%.7e" % a)
        yb = "%.6e" % b
        fields.append(yb if len(yb) == 13 else (" " * (13 - len(yb)) + yb))
    for i in range(0, len(fields), 6):
        lines.append("".join(fields[i:i + 6]))
    lines.append("1.0000000e+30")
    return "\n".join(lines) + "\n"


def write_phasenoise_post(path, offsets, level_db, form="observed", name=None, xname="HERTZ",
                          title="HSPICETool synthetic .PHASENOISE data", carrier_mag=1.00002):
    """The .pn0 of a `.PHASENOISE ...` with `.PROBE PHASENOISE phnoise`: x = the offset frequency, the signal the
    phase noise in dBc/Hz (one real column). Forms:
        observed  the layout the server wrote for method=0 (postfile O7, the engineer's description of the 27 C
                  osc_pn.pn0): header lines of 80 characters -- line 1 the six count fields 0001 0001 0000 0000
                  0000 2001 glued to the title, title/date/copyright text over lines 1-3, on line 3 the member
                  count 0 glued to `carrier_mag:<%.6e>` (one token `0carrier_mag:1.000020e+00`), line 4 the integer
                  codes 2 and 166, the names HERTZ nlp_l(f) and `$&%#`; data 6 numbers of 13 characters per line,
                  packed, x as `1.0000000e+03` (%.7e), y as `-1.327974e+02` (%.6e with its sign), the end marker
                  `1.0000000e+30` alone on the last line. The title/date/copyright words are placeholders. NOT
                  observed in this format: positive y (written here as %.6e, 12 characters, padded with one leading
                  blank to 13 -- an assumption), three-digit exponents, a swept .pn0. carrier_mag sets the value
                  after `carrier_mag:` (None: the text is left out). The values are single-sideband L(f) in dBc/Hz
                  (checked by the orchestrator against the closed form on the engineer's file);
        plain     free-form header (write_post), the name `phnoise` (the guide's name);
        typed   the header model of the observed .ac0 (postfile O3/O4): six count fields glued to the title, lines
                of 80 characters with the name cut by a line break, and the name written with a type word after an
                unclosed parenthesis, `phnoise(db` (by analogy with nfmin(db; not observed for phnoise).
    name overrides the stored name (e.g. 'PHNOISE' or 'phnoise(dbc'). Returns the stored name."""
    if form not in PHASENOISE_FORMS:
        raise ValueError("write_phasenoise_post: form must be one of %s" % ", ".join(PHASENOISE_FORMS))
    x = np.asarray(offsets, dtype=float)
    y = np.asarray(level_db, dtype=float)
    if form == "observed":
        n = name or "nlp_l(f)"
        _atomic_write(path, _observed_pn_text(xname, n, x, y, title, carrier_mag))
    elif form == "plain":
        n = name or "phnoise"
        write_post(path, xname, [n], [((), x, {n: y})], title=title)
    else:
        n = name or "phnoise(db"
        write_post(path, xname, [n], [((), x, {n: y})], title=title, codes=[1, 1], record=80,
                   straddle=(n, min(4, len(n) - 1)), counts=(1, 1, 0, 0, 0, 2001))
    return n


def _mfield(v, fmt):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "failed"
    if isinstance(v, str):
        return v
    return fmt % v


def write_measure(path, sections, fmt="%.6e", per_line=4, version="synthetic"):
    """Measure file. sections = [(title, columns, rows)], rows of floats (None = failed)."""
    out = []
    for title, columns, rows in sections:
        out.append("$DATA1 SOURCE='HSPICE' VERSION='%s'" % version)
        out.append(".TITLE '%s'" % title)
        for group in ([list(columns)] + [[_mfield(v, fmt) for v in r] for r in rows]):
            for i in range(0, len(group), per_line):
                out.append(" " + " ".join("%-16s" % t for t in group[i:i + per_line]).rstrip())
    _atomic_write(path, "\n".join(out) + "\n")


def write_lis(path, status="concluded", title="* HSPICETool synthetic deck", measures=None, n_warnings=0,
              n_errors=0, analyses=("transient",), sections=1):
    """Listing file. status: 'concluded', 'error', 'warning', 'aborted' (cut inside an analysis), 'empty'."""
    if status == "empty":
        _atomic_write(path, "")
        return
    if status == "warning" and n_warnings == 0:
        n_warnings = 2
    if status == "error" and n_errors == 0:
        n_errors = 1
    out = [" ****** HSPICE -- synthetic listing (no simulator) ******",
           "  Copyright (c) synthetic",
           "  Input File: deck.sp",
           "  lic: synthetic",
           title,
           ".option post=2 post_version=2001",
           ".end"]
    for k in range(n_warnings):
        out.append(" **warning** (deck.sp:%d) synthetic warning number %d" % (10 + k, k + 1))
        out.append("    continuation of warning %d" % (k + 1))
        out.append("")
    for k in range(n_errors):
        out.append(" **error** (deck.sp:%d) synthetic error number %d" % (20 + k, k + 1))
        out.append("    the node is floating")
        out.append("")
    if status == "error":
        _atomic_write(path, "\n".join(out) + "\n")
        return
    for s in range(sections):
        for a in analyses:
            out.append("  ****** %s analysis tnom=  25.000 temp=  25.000 ******" % a)
            if status == "aborted":
                out.append("  0.1000E-09  0.2000E+00")
                _atomic_write(path, "\n".join(out) + "\n")
                return
            for name, value in (measures or []):
                v = "failed" if value is None else ("%.4E" % value)
                out.append(" %s= %s" % (name, v))
        out.append("")
        out.append("          ***** job concluded")
    out += [" ****** job statistics summary tnom=  25.000 temp=  25.000 *****",
            "  total cpu time            0.12 seconds",
            "  total elapsed time        0.20 seconds",
            "  job started at     12:00:00 12/12/2026",
            "  job ended   at     12:00:01 12/12/2026"]
    _atomic_write(path, "\n".join(out) + "\n")


def write_deck(path, lines, title="* HSPICETool synthetic deck"):
    """A tool-style deck: title, the embedded netlist's own controls commented out, then `lines`."""
    out = [title, "*HSPICETool* .tran 1n 1u", "r1 in out 1k", "c1 out 0 1n"]
    out += list(lines)
    out.append(".end")
    _atomic_write(path, "\n".join(out) + "\n")


# ------------------------------------------------------------------------------------- demo data
def _tgrid(t0, t1, tedge, n, rng):
    """Adaptive-looking time grid: dense around the step edge; size varies with the random state."""
    u = np.sort(rng.uniform(0, 1, n - 2))
    t = t0 + (t1 - t0) * u ** 1.6
    t = np.concatenate(([t0], t, [t1], tedge + np.array([0.0, 1e-9, 2e-9, 5e-9, 1e-8])))
    return np.unique(t)


def _rc(t, r, c, tedge=0.5e-6, tr=10e-9):
    vin = np.clip((t - tedge) / tr, 0.0, 1.0)
    tau = r * c
    # exact response of an RC low pass to a ramp of length tr
    def ramp(s):
        s = np.maximum(s, 0.0)
        return s - tau * (1 - np.exp(-s / tau))
    vout = (ramp(t - tedge) - ramp(t - tedge - tr)) / tr
    i = -(vin - vout) / r
    return vin, vout, i


def demo_run(run_dir, stem, seed=0, r=1e3, c=1e-9, gain=1000.0, temp=25.0, mc_samples=30, mc_first=1,
             nominal=True, monte=True, deck=True):
    """Write a believable small result set into run_dir; returns the list of paths written.

    nominal: <stem>.tr0 RC step (+ .mt0), .ac0 two-pole amplifier with noise (+ .ma0), .sw0 nested
             DC (+ .ms0), .hb0 harmonics of a clipped 1 GHz sine, .pn0 phase noise; monte: Monte Carlo transient (tr1/mt1 after a nominal set, else tr0/mt0)
             with mc_samples tables of unequal length; always a <stem>.lis, and a deck <stem>.sp matching the
             files unless deck=False (the fake simulator keeps the deck of the run directory).
    """
    rng = np.random.RandomState(seed)
    os.makedirs(run_dir, exist_ok=True)
    p = lambda ext: os.path.join(run_dir, "%s.%s" % (stem, ext))
    written, lines = [], []
    tau = r * c
    if nominal:
        t = _tgrid(0.0, 5e-6, 0.5e-6, 200, rng)
        vin, vout, i = _rc(t, r, c)
        write_post(p("tr0"), "TIME", ["v(in", "v(out", "i(vin"], [((), t, {"v(in": vin, "v(out": vout, "i(vin": i})])
        written.append(p("tr0"))
        lines.append(".tran 1n 5u")
        trise = tau * math.log(9.0)
        tdelay = tau * math.log(2.0) + 5e-9
        write_measure(p("mt0"), [("* demo rc step", ["trise", "tdelay", "vfinal", "temper", "alter#"],
                                  [[trise, tdelay, float(vout[-1]), temp, 1.0]])])
        written.append(p("mt0"))

        f = 10.0 ** np.linspace(0, 9, 91)
        p1, p2 = 1e4, 1e7
        h = gain / ((1 + 1j * f / p1) * (1 + 1j * f / p2))
        rows = []
        tables = []
        for k, (vg, vd) in enumerate(((0.6, 0.9), (0.7, 0.9))):
            hk = h * (1 + 0.1 * k)
            en = 10e-9 * np.sqrt(1 + 1e3 / f)
            tables.append(((vg, vd), f, {"v(in": np.ones_like(f) + 0j, "v(out": hk, "vdb(out": 20 * np.log10(abs(hk)),
                                         "onoise": en * abs(hk), "inoise": en}))
            ugf = float(np.interp(0.0, -20 * np.log10(abs(hk)), f))
            pm = 180.0 + float(np.degrees(np.angle(np.interp(ugf, f, hk.real) + 1j * np.interp(ugf, f, hk.imag))))
            rows.append([vg, vd, 20 * math.log10(gain * (1 + 0.1 * k)), ugf, pm, temp, 1.0])
        write_post(p("ac0"), "HERTZ", ["v(in", "v(out", "vdb(out", "onoise", "inoise"], tables,
                   sweep_names=["vgs_ac", "vds_ac"])
        written.append(p("ac0"))
        lines += [".ac dec 10 1 1g sweep data=bias", ".data bias vgs_ac vds_ac", "+ 0.6 0.9", "+ 0.7 0.9", ".enddata"]
        write_measure(p("ma0"), [("* demo amplifier", ["vgs_ac", "vds_ac", "gain_dc", "ugf", "pm", "temper", "alter#"],
                                  rows)])
        written.append(p("ma0"))

        vgs = np.round(np.arange(0.0, 1.2001, 0.05), 10)
        vds_list = [0.2, 0.4, 0.6, 0.8, 1.0, 1.2]
        tables, rows = [], []
        for vd in vds_list:
            ov = np.log1p(np.exp((vgs - 0.4) / 0.05)) * 0.05
            idd = 0.5 * 2e-3 * ov ** 2 * (1 + 0.1 * vd) * np.tanh(vd / 0.2)
            gm = 2e-3 * ov * (1 + 0.1 * vd) * np.tanh(vd / 0.2) / (1 + np.exp(-(vgs - 0.4) / 0.05))
            tables.append(((vd,), vgs, {"i(vdd": -idd, "m_n_gm": gm}))
            rows.append([vd, float(idd.max()), temp, 1.0])
        write_post(p("sw0"), "vgs", ["i(vdd", "m_n_gm"], tables, sweep_names=["vds"])
        written.append(p("sw0"))
        lines.append(".dc vgs 0 1.2 0.05 vds 0.2 1.2 0.2")
        write_measure(p("ms0"), [("* demo dc", ["vds", "id_max", "temper", "alter#"], rows)])
        written.append(p("ms0"))

        # HB spectrum of a clipped 1 GHz sine: complex harmonics 0..9 (a + jb, v = a cos - b sin), n0/f0 columns
        nh, f0 = 9, 1e9
        ph = 2 * np.pi * (np.arange(1024) + 0.5) / 1024
        vin_t = 1.5 * np.sin(ph)
        vout_t = np.clip(vin_t * gain / 1000.0, -1.0, 1.0)
        def spectrum(sig):
            c = np.fft.rfft(sig)[:nh + 1] * 2.0 / sig.size
            c[0] /= 2.0
            return c
        k = np.arange(nh + 1, dtype=float)
        write_post(p("hb0"), "HERTZ", ["v(in)", "v(out)", "n0", "f0"],
                   [((), k * f0, {"v(in)": spectrum(vin_t), "v(out)": spectrum(vout_t), "n0": k, "f0": np.full(k.size, f0)})])
        written.append(p("hb0"))
        # phase noise vs offset: -20 dB/decade with a 100 kHz flicker corner (-30 dB/decade below it)
        fo = 10.0 ** np.linspace(3, 8, 51)
        write_post(p("pn0"), "HERTZ", ["phnoise"],
                   [((), fo, {"phnoise": -100.0 - 20 * np.log10(fo / 1e4) + 10 * np.log10(1 + 1e5 / fo)})])
        written.append(p("pn0"))
    if monte:
        num = 1 if nominal else 0
        tables, rows = [], []
        for k in range(mc_samples):
            idx = mc_first + k
            rk, ck = r * (1 + 0.05 * rng.randn()), c * (1 + 0.05 * rng.randn())
            t = _tgrid(0.0, 5e-6, 0.5e-6, 120 + int(rng.randint(0, 40)), rng)
            vin, vout, _ = _rc(t, rk, ck)
            tables.append(((float(idx),), t, {"v(in": vin, "v(out": vout}))
            rows.append([float(idx), rk * ck * math.log(9.0), rk * ck * math.log(2.0) + 5e-9, temp, 1.0])
        write_post(p("tr%d" % num), "TIME", ["v(in", "v(out"], tables, sweep_names=["monte_carlo"])
        written.append(p("tr%d" % num))
        write_measure(p("mt%d" % num), [("* demo monte carlo", ["index", "trise", "tdelay", "temper", "alter#"], rows)])
        written.append(p("mt%d" % num))
        lines.append(".tran 1n 5u sweep monte=%d firstrun=%d" % (mc_samples, mc_first))
    if deck:
        write_deck(p("sp"), lines)
        written.append(p("sp"))
    write_lis(p("lis"), "concluded", measures=[("trise", tau * math.log(9.0)), ("tdelay", tau * math.log(2.0))])
    written.append(p("lis"))
    return written


def demo_output(output_dir, stem, seed=0):
    """Three corner runs plus the Monte Carlo of tt_27 in two chunks (<label>__mc<first>-<last>)."""
    corners = [("tt_27", 1.0, 27.0), ("ss_125", 1.15, 125.0), ("ff_m40", 0.88, -40.0)]
    for k, (label, scale, temp) in enumerate(corners):
        demo_run(os.path.join(output_dir, label), stem, seed=seed + k, r=1e3 * scale, gain=1000.0 / scale, temp=temp,
                 monte=False)
    demo_run(os.path.join(output_dir, "tt_27__mc1-15"), stem, seed=seed + 10, nominal=False, mc_samples=15, mc_first=1)
    demo_run(os.path.join(output_dir, "tt_27__mc16-30"), stem, seed=seed + 11, nominal=False, mc_samples=15, mc_first=16)
    return output_dir
