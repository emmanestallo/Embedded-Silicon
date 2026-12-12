"""
touchstone.py -- Touchstone v1 (.sNp) reader and writer.

Reader: any number of ports (from the .sNp extension, else inferred from the data), formats RI, MA
and DB, frequency units Hz/kHz/MHz/GHz, S parameters, and Y and Z parameters converted to S with
the option-line reference resistance R (v1 Y/Z data are normalised: y = Y·R, z = Z/R). H and G
parameters are refused. Values may wrap over any number of lines; `!` starts a comment. The
2-port order quirk (S11 S21 S12 S22) is honoured. A 2-port noise-parameter block (the frequency
drops to or below the last network frequency) becomes a second table 'noiseparam' with nfmin (dB),
gammaopt (complex) and rn (ohms, de-normalised from rn/R).

Result: Dataset with table 'sparam' (x 'hertz' in Hz, complex signals s11, s21, … or s1_10 style
names from 10 ports on), optional table 'noiseparam', scalars {'z0': R}.
"""
import os
import re
import tempfile

import numpy as np

from .dataset import WaveError, ResultTable, Dataset

__all__ = ["read_touchstone", "write_touchstone", "sparam_names"]

_FUNIT = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}
_FORMATS = ("RI", "MA", "DB")
_PARAMS = ("S", "Y", "Z", "H", "G")
_MAX_PORTS = 99


def sparam_names(nports):
    """Signal names in row-major order: s11 s12 … (s1_1 s1_2 … from 10 ports on)."""
    sep = "_" if nports >= 10 else ""
    return ["s%d%s%d" % (i + 1, sep, j + 1) for i in range(nports) for j in range(nports)]


def _parse_option(text, path, ln):
    toks = text.split()
    opt = {"funit": "GHZ", "param": "S", "fmt": "MA", "r": 50.0}
    i = 0
    while i < len(toks):
        t = toks[i].upper()
        if t in _FUNIT:
            opt["funit"] = t
        elif t in _PARAMS:
            opt["param"] = t
        elif t in _FORMATS:
            opt["fmt"] = t
        elif t == "R":
            if i + 1 >= len(toks):
                raise WaveError("%s:%d: option line: 'R' must be followed by the reference resistance" % (path, ln))
            try:
                opt["r"] = float(toks[i + 1])
            except ValueError:
                raise WaveError("%s:%d: option line: reference resistance %r is not a number" % (path, ln, toks[i + 1]))
            if not opt["r"] > 0:
                raise WaveError("%s:%d: option line: reference resistance must be positive, got %r" % (path, ln, toks[i + 1]))
            i += 1
        else:
            raise WaveError("%s:%d: option line: unknown field %r (expected Hz/kHz/MHz/GHz, S/Y/Z/H/G, RI/MA/DB, R <ohms>)"
                            % (path, ln, toks[i]))
        i += 1
    if opt["param"] in ("H", "G"):
        raise WaveError("%s:%d: %s parameters are not supported; export the file as S, Y or Z parameters"
                        % (path, ln, opt["param"]))
    return opt


def _split_records(vals, lns, nports, path, strict):
    """Network records and the trailing noise block. -> (net (nf, rec) array, noise (nn, 5) array) or None if not strict."""
    rec = 1 + 2 * nports * nports
    n = vals.size
    pos, last = 0, -np.inf
    starts = []
    while pos < n:
        f = vals[pos]
        if not f > last:
            if nports == 2 and starts:
                break                                     # noise-parameter block
            if not strict:
                return None
            raise WaveError("%s:%d: frequency %g is not above the previous one (%g); network data must be in increasing frequency"
                            % (path, lns[pos], f, last))
        if pos + rec > n:
            if not strict:
                return None
            raise WaveError("%s:%d: the file ends inside the record of frequency %g: %d values expected (%d-port), %d found"
                            % (path, lns[pos], f, rec, nports, n - pos))
        starts.append(pos)
        last = f
        pos += rec
    net = vals[:pos].reshape(-1, rec) if starts else np.zeros((0, rec))
    rest = vals[pos:]
    noise = None
    if rest.size:
        if rest.size % 5:
            if not strict:
                return None
            raise WaveError("%s:%d: noise-parameter block: %d values, not a multiple of 5 (f, NFmin, |Gopt|, angle, Rn/R)"
                            % (path, lns[pos], rest.size))
        noise = rest.reshape(-1, 5)
        if np.any(np.diff(noise[:, 0]) <= 0):
            k = int(np.nonzero(np.diff(noise[:, 0]) <= 0)[0][0]) + 1
            if not strict:
                return None
            raise WaveError("%s:%d: noise-parameter frequencies must increase (%g after %g)"
                            % (path, lns[pos + 5 * k], noise[k, 0], noise[k - 1, 0]))
    return net, noise


