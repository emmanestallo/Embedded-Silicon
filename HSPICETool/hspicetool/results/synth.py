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
               of the first server run's .ac0 header, not a copy of a real header).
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
           "quantize"]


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


def _record_header(title, codes, toks, record, straddle):
    """Header lines as one character stream (title, integer codes, names, terminator separated by one
    blank) cut into lines of `record` characters; the last line holds the rest. straddle = (token, k):
    blanks are added before that token so that a line break falls after its first k characters."""
    words = ["*"] + title.split() + (["1"] * len(toks) if codes else []) + list(toks) + ["$&%#"]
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
               title="HSPICETool synthetic data", codes=True, record=None, straddle=None):
    """Write an ASCII post file.

    names       signal names in file order (as stored, e.g. 'v(out' or 'onoise')
    tables      list of (sweep, x, columns): sweep = tuple of len(sweep_names) values (or ()), x array,
                columns {name: array}; a complex array is written as two columns (real, imaginary)
    per_line    numbers per line; sep the text between numbers on a line ('' = packed)
    codes       write integer tokens before the names (ignored by the readers)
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
    Returns the number of tables written.
    """
    names = list(names)
    sweep_names = list(sweep_names)
    toks = [xname] + names + sweep_names
    if record is not None:
        out = _record_header(title, codes, toks, int(record), straddle)
    else:
        if straddle is not None:
            raise ValueError("write_post: straddle needs record")
        out = ["* %s" % title, "* written by hspicetool.results.synth"]
        if codes:
            out.append(" ".join(["%8d" % 1] * (1 + len(names))))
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