def _to_complex(a, b, fmt):
    if fmt == "RI":
        return a + 1j * b
    mag = a if fmt == "MA" else 10.0 ** (a / 20.0)
    return mag * np.exp(1j * np.deg2rad(b))


def read_touchstone(path):
    """Read a Touchstone v1 file -> Dataset (see the module docstring)."""
    path = str(path)
    m = re.search(r"\.s(\d+)p$", path, re.IGNORECASE)
    nports = int(m.group(1)) if m else None
    if nports is not None and not 1 <= nports <= _MAX_PORTS:
        raise WaveError("%s: %d ports from the file name; 1 … %d supported" % (path, nports, _MAX_PORTS))
    vals, lns = [], []
    opt, first_count = None, None
    try:
        fh = open(path, "r", encoding="utf-8", errors="replace")
    except (IOError, OSError) as e:
        raise WaveError("%s: cannot open: %s" % (path, e))
    with fh:
        for ln, line in enumerate(fh, 1):
            s = line.split("!", 1)[0].strip()
            if not s:
                continue
            if s.startswith("#"):
                if opt is None:
                    opt = _parse_option(s[1:], path, ln)
                continue
            if s.startswith("["):
                raise WaveError("%s:%d: keyword %s: Touchstone 2 files are not supported; save the data as Touchstone 1"
                                % (path, ln, s.split()[0]))
            toks = s.split()
            if first_count is None:
                first_count = len(toks)
            for t in toks:
                try:
                    vals.append(float(t))
                except ValueError:
                    raise WaveError("%s:%d: %r is not a number" % (path, ln, t))
                lns.append(ln)
    if opt is None:
        opt = {"funit": "GHZ", "param": "S", "fmt": "MA", "r": 50.0}
    if not vals:
        raise WaveError("%s: no network data" % path)
    vals = np.asarray(vals, dtype=np.float64)
    lns = np.asarray(lns, dtype=np.int64)

    if nports is None:
        cands = [k for k in range(1, _MAX_PORTS + 1)
                 if first_count == 1 + 2 * k * k or (k >= 3 and first_count == 1 + 2 * min(k, 4))]
        # a port count that explains all data without a noise block wins over a 2-port with noise
        for allow_noise in (False, True):
            for k in cands:
                r = _split_records(vals, lns, k, path, strict=False)
                if r is not None and (allow_noise or r[1] is None):
                    nports = k
                    break
            if nports is not None:
                break
        if nports is None:
            raise WaveError("%s: cannot infer the number of ports from %d values on the first data line; "
                            "name the file .sNp (e.g. .s2p)" % (path, first_count))
    net, noise = _split_records(vals, lns, nports, path, strict=True)
    if net.shape[0] == 0:
        raise WaveError("%s: no network data" % path)

    fscale = _FUNIT[opt["funit"]]
    freq = net[:, 0] * fscale
    nf = freq.size
    pairs = net[:, 1:].reshape(nf, nports * nports, 2)
    c = _to_complex(pairs[:, :, 0], pairs[:, :, 1], opt["fmt"])
    if nports == 2:                                       # S11 S21 S12 S22
        mat = np.empty((nf, 2, 2), dtype=np.complex128)
        mat[:, 0, 0], mat[:, 1, 0], mat[:, 0, 1], mat[:, 1, 1] = c[:, 0], c[:, 1], c[:, 2], c[:, 3]
    else:
        mat = c.reshape(nf, nports, nports)
    if opt["param"] in ("Y", "Z"):
        eye = np.eye(nports)
        a, b = (mat - eye, mat + eye) if opt["param"] == "Z" else (eye - mat, eye + mat)
        try:
            mat = np.linalg.solve(b, a)                   # (z+I)^-1 (z-I) = (z-I)(z+I)^-1: they commute
        except np.linalg.LinAlgError:
            raise WaveError("%s: %s parameters cannot be converted to S (singular matrix at some frequency)"
                            % (path, opt["param"]))

    names = sparam_names(nports)
    cols = dict((names[i * nports + j], mat[:, i, j].copy()) for i in range(nports) for j in range(nports))
    tables = [ResultTable.from_arrays("sparam", "hertz", "Hz", freq, cols, units=dict((n, "") for n in names))]
    if noise is not None:
        r = opt["r"]
        ncols = {
            "nfmin": noise[:, 1].copy(),
            "gammaopt": noise[:, 2] * np.exp(1j * np.deg2rad(noise[:, 3])),
            "rn": noise[:, 4] * r,
        }
        tables.append(ResultTable.from_arrays("noiseparam", "hertz", "Hz", noise[:, 0] * fscale, ncols,
                                              units={"nfmin": "dB", "gammaopt": "", "rn": "Ω"}))
    label = os.path.splitext(os.path.basename(path))[0]
    return Dataset(label=label, path=path, tables=tables, scalars={"z0": float(opt["r"])})


def _fmt_pair(c, fmt):
    if fmt == "RI":
        a, b = c.real, c.imag
    else:
        mag = abs(c)
        a = mag if fmt == "MA" else (20.0 * np.log10(mag) if mag > 0 else -400.0)
        b = np.degrees(np.angle(c))
    return "%.17g %.17g" % (a, b)


def write_touchstone(path, freq, s, z0=50, fmt="RI", noise=None, freq_unit="Hz"):
    """Write S parameters as Touchstone v1.

    freq (nf,) in Hz, increasing; s (nf, N, N) complex (or (nf,) for one port); fmt 'RI', 'MA' or 'DB';
    freq_unit 'Hz', 'kHz', 'MHz' or 'GHz' (the unit written in the file). noise (2-port only) =
    (f, nfmin_dB, gammaopt complex, rn_ohms), written after the network data. The file is written
    to a temporary name and renamed, so a failed write leaves an existing file intact.
    """
    fmt = str(fmt).upper()
    if fmt not in _FORMATS:
        raise WaveError("write_touchstone: format %r; use RI, MA or DB" % (fmt,))
    fu = str(freq_unit).upper()
    if fu not in _FUNIT:
        raise WaveError("write_touchstone: frequency unit %r; use Hz, kHz, MHz or GHz" % (freq_unit,))
    freq = np.asarray(freq, dtype=np.float64).reshape(-1)
    s = np.asarray(s, dtype=np.complex128)
    if s.ndim == 1:
        s = s.reshape(-1, 1, 1)
    if s.ndim != 3 or s.shape[1] != s.shape[2] or s.shape[0] != freq.size:
        raise WaveError("write_touchstone: s must have shape (%d, N, N), got %r" % (freq.size, s.shape))
    if freq.size > 1 and np.any(np.diff(freq) <= 0):
        raise WaveError("write_touchstone: frequencies must increase")
    n = s.shape[1]
    scale = _FUNIT[fu]
    lines = ["! Touchstone v1, %d-port, written by HSPICETool" % n,
             "# %s S %s R %.17g" % (fu, fmt, float(z0))]
    for k in range(freq.size):
        f = "%.17g" % (freq[k] / scale)
        if n == 1:
            lines.append(f + " " + _fmt_pair(s[k, 0, 0], fmt))
        elif n == 2:
            m = s[k]
            lines.append(" ".join([f] + [_fmt_pair(c, fmt) for c in (m[0, 0], m[1, 0], m[0, 1], m[1, 1])]))
        else:
            for i in range(n):
                row = [_fmt_pair(c, fmt) for c in s[k, i]]
                for j in range(0, n, 4):
                    head = f if (i == 0 and j == 0) else " " * len(f)
                    lines.append(head + " " + " ".join(row[j:j + 4]))
    if noise is not None:
        if n != 2:
            raise WaveError("write_touchstone: noise parameters exist for 2-ports only")
        nf_, nfmin, gopt, rn = [np.asarray(a).reshape(-1) for a in noise]
        lines.append("! noise parameters: f NFmin(dB) |Gopt| angle(deg) Rn/R")
        for k in range(nf_.size):
            lines.append("%.17g %.17g %.17g %.17g %.17g" % (nf_[k] / scale, nfmin[k], abs(gopt[k]),
                                                            np.degrees(np.angle(gopt[k])), rn[k] / float(z0)))
    path = str(path)
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".snp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
