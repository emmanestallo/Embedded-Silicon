"""
postfile.py -- HSPICE ASCII waveform files (`.option post=2 post_version=2001`): .tr#, .sw#, .ac# and others.

Where the layout knowledge comes from
-------------------------------------
Only from the engineer's reader `GMIDTool/gmid_char.py` (`read_sw0`, `_to_float`, `_FLOAT`,
`_table_report`), which is in use on real HSPICE output, plus self-consistency checks on the data.
The facts it encodes, and therefore the only ones relied on here:
  R1  the header is the text before the terminator `$&%#`; it is split on whitespace and compared
      in lower case; everything before the independent-variable name is ignored;
  R2  the signal names follow the independent-variable name (`hertz` in AC files, the swept name
      in DC files); outer-sweep name(s) may follow the signal names;
  R3  numbers have a decimal point and an exponent, either `E` + sign + 2 digits or, for 3-digit
      exponents, sign + 3 digits without the `E` (`0.1234567-101`); fields may touch without a
      separator (`0.3242995E-15-.1216721E-15`);
  R4  every table ends with a value > 1e29;
  R5  with an outer sweep, each table starts with its sweep value(s) (one per SWEEP DATA column);
  R6  in AC files plain voltages/currents take two columns (real, imaginary), names containing
      `noise` take one;
  R7  names can be decorated, e.g. `onoise(mag`.
Observed on the first server run (2026-12-12, HSPICE 2020 or newer, engineer's server, the self-check's
RC deck with POST=2 POST_VERSION=2001 PROBE=1; main case only):
  O1  `.tr0`: the independent variable is written `TIME` (A1 confirmed); `.tr1` of `.TRAN ... SWEEP cval
      POI 3 ...`: 3 tables, each led by its sweep value (R5 confirmed on a real file);
  O2  `.sw0` of `.DC vin 0 1 0.1`: the independent variable is written `VOLTS`, not the source name
      (`VOLTS v(in v(out i(vin`, one table of 11 rows x 4 columns);
  O3  `.ac0` of `.AC` + `.NOISE`: `HERTZ v(out vdb(out vp(out onoise(mag inoise(m ag` -- a header line
      break falls inside the name `inoise(mag`, so the header is a character stream cut into lines;
      `onoise(mag` in the same file is intact.
Observed on the second server run (2026-12-13, same setup, `--selfcheck --rf`):
  O3' the main case reads completely: header lines of fixed length 80 with `inoise(m` + `ag` joined (H1-H3), AC
      and noise values as expected, `.hb0` with the independent variable `HERTZ` (A8 for .hb#);
  O4  `.ac0` of `.AC POI 1 1MEG SWEEP rser 10 100 10` with `.LIN noisecalc=1` and `.PROBE AC nfmin nf rn gamma_opt
      g_as s21(db) s11(db) s22(db) k_stability_factor`: names after the last integer token
      `HERTZ nfmin(db nf(db rn(mag gamma_op(mag g_as(mag s21(db s11(db s22(db k_stabil(mag rser` -- the base name
      cut to 8 characters (gamma_opt -> gamma_op, k_stability_factor -> k_stabil), a type word after an unclosed
      parenthesis, the sweep name last; 10 tables of 11 values (the rser value, then one row of 10 real columns:
      every signal ONE real column, gamma_op(mag and k_stabil(mag included). Meaning (checked against the
      self-check's closed forms): nf(db nfmin(db in dB (10*log10 of the power ratio), rn(mag RN in ohms,
      gamma_op(mag |Gamma_opt| only (no phase in the file), g_as(mag a linear power ratio, k_stabil(mag linear.
      Header layout of that file (engineer's description): the first line starts with six 4-digit fields
      without separators `0001 0009 0001 0000 0000 2001` followed directly by the title, then title, date and
      copyright text, the number of sweep members (10), 10 integer type codes (HERTZ and one per signal, none
      for the sweep name), the 11 names, `$&%#`; header lines of 80 characters; 13-character numbers, 6 per line.
Observed on the third server run (2026-12-13, `--selfcheck --rf`, 118 checks, 0 failed; engineer's report):
  O5  the typed probes `gamma_opt(m) gamma_opt(p)` are accepted and written `gamma_op(mag` and `gamma_op(phase`,
      the phase in degrees;
  O6  header count fields (first three) and names: rc.tr0 and rc.sw0 `0004 0000 0000` (4 names: TIME/VOLTS v(in
      v(out i(vin); swept rc__p2.tr0 `0004 0000 0001` (5 names, the sweep name last); rc.ac0 `0002 0004 0000`
      (HERTZ v(out vdb(out vp(out onoise(mag inoise(mag; v(out complex, the other four real); nf_lin.ac0 `0001 0010
      0001` (12 names, all 10 signals real). The first field counts the independent variable and the plain node
      voltages/currents, the second the typed/scalar outputs; in the two frequency-domain files seen the first
      group is complex and the second real (columns per row = 1 + 2*(first - 1) + second). Seen on two .ac0 files
      only; .hb0 differs (O7).
Observed on the fourth server run (2026-12-13, `--selfcheck --pn`: 119 checks, 8 failed with one cause; engineer's
report and description of the 27 C osc_pn.pn0, values checked by the orchestrator):
  O7  .HBOSC + .PHASENOISE (method=0) with the cur= source run and converge. osc_pn.hb0: `HERTZ v(out) n0 f0`,
      v(out) complex (peak phasors), n0 and f0 real, count fields `0004 0000 0000`: the .hb0 counts all its names
      in field 1, the real index columns included, so the complex/real reading of the groups (O6) does not
      describe .hb0 (C4 keeps n<k> f<k> real). osc_pn.pn0: the phase noise asked for by `.PROBE PHASENOISE
      phnoise` is written as `nlp_l(f)` (NLP = method 0): one real column (A3), unit dBc/Hz, found by a request
      for phnoise (dataset.ResultTable.resolve); its values are single-sideband L(f) in dBc/Hz (within 0.007 dB of
      the closed form). Layout: header lines of 80 characters; line 1 the count fields `0001 0001 0000 0000 0000
      2001` glued to the title; title, date and copyright over lines 1-3; on line 3 the member count `0` glued to
      `carrier_mag:1.000020e+00` (one token, not an integer token, so it does not move the name list; the value
      is kept as info['carrier_mag']); line 4 the integer codes 2 and 166, the names, `$&%#`. Data: 13-character
      numbers, 6 per line, lower-case exponent, x as `1.0000000e+03`, y as `-1.327974e+02` (different mantissa
      lengths, same width), the end marker `1.0000000e+30` alone on the last line. NOT observed in this format:
      positive y values, three-digit exponents, a swept .pn#; the names of methods 1 and 2 (the pattern
      `<letters, digits, _>_l(f)` is the tool's assumption) and of phnoise(element).
Observed on the engineer's server (2026-12-14, the installed HSPICE, header copyright year 2021; engineer's description
of a .snf0, names below with a generic node name):
  O8  .SNOSC with an SNFD voltage probe and an SNFD frequency probe, POST=2, POST_VERSION=9601 in this file. Header
      lines of 80 characters; the count fields are FIVE 4-digit fields `0005 0000 0000 0000 9601` (four counts, then
      the post version; C1), field 1 counts all five names as the .hb0 of O7 does; a line of five integer type codes,
      then `HERTZ par(hertz) v(out) n0 f0`, `$&%#`. Data: 11-character numbers (`1.00000e+09`, `-2.1037e-01`), seven
      values per row: HERTZ (real, k*f0 for k = 0 .. N), par(hertz) as TWO values (a complex pair; 0.0 in every row
      of the observed file), v(out) complex (two values), n0 real (the harmonic index k), f0 real (the oscillation
      frequency, the same in every row); one table (88 rows in the observed file), no sweep, end marker
      `1.00000e+30`. The name rule (A3: par( one real column) does not explain this table; the count rule (C4) does
      and is used ('width_rule' 'counts', with a warning naming par(hertz)). The same file without the frequency
      probe (`HERTZ v(out) n0 f0`, counts 0004) reads under both rules alike. The deck gives no hint for the RF
      kinds (collect.hints_from_deck reads .TRAN .AC .DC only), so the table carries the same "layout inferred"
      warning as the .hb0 of O7. NOT observed: .SN without an oscillator (driven SN),
      the byte layout of a parameter sweep (a swept .snf0 is read into one member per sweep value on the server:
      engineer's report of 2026-12-14, the viewer shows one stem plot per sweep value; the file itself was not
      described, and the swept file of the synthetic writer, results/synth.py write_snosc_post, is by analogy),
      more than one tone (n1 f1 ...), the SNFD probe of a current, three-digit
      exponents in this format, POST_VERSION=2001 for this file (expected: six count fields as in O6/O7).
Still not observed: `VOLTS`-like names for current-source or parameter DC sweeps; the other HSPICE RF files
(A8); .printpn0; Monte Carlo files.
What this module adds (the tool's own inference -- to be confirmed on a real run):
  A1  the transient independent variable is named `time` (observed, O1);
  A2  the name list starts after the last integer-looking header token (the independent-variable
      name is searched there only);
  A3  besides R6, names that are by their meaning single real quantities take one column in
      frequency-domain files: the typed forms vdb( vdbm( vm( vp( vpd( vpr( vr( vi( vt( and the
      current equivalents, par(, vswr(, the scalars nf nfmin rn phnoise ssnf dsnf jitter la ltotal hertz
      the phase-noise name `<method>_l(f)` of the .pn# (nlp_l(f), O7),
      and the .LIN two-port outputs vn2 in2 gn g_as g_max g_msg g_tumax g_u k_stability_factor
      mu_stability_factor (plain or decorated), and the harmonic-index / tone-frequency columns n<k> f<k>;
      the .LIN quantities gamma_opt zopt yopt zcor ycor rhon and the network parameters sNN yNN zNN hNN
      (also s(m,n)) are complex (two columns) when written plain and one real column in their typed forms
      (db) (m) (p) (pd) (pr) (r) (i) (t) (td); after O4: a name `base(type` whose base is one of these scalar /
      .LIN bases, written in full or cut to its first 8 characters (linparams.parse_name), is one real column
      whatever the type word (a word outside db mag m p pd ph... pr r re real i im imag t td gives a warning);
      a plain complex .LIN name stays two columns, and other bases (`v(mag`: a node called mag) keep R6;
  A4  the outer-sweep names are the last n_sweep header tokens; a token `sweep` just before them
      is a keyword, not a signal, and fixes n_sweep to the number of names after it (the `.ev#`
      header printed in the HSPICE RF user guide p.274: `hertz v(in) v(out) n0 f0 n1 f1 sweep
      env_time`);
  A5  units come from the names only (see `unit_of`; `volts` -> V from O2); collect replaces the x
      unit of a .DC table from the deck when the file's x name is not the deck's sweep variable;
  A6  fixed-width conversion is used when every number of a chunk has the same length and the
      lines are whole multiples of it (derived from the data, no documented width is assumed);
      otherwise the regex tokenizer with the `_FLOAT` semantics is used;
  A7  a nested DC sweep written as one flat table (the second branch of `read_sw0`) is split
      into equal monotonic segments; the outer values are not in the file then;
  A8  HSPICE RF files: the HSPICE RF user guide states that .hb#, .sn# and .hr# have the format of
      the .tr# file and .ev# that of .hb# plus an env_time sweep; so every RF waveform file is opened
      with this reader, with the expected independent variable of its suffix (_SUFFIX) and plain
      v( i( p( signals complex in frequency-domain files. For hb and env spectra the x check is
      relaxed to "non-decreasing, or the same harmonic list in every sweep member" (mixing
      products need not be sorted); a warning says so when it is used;
  A9  .LIN noisecalc=1 outputs probed with .PROBE AC go to the .ac# file with the column rules of A3; with
      `.AC POI 1 f SWEEP var` every sweep member holds one frequency point (O4). Two forms are read: the 2008
      guide's (plain names, NFMIN NF G_AS power ratios, GAMMA_OPT complex) and the observed one (O4). The reader
      converts nothing; results/linparams.py gives every consumer the canonical value of either form.

Header count fields (C1-C4, from the engineer's description of the files of O4 and O6):
  C1  a header that starts with 24 digits is read as six 4-digit fields: (1) the independent variable and the
      plain node voltages/currents, (2) the typed and scalar outputs, (3) sweep parameters, two fields seen as
      0000, post version (`info["header_counts"]`, None without them; its keys 'independent' and 'probes' hold
      fields 1 and 2 under their first, narrower names); a header whose fifth 4-digit field is 9007 or 9601 is read
      as five fields: (1)-(3) as above, one field seen as 0000, post version (POST_VERSION=9601, O8; the 9007 form
      is not observed). 'fields' lists them as read, 'post_version' is the last;
  C2  the counts are used only when fields 1 + 2 + 3 equal the number of header names (tokens after the last
      integer token) of the tokenisation in use;
  C3  they are a preference, never a reason to reject: when several layouts fit (no deck hint, or the B2 tie),
      the one whose sweep count is the third field is taken ("layout inferred" warning naming it); a deck hint
      that disagrees with the third field is kept, with a warning naming both numbers;
  C4  column widths of a frequency-domain file come from the names (A3/R6); only when that rule gives no fitting
      layout for the candidate the counts describe (x the first name, the third field as sweep count) are the
      widths taken from the counts: the field-1 signals complex, the next field-2 signals real (O6, seen on two
      .ac0 files), except the harmonic-index and tone-frequency columns n<k> f<k>, which stay one real column
      (the .hb0 and the .snf0 count every name in field 1, O7, O8; the .snf0's par(hertz) is complex by this rule,
      as observed). info['width_rule'] says which rule gave the widths ('names' or 'counts') and info['widths']
      {signal: (columns used, name rule, count rule or None)}; a warning names the signals whose width differs.
      When both rules fit and disagree, the name rule is kept and a warning says so. Time-domain files: one
      column per signal, the counts are not used for widths.

Header tokenisation (because of O3):
  H1  the header keeps its physical lines; it is "fixed-record" when it has at least two lines before
      the last one and all of them have one length (after removing CR/LF only);
  H2  "plain" splits on whitespace including line breaks (R1); "joined" removes a line break that has a
      non-blank character on both sides (the two pieces form one token) and splits elsewhere as plain --
      except after an integer token when the next line does not start with a digit (a line of integer
      codes followed by a line of names, as in a free-form header, is not glued into '1HERTZ');
  H3  trial order: fixed-record header joined, then plain; otherwise plain, then joined (only one of
      them when both give the same tokens). The first tokenisation on which B1/B2 find a layout is used;
      when it is not the first one tried, a warning names the joined or split tokens. Tokens merged by
      the tokenisation used are listed in `info["joined_names"]` (e.g. ['inoise(m+ag']), not as a
      warning. The B3 inference runs on the first tokenisation only (on a split name it can find a wrong
      layout that fits, as O3 showed);
  H4  a terminator `$&%#` cut by a line break is accepted (`info["terminator_cut"]`).
  The real layout of the header before the names (count fields, title, date) is not known; only the
  tokens after the last integer token are used.

Which layout applies (independent-variable column and number of leading sweep values per table):
  B1  the first candidate is always the first name token (after the last integer token) with the
      sweep count(s) hinted by the caller (`collect.hints_from_deck` reads the tool-generated deck);
      a hinted x name that differs from it does not block it (O2: the deck sweeps `vin`, the file
      says `VOLTS`). For kinds with a fixed expected name (`time`, `hertz`): when the first name
      token differs, the tokens with the expected name are tried instead and a warning says so;
  B2  when several sweep counts fit for that token: x strictly monotonic in every table ranks before x
      merely non-decreasing; if still tied and the file holds exactly one table, 0 sweep values is
      preferred with a "layout inferred" warning that lists the alternatives; otherwise a ResultError;
  B3  only when nothing fits there: inference -- every header token after the last integer token is
      tried as the independent variable with n_sweep = 0, 1, 2, 3 (first with the hinted counts when no
      x name is hinted); exactly one accepted candidate is used (a warning names it), none or several
      raise a ResultError that lists the header tokens, the table sizes and what was tried.
  A candidate is accepted only if its column count divides every complete table exactly and its
  independent variable is monotonic in every table (strictly for time and hertz; checked on the first
  values of every table). The table keeps the x name as written in the file (`VOLTS`).

Table facts in `info` besides the layout: tokenisation ('plain'/'joined'), header_fixed_record,
header_record_length (None unless fixed-record), terminator_cut, joined_names, header_counts (C1), index_values
(the first-row value of every n<k> f<k> column per sweep member, from the values read at open; f0 of an .HBOSC or
.SNOSC file is the oscillation frequency), index_max (the largest value of those columns per member, None unless
the values read at open hold the whole member: the highest harmonic index for n<k>).

Name normalisation for lookup (the stored names stay as in the file):
  N1  case and whitespace are ignored (dataset.canonical_name): `V( OUT )` finds `v(out`;
  N2  a missing closing parenthesis is restored: `v(out` is also found as `v(out)`;
  N3  `onoise(mag` / `onoise(m` (and inoise) are also found as `onoise`, unless a plain one exists;
  N4  a name that occurs twice in one file is stored as `name#2`, `name#3`, ... (warning); `v(out#2` is also found
      as `v(out)#2`, the form the viewer shows (dataset.display_name, a rule of every ResultTable);
  N5  a typed scalar / .LIN name is also found by its full canonical spellings: `gamma_op(mag` as gamma_opt(mag)
      or gamma_opt(m), `k_stabil(mag` as k_stability_factor(m), `nfmin(db` as nfmin(db); a plain request
      (nfmin, k_stability_factor) finds the stored typed name only when it is the one stored form of its base
      (with gamma_opt(m) and gamma_opt(p) stored, a plain gamma_opt finds nothing).

Laziness: opening a file reads the header and scans the data once for the table ends (R4) without
converting the numbers; the numbers of a table are converted on first access, in chunks, into
float64 (complex128 for AC voltages/currents). A truncated last table (simulation running or
aborted) gives its complete rows and a warning. Binary output (POST=1) is not supported.
"""
import os
import re
from collections import OrderedDict, namedtuple

import numpy as np

from .dataset import WaveError, ResultTable, canonical_name, is_phase_noise_lf
from .linparams import REAL_AC_NAMES, REAL_LIN_NAMES, parse_name, typed_aliases

__all__ = ["ResultError", "PostTable", "open_post", "is_post_file", "kind_from_suffix", "split_suffix",
           "suffix_label", "default_xname", "WAVE_SUFFIXES", "unit_of", "lookup_aliases", "parse_number", "TERMINATOR",
           "is_index_column"]

TERMINATOR = b"$&%#"
_END_MIN = 1e29                      # R4: a value above this ends a table
_CHUNK = 8 << 20                     # bytes per conversion chunk
_HEADER_LIMIT = 64 << 20             # give up looking for the terminator after this many bytes
_HEAD_VALUES = 256                   # values read at open from the start of every table
_HEAD_VALUES_FIRST = 8192            # ... and from the first two tables
_MAX_SWEEP = 3                       # n_sweep tried by inference: 0 .. 3

# R3: same semantics as gmid_char._FLOAT (written independently for bytes)
_FLOAT = re.compile(rb"[-+]?(?:\d+\.\d*|\.\d+)(?:[Ee][-+]\d\d|[-+]\d\d\d)")
_INT_TOKEN = re.compile(r"^[-+]?\d+$")

_POST_FIX = "set .option post=2 post_version=2001 (the tool's default) and rerun the simulation"

# A3: frequency-domain quantities that are single real numbers (typed forms of HSPICE and HSPICE RF,
# scalar noise / phase-noise / jitter outputs, harmonic index n<k> and tone frequency f<k> columns)
_REAL_AC_PREFIX = ("vdb(", "vdbm(", "vm(", "vp(", "vpd(", "vpr(", "vr(", "vi(", "vt(",
                   "idb(", "idbm(", "im(", "ip(", "ipd(", "ipr(", "ir(", "ii(", "it(", "par(")
_REAL_AC_NAMES = REAL_AC_NAMES     # nf nfmin rn phnoise ssnf dsnf onoise inoise jitter la ltotal hertz (linparams)
_INDEX_COLUMN = re.compile(r"^[nf]\d+$")            # n0 f0 n1 f1 of the .ev#/.hb# layout (RF guide p.274)
# .LIN two-port outputs [cmdref .LIN]: real scalars (power ratios, noise resistances/conductances, stability)
_REAL_LIN_NAMES = REAL_LIN_NAMES   # vn2 in2 gn g_as g_max g_msg g_tumax g_u k_stability_factor mu_stability_factor
# complex when written plain, one real column in a typed form such as s21(db) or y(3,1)(m) (A3)
_COMPLEX_LIN = re.compile(r"^(?:[syzh]\d\d|[syzh]\(\d+,\d+\)|gamma_opt|zopt|yopt|zcor|ycor|rhon)"
                          r"(?P<typed>\((?:db|m|p|pd|pr|r|i|t|td)\)?)?$")

# Suffix letters -> (kind, label, expected independent variable, domain). tr/sw/ac from the HSPICE manuals;
# the RF files from the HSPICE RF user guide, Table 3 and chapter text (reference notes section 1 and 3).
# domain 'freq': plain v( i( p( signals are complex (two columns); 'time': every signal one column.
_SUFFIX = {
    "tr": ("tran", "Transient", "time", "time"),
    "sw": ("dc", "DC sweep", None, "time"),
    "ac": ("ac", "AC / noise", "hertz", "freq"),
    "hb": ("hb", "Harmonic balance (HB, HBOSC, HBAC)", "hertz", "freq"),
    "hr": ("hbtran", "HB time domain (HBTRAN)", "time", "time"),
    "xf": ("hbxf", "HB transfer function (HBXF)", "hertz", "freq"),
    "pn": ("pn", "HB noise / phase noise (HBNOISE, PHASENOISE, ACPHASENOISE)", "hertz", "freq"),
    "snpn": ("snpn", "SN noise / phase noise (SNNOISE, PHASENOISE)", "hertz", "freq"),
    "jt": ("jitter", "Jitter (PHASENOISE JITTER)", "time", "time"),
    "sn": ("sn", "Shooting Newton, time domain", "time", "time"),
    "snf": ("snf", "Shooting Newton, spectrum (SNFD)", "hertz", "freq"),
    "snac": ("snac", "SN small-signal AC (SNAC)", "hertz", "freq"),
    "snxf": ("snxf", "SN transfer function (SNXF)", "hertz", "freq"),
    "ptn": ("ptn", "Periodic time-dependent noise (PTDNOISE)", "hertz", "freq"),
    "snptn": ("snptn", "Periodic time-dependent noise, SN (PTDNOISE)", "hertz", "freq"),
    "ev": ("env", "Envelope (ENV, ENVOSC)", "hertz", "freq"),
    "fe": ("envfft", "Envelope FFT (ENVFFT)", "hertz", "freq"),
    "hl": ("hblin", "HB linear network (HBLIN)", "hertz", "freq"),
    "ls": ("hblsp", "HB large-signal S-parameters (HBLSP)", "hertz", "freq"),
    "ss": ("hblss", "HBLSP small-signal", "hertz", "freq"),
    "snft": ("snft", "SN Fourier transform (SNFT)", "hertz", "freq"),
    "trnz": ("trannoise", "Transient noise autocorrelation (TRANNOISE)", None, "time"),
}
# kinds whose x is a harmonic list (mixing products need not be sorted): relaxed x check
_RELAXED_X = ("hb", "env")
WAVE_SUFFIXES = tuple(sorted(_SUFFIX))                      # letters of the known waveform-file suffixes
_KIND = dict((k, v[0]) for k, v in _SUFFIX.items())
_DEFAULT_X = dict((v[0], v[2]) for v in _SUFFIX.values() if v[2])      # A1 and R2
_FREQ_KINDS = set(v[0] for v in _SUFFIX.values() if v[3] == "freq")


class ResultError(WaveError):
    """Error of a result-file reader: names the file, the position, what was expected and what to check."""


# ---------------------------------------------------------------------------------------- helpers
def split_suffix(suffix):
    """'tr0' -> ('tr', 0); '.AC12' -> ('ac', 12); 'p2d3' -> ('p2d', 3); 'lis' -> ('lis', None)."""
    s = str(suffix).lstrip(".").lower()
    if s.startswith("p2d") and s[3:].isdigit():
        return "p2d", int(s[3:])
    m = re.match(r"^([a-z_]+)(\d*)$", s)
    if not m:
        return s, None
    return m.group(1), (int(m.group(2)) if m.group(2) else None)


def kind_from_suffix(suffix):
    """Analysis kind of a waveform-file suffix: tr -> 'tran', sw -> 'dc', ac -> 'ac', hb -> 'hb', hr -> 'hbtran',
    snpn -> 'snpn', ev -> 'env' ... (see _SUFFIX); any other -> its letters."""
    letters = split_suffix(suffix)[0]
    return _KIND.get(letters, letters)


def suffix_label(suffix):
    """Display label of a waveform-file suffix ('Harmonic balance (HB, HBOSC, HBAC)'); '' if unknown."""
    v = _SUFFIX.get(split_suffix(suffix)[0])
    return v[1] if v else ""


def default_xname(kind):
    """Expected independent variable of a kind ('time', 'hertz') or None."""
    return _DEFAULT_X.get(kind)


def parse_number(tok):
    """One number with the `_FLOAT` semantics of gmid_char (R3): '0.1234567-101' -> 1.234567e-102."""
    if isinstance(tok, bytes):
        tok = tok.decode("latin-1")
    if len(tok) >= 5 and tok[-4] in "+-" and tok[-5] not in "Ee":
        return float(tok[:-4] + "e" + tok[-4:])
    return float(tok)


def unit_of(name, kind=None):
    """A5: unit from the name (and the file kind) only. time s, hertz Hz, v( V, i( A, onoise/inoise V/sqrt(Hz)
    (dB when decorated `(db`), vdb( idb( dB, vp( deg; RF guide: phnoise dBc/Hz, nf ssnf dsnf dB, jitter s;
    otherwise ''. In .ac# files (kind 'ac', where .LIN writes) nf is the .LIN noise factor, a power ratio:
    no unit; the .LIN outputs (nfmin, g_as, rn, gamma_opt, ...) are left unit-less as well. Typed scalar / .LIN
    names (A3, O4: nfmin(db, s21(db, gamma_op(phase ...): `(db` -> dB, phase -> deg or rad, group delay -> s;
    the magnitude/real/imaginary forms keep the unit of the plain name (none for the .LIN outputs). The tone-frequency
    columns f<k> of a frequency-domain file (or without a kind) Hz, the harmonic indices n<k> none (O7, O8); par(...)
    none (its unit depends on the expression)."""
    n = canonical_name(name)
    if n == "time":
        return "s"
    if n == "hertz":
        return "Hz"
    if _INDEX_COLUMN.match(n):
        return "Hz" if n[0] == "f" and (kind is None or kind in _FREQ_KINDS) else ""
    if n == "volts":                                     # x of a .DC voltage-source sweep (observed 2026-12-12)
        return "V"
    if n.startswith(("onoise", "inoise")):
        return "dB" if n[6:].startswith("(db") else "V/sqrt(Hz)"
    if is_phase_noise_lf(n):                             # nlp_l(f) of .PHASENOISE method=0 (O7)
        return "dBc/Hz"
    ln = parse_name(n)
    if ln is not None and ln.word is not None and ln.base != "phnoise":
        u = {"db": "dB", "phase_deg": "deg", "phase_rad": "rad", "delay": "s"}.get(ln.cls)
        if u is not None:
            return u
    base = n.split("(")[0]
    if base == "phnoise":
        return "dBc/Hz"
    if base in ("nf", "ssnf", "dsnf"):
        return "" if (kind == "ac" and base == "nf") else "dB"
    if base == "jitter":
        return "s"
    if n.startswith(("vdb(", "idb(")):
        return "dB"
    if n.startswith("vp("):
        return "deg"
    if n.startswith("v("):
        return "V"
    if n.startswith("i("):
        return "A"
    return ""


def lookup_aliases(name):
    """Extra lookup keys of a stored name (N2, N3, N5), canonical form."""
    n = canonical_name(name)
    out = []
    opened = n.count("(") - n.count(")")
    if opened > 0:
        out.append(n + ")" * opened)
    m = re.match(r"^([io]noise)\((mag|m)\)?$", n)
    if m:
        out.append(m.group(1))
    for k in typed_aliases(n):                           # N5: gamma_op(mag <- gamma_opt(mag) gamma_opt(m) ...
        if k not in out:
            out.append(k)
    return out


def is_index_column(name):
    """True for a harmonic-index / tone-frequency column name n<k> f<k> (n0 f0 n1 f1 ... of the .hb# .ev# .snf#
    layouts, O7 O8, RF guide p.274), case and whitespace ignored. The name alone decides: a consumer applies it only
    to tables of the harmonic kinds (a node voltage is never written as a bare f0)."""
    return _INDEX_COLUMN.match(canonical_name(name)) is not None


def _ac_width(name):
    """Columns of one signal of a frequency-domain file: R6 plus A3 and O4."""
    n = canonical_name(name)
    if "noise" in n or n.startswith(_REAL_AC_PREFIX) or n.startswith("vswr(") or _INDEX_COLUMN.match(n) or \
            is_phase_noise_lf(n):
        return 1
    ln = parse_name(n)
    if ln is not None and ln.word is not None:
        return 1          # O4: a known scalar/.LIN base (in full or cut to 8 characters) with a type word
    m = _COMPLEX_LIN.match(n)
    if m:
        return 1 if m.group("typed") else 2
    base = n.split("(")[0]
    if n in _REAL_AC_NAMES or base in _REAL_AC_NAMES or base in _REAL_LIN_NAMES:
        return 1
    return 2


class PostTable(ResultTable):
    """ResultTable of a post file, with lookup aliases (N2, N3), warnings and file facts in `info`."""

    def __init__(self, analysis, xname, xunit, names, units=None, sweep_name=None, sweep_values=None, blocks=None,
                 aliases=None, warnings=None, info=None):
        ResultTable.__init__(self, analysis, xname, xunit, names, units, sweep_name, sweep_values, blocks)
        self.aliases = {}
        for key, stored in (aliases or {}).items():
            if ResultTable.resolve(self, key) is None:
                self.aliases.setdefault(key, stored)
        self.warnings = list(warnings or [])
        self.info = dict(info or {})

    def resolve(self, name):
        r = ResultTable.resolve(self, name)
        if r is None:
            r = self.aliases.get(canonical_name(name))
        return r


# ------------------------------------------------------------------------------- chunk conversion
_Fixed = namedtuple("_Fixed", "w mat starts nf partial")


def _line_table(a):
    """Line starts and lengths (without the newline and a trailing CR) of a uint8 buffer."""
    nl = np.flatnonzero(a == 10)
    starts = np.concatenate(([0], nl + 1))
    ends = np.concatenate((nl, [a.size]))
    lens = ends - starts
    nz = lens > 0
    lens[nz] -= (a[ends[nz] - 1] == 13)
    return starts, lens


def _fixed_layout(buf, allow_partial):
    """A6: the fields of buf as an (n, w) uint8 matrix if the chunk is fixed-width, else None.

    `allow_partial`: the last line may end inside a field (truncated file); that field is dropped.
    """
    a = np.frombuffer(buf, dtype=np.uint8)
    if a.size == 0:
        return _Fixed(0, np.zeros((0, 1), np.uint8), np.zeros(0, np.int64), np.zeros(0, np.int64), False)
    starts, lens = _line_table(a)
    # field width from the first line with content: contiguous _FLOAT matches of one length
    w = 0
    for i in range(starts.size):
        if lens[i] == 0:
            continue
        line = buf[starts[i]:starts[i] + lens[i]].rstrip(b" \t")
        if not line:
            continue
        ms = list(_FLOAT.finditer(line))
        if not ms or ms[0].start() != 0:
            return None
        w = ms[0].end()
        pos = 0
        for m in ms:
            if m.start() != pos or m.end() - m.start() != w:
                return None
            pos = m.end()
        if pos != len(line) and not (allow_partial and i == starts.size - 1):
            return None
        break
    if w < 5:
        return None if w else _Fixed(0, np.zeros((0, 1), np.uint8), starts, np.zeros(starts.size, np.int64), False)
    partial = False
    clean = True
    bad = np.flatnonzero(lens % w)
    if bad.size:
        if bad.size > max(64, starts.size // 4):
            return None
        last = starts.size - 1
        for i in bad:
            seg = buf[starts[i]:starts[i] + lens[i]].rstrip(b" \t\r")
            n = len(seg)
            if n % w:
                if allow_partial and (i == last or not buf[starts[i] + lens[i]:].strip()):
                    n = n // w * w
                    partial = True
                else:
                    return None
            lens[i] = n
        clean = False
    if clean and not (a == 13).any():
        mat = a[a != 10].reshape(-1, w)
    else:
        total = int(lens.sum())
        base = starts - np.concatenate(([0], np.cumsum(lens)[:-1]))
        idx = np.repeat(base, lens) + np.arange(total)
        mat = a[idx].reshape(-1, w)
    if mat.shape[0]:
        d = (mat >= 48) & (mat <= 57)
        sign4 = (mat[:, -4] == 43) | (mat[:, -4] == 45)
        eform = ((mat[:, -4] == 69) | (mat[:, -4] == 101)) & ((mat[:, -3] == 43) | (mat[:, -3] == 45))
        nform = sign4 & d[:, -3] & (d[:, -5] | (mat[:, -5] == 46))
        first = mat[:, 0]
        lead = d[:, 0] | (first == 43) | (first == 45) | (first == 46)
        dot = (mat[:, :-4] == 46).any(axis=1)
        if not (d[:, -1] & d[:, -2] & (eform | nform) & lead & dot).all():
            return None
    return _Fixed(w, mat, starts, lens // w, partial)


def _fixed_offset(fx, k):
    """Byte offset (within the chunk) of field k of a fixed layout."""
    cum = np.cumsum(fx.nf)
    line = int(np.searchsorted(cum, k, side="right"))
    col = k - (int(cum[line]) - int(fx.nf[line]))
    return int(fx.starts[line]) + col * fx.w


def _fixed_values(fx, path, base):
    """float64 values of a fixed layout; raises ResultError naming the byte offset of a bad field."""
    mat, w = fx.mat, fx.w
    n = mat.shape[0]
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    nform = ((mat[:, -4] == 43) | (mat[:, -4] == 45)) & (mat[:, -5] != 69) & (mat[:, -5] != 101)
    strs = np.ascontiguousarray(mat).view("S%d" % w).reshape(-1)
    norm = ~nform
    try:
        out[norm] = strs[norm].astype(np.float64)
    except ValueError:
        for k in np.flatnonzero(norm):
            try:
                float(strs[k])
            except ValueError:
                raise ResultError("%s: byte %d: %r is not a number (expected a field like 0.1234567E-03); the data "
                                  "section is damaged -- rerun the simulation"
                                  % (path, base + _fixed_offset(fx, int(k)), mat[k].tobytes().decode("latin-1")))
        raise
    for k in np.flatnonzero(nform):
        try:
            out[k] = parse_number(mat[k].tobytes())
        except ValueError:
            raise ResultError("%s: byte %d: %r is not a number; the data section is damaged -- rerun the simulation"
                              % (path, base + _fixed_offset(fx, int(k)), mat[k].tobytes().decode("latin-1")))
    return out


def _regex_tokens(buf, path, base, check_text, allow_partial):
    """(values, starts, ends) of the _FLOAT tokens of buf; with check_text, text that is not a number is an error."""
    ms = list(_FLOAT.finditer(buf))
    if check_text:
        pos = 0
        for i, m in enumerate(ms + [None]):
            gap = buf[pos:(m.start() if m is not None else len(buf))]
            if gap.strip():
                if m is None and allow_partial:
                    break
                raise ResultError("%s: byte %d: text that is not a number in the data section: %r; the file is "
                                  "damaged or not an HSPICE ASCII post file (%s)"
                                  % (path, base + pos + (len(gap) - len(gap.lstrip())), gap.strip()[:40].decode("latin-1"),
                                     _POST_FIX))
            if m is not None:
                pos = m.end()
    vals = np.array([parse_number(m.group()) for m in ms], dtype=np.float64)
    st = np.array([m.start() for m in ms], dtype=np.int64)
    en = np.array([m.end() for m in ms], dtype=np.int64)
    return vals, st, en


# ------------------------------------------------------------------------------------- header tokens
# H4: the terminator, possibly cut by a line break (CR/LF between its characters)
_TERMINATOR_CUT = re.compile(rb"\$[\r\n]*&[\r\n]*%[\r\n]*#")
_JOIN = "\x00"                       # marks a join point inside a token (a header holds no NUL: binary check)

# One way of splitting the header into tokens: label 'plain' or 'joined', the tokens, the index of the
# first name (A2) and the tokens merged across a line break [(index, 'inoise(m+ag')].
_Tok = namedtuple("_Tok", "label tokens first_name merged")


def _find_terminator(buf):
    """(start, end, cut) of the first header terminator in buf, or None. cut: a line break inside it (H4)."""
    m = _TERMINATOR_CUT.search(buf)
    if m is None:
        return None
    return m.start(), m.end(), (m.end() - m.start()) != len(TERMINATOR)


_COUNTS = re.compile(r"^\s*(\d{4})(\d{4})(\d{4})(\d{4})(\d{4})(\d{4})")
_COUNTS_OLD = re.compile(r"^\s*(\d{4})(\d{4})(\d{4})(\d{4})(9007|9601)")     # POST_VERSION 9007/9601 header (O8)


def _header_counts(text):
    """C1: the 4-digit fields at the start of the header, as ints, or None: five fields (four counts and the post
    version) when the fifth field is 9007 or 9601 (O8), otherwise six fields (24 digits without separators)."""
    m = _COUNTS_OLD.match(text) or _COUNTS.match(text)
    return tuple(int(g) for g in m.groups()) if m else None


_CARRIER = re.compile(r"carrier_mag:\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


def _carrier_mag(text):
    """O7: the number after `carrier_mag:` in the header (.pn# of .PHASENOISE), or None. Searched in the header with
    its line breaks removed, so a value cut by a fixed-length line break is found too."""
    m = _CARRIER.search(text.replace("\r", "").replace("\n", ""))
    if m is None:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _count_sweeps(counts, tk):
    """C2: the sweep count of the header count fields when independent + probes + sweeps equals the number of
    header names of tokenisation tk (tokens after the last integer token); else None (the counts are ignored)."""
    if counts is None or counts[0] + counts[1] + counts[2] != len(tk.tokens) - tk.first_name:
        return None
    return counts[2]


def _first_name_index(tokens):
    last_int = -1
    for i, t in enumerate(tokens):
        if _INT_TOKEN.match(t):
            last_int = i
    return last_int + 1


def _tokenisations(text):
    """H1-H3: ([_Tok] in trial order, fixed_record, record_length) of the header text before the terminator.

    plain   split on whitespace, line breaks included (R1);
    joined  a line break with a non-blank character on both sides is removed (the two pieces form one
            token), every other line break separates as in plain; except after a piece that is an
            integer token when the next line does not start with a digit (integer codes, then a name).
    Fixed-record header (at least two lines before the last one, all of them of one length after removing
    CR/LF): joined first, then plain; otherwise plain first, then joined. When both give the same tokens
    only one is returned. Cost O(header length)."""
    lines = [ln.replace("\r", "") for ln in text.split("\n")]
    body = lines[:-1]
    fixed = len(body) >= 2 and len(set(len(ln) for ln in body)) == 1 and len(body[0]) > 0
    record = len(body[0]) if fixed else None
    plain_toks = text.split()
    plain = _Tok("plain", plain_toks, _first_name_index(plain_toks), [])
    pieces = [lines[0]]
    for prev, ln in zip(lines, lines[1:]):
        join = bool(prev[-1:].strip() and ln[:1].strip())
        if join and _INT_TOKEN.match(prev.split()[-1]) and not ln[:1].isdigit():
            join = False                     # integer codes then a name ('1' + 'HERTZ'): a name never starts with them
        pieces.append((_JOIN if join else "\n") + ln)
    raw = "".join(pieces).split()
    jtoks = [t.replace(_JOIN, "") for t in raw]
    merged = [(i, t.replace(_JOIN, "+")) for i, t in enumerate(raw) if _JOIN in t]
    joined = _Tok("joined", jtoks, _first_name_index(jtoks), merged)
    if jtoks == plain_toks:
        return [plain], fixed, record
    return ([joined, plain] if fixed else [plain, joined]), fixed, record


# ------------------------------------------------------------------------------------- the reader
_Span = namedtuple("_Span", "v0 v1 b0 b1 complete")     # values [v0, v1), bytes [b0, b1), end value seen


class _Reader(object):
    """One ASCII post file: header tokens, table index, layout, lazy loader."""

    def __init__(self, path):
        self.path = str(path)
        self.warnings = []
        try:
            self.size = os.path.getsize(self.path)
        except OSError as e:
            raise ResultError("%s: cannot open: %s" % (self.path, e))
        if self.size == 0:
            raise ResultError("%s: empty file: no waveform header; the simulation wrote nothing yet -- check the .lis"
                              % self.path)
        self._read_header()
        self._scan()

    # ------------------------------------------------------------------ header
    def _read_header(self):
        parts, total, found = [], 0, None
        with open(self.path, "rb") as f:
            while total < _HEADER_LIMIT:
                d = f.read(1 << 16)
                if not d:
                    break
                if total == 0 and b"\x00" in d[:4096]:
                    raise ResultError("%s: binary file: only ASCII post files are read; %s" % (self.path, _POST_FIX))
                parts.append(d)
                total += len(d)
                joined_tail = b"".join(parts[-2:])
                if TERMINATOR in joined_tail or _TERMINATOR_CUT.search(joined_tail):
                    buf = b"".join(parts)
                    found = _find_terminator(buf)
                    break
        if found is None:
            raise ResultError("%s: no '$&%%#' header terminator in the first %d bytes: not an HSPICE ASCII post file "
                              "(or the header is incomplete); %s" % (self.path, min(total, _HEADER_LIMIT), _POST_FIX))
        start, end, self.terminator_cut = found
        text = buf[:start].decode("latin-1")
        self.data_start = end
        rest = buf[self.data_start:]                         # skip the whitespace after the terminator
        self.data_start += len(rest) - len(rest.lstrip())
        self.header_counts = _header_counts(text)
        self.carrier_mag = _carrier_mag(text)
        toks, self.fixed_record, self.record_length = _tokenisations(text)
        self.tokenisations = toks                            # in trial order (H1-H3 of the module docstring)
        self.use(toks[0])

    def use(self, tk):
        """Make tokenisation tk the current one (tokens, first_name)."""
        self.tok = tk
        self.tokens = tk.tokens
        self.first_name = tk.first_name                      # A2

    # ------------------------------------------------------------------ data access
    def _read(self, b0, b1):
        with open(self.path, "rb") as f:
            f.seek(b0)
            return f.read(max(0, b1 - b0))

    def _chunks(self, b0, b1):
        """(offset, bytes, is_last) chunks of [b0, b1) cut after a newline."""
        with open(self.path, "rb") as f:
            f.seek(b0)
            pos, carry = b0, b""
            while True:
                want = min(_CHUNK, b1 - pos - len(carry))
                d = f.read(want) if want > 0 else b""
                buf = carry + d
                last = (not d) or (pos + len(buf) >= b1)
                if not last:
                    cut = buf.rfind(b"\n") + 1
                    if cut == 0:
                        carry = buf
                        continue
                    chunk, carry = buf[:cut], buf[cut:]
                else:
                    chunk, carry = buf, b""
                yield pos, chunk, last
                pos += len(chunk)
                if last:
                    return

    def _scan(self):
        """R4: find every value > 1e29 (table end) without converting the other numbers."""
        ends = []                                            # (value index, byte start, byte end)
        nval = 0
        self.fixed_chunks = 0
        self.regex_chunks = 0
        self.partial_tail = False
        for off, chunk, last in self._chunks(self.data_start, self.size):
            fx = _fixed_layout(chunk, allow_partial=last)
            if fx is not None:
                self.fixed_chunks += 1
                mat, w = fx.mat, fx.w
                n = mat.shape[0]
                if n:
                    e2 = (mat[:, -2].astype(np.int64) - 48) * 10 + (mat[:, -1].astype(np.int64) - 48)
                    eform = (mat[:, -4] == 69) | (mat[:, -4] == 101)
                    e3 = (mat[:, -3].astype(np.int64) - 48) * 100 + e2
                    exp = np.where(eform, np.where(mat[:, -3] == 45, -e2, e2), np.where(mat[:, -4] == 45, -e3, e3))
                    for k in np.flatnonzero(exp >= 29 - w):
                        try:
                            v = parse_number(mat[k].tobytes())
                        except ValueError:
                            continue                         # reported when the table is loaded
                        if v > _END_MIN:
                            b = off + _fixed_offset(fx, int(k))
                            ends.append((nval + int(k), b, b + w))
                self.partial_tail = self.partial_tail or fx.partial
            else:
                self.regex_chunks += 1
                vals, st, en = _regex_tokens(chunk, self.path, off, check_text=False, allow_partial=last)
                n = vals.size
                for k in np.flatnonzero(vals > _END_MIN):
                    ends.append((nval + int(k), off + int(st[k]), off + int(en[k])))
            nval += n
        self.nvalues = nval
        spans, v0, b0 = [], 0, self.data_start
        for v, bs, be in ends:
            spans.append(_Span(v0, v, b0, bs, True))
            v0, b0 = v + 1, be
        if v0 < nval:
            spans.append(_Span(v0, nval, b0, self.size, False))
        self.spans = spans

    def values(self, b0, b1, expect, allow_partial=False):
        """float64 values of the bytes [b0, b1), `expect` of them (counted by the scan at open).

        Converted chunk by chunk into one preallocated array, so the peak memory is that array plus
        one chunk (about 0.6x the text size for 13-character fields).
        """
        out = np.empty(expect, dtype=np.float64)
        got = 0
        for off, chunk, last in self._chunks(b0, b1):
            fx = _fixed_layout(chunk, allow_partial=allow_partial and last)
            if fx is not None:
                v = _fixed_values(fx, self.path, off)
            else:
                v = _regex_tokens(chunk, self.path, off, check_text=True, allow_partial=allow_partial and last)[0]
            if got + v.size > expect:
                raise ResultError("%s: bytes %d-%d hold more numbers than counted when the file was opened (%d); "
                                  "the file changed while it was read -- reopen it" % (self.path, b0, b1, expect))
            out[got:got + v.size] = v
            got += v.size
        if got != expect:
            raise ResultError("%s: bytes %d-%d hold %d numbers, %d counted when the file was opened; the file "
                              "changed while it was read -- reopen it" % (self.path, b0, b1, got, expect))
        return out

    def head(self, span, n):
        """The first n values of a table (fewer if the table is shorter)."""
        n = min(n, span.v1 - span.v0)
        if n <= 0:
            return np.zeros(0)
        b1 = span.b1
        guess = span.b0 + n * 16 + 256                      # about n numbers of 13-15 characters
        while True:
            end = min(b1, guess)
            buf = self._read(span.b0, end)
            if end < b1:
                cut = buf.rfind(b"\n") + 1
                buf = buf[:cut] if cut else b""
            fx = _fixed_layout(buf, allow_partial=True)
            if fx is not None:
                v = _fixed_values(fx, self.path, span.b0)
            else:
                v = _regex_tokens(buf, self.path, span.b0, check_text=True, allow_partial=True)[0]
            if v.size >= n or end >= b1:
                return v[:n]
            guess = span.b0 + 2 * (guess - span.b0)


# ------------------------------------------------------------------------------------- layout choice
_Layout = namedtuple("_Layout", "xpos n_sweep names widths ncols flat n_inner relaxed width_rule name_widths "
                                 "count_widths width_note", defaults=("names", None, None, ""))


def _monotonic(x, strict, increasing_only):
    if x.size < 2:
        return True
    d = np.diff(x)
    if not np.all(np.isfinite(x)):
        return False
    if strict:
        return bool(np.all(d > 0) or (not increasing_only and np.all(d < 0)))
    if np.all(d == 0):
        return False
    return bool(np.all(d >= 0) or (not increasing_only and np.all(d <= 0)))


def _harmonic_list_ok(xs):
    """Relaxed x check of HB/envelope spectra: frequencies >= 0 and finite, and in every table either
    non-decreasing or (with several tables) the same list in every table."""
    xs = [x for x in xs if x.size]
    if not xs or not all(np.all(np.isfinite(x)) and np.all(x >= 0) for x in xs):
        return False
    if all(x.size < 2 or np.all(np.diff(x) >= 0) for x in xs):
        return not all(x.size >= 2 and np.all(np.diff(x) == 0) for x in xs)
    if len(xs) < 2:
        return False
    n = min(x.size for x in xs)
    return n >= 2 and all(np.array_equal(x[:n], xs[0][:n]) for x in xs[1:]) and len(set(xs[0][:n].tolist())) > 1


def _count_widths(rd, xpos, s, names):
    """C4: column widths from the header count fields, or None when they do not apply. Applies only to the
    candidate the counts describe (x = the first name, sweep count = third field) when the fields sum to the number
    of header names: the first field counts x and the plain node voltages/currents (complex in a frequency-domain
    file), the second the typed and scalar outputs (one real column each), in this order."""
    c = getattr(rd, "header_counts", None)
    if c is None or xpos != rd.first_name or s != c[2] or _count_sweeps(c, rd.tok) is None:
        return None
    if c[0] < 1 or len(names) != c[0] - 1 + c[1]:
        return None
    w = [2] * (c[0] - 1) + [1] * c[1]
    # harmonic-index / tone-frequency columns stay one real column: the .hb0 counts them in field 1 (O7)
    return [1 if _INDEX_COLUMN.match(canonical_name(n)) else k for n, k in zip(names, w)]


def _fits(rd, heads, xpos, s, kind):
    """Accept or reject one candidate -> (_Layout or None, reason). Column widths of a frequency-domain file: the
    name rule (_ac_width) first; the header count fields (C4) only when the name rule does not fit."""
    toks = rd.tokens
    L = len(toks)
    kw = [k for k in range(xpos + 1, L) if toks[k].lower() == "sweep"]
    if kw and s != L - kw[-1] - 1:
        return None, "the header keyword 'sweep' is followed by %d name(s)" % (L - kw[-1] - 1)
    names = toks[xpos + 1:L - s]
    if s and names and names[-1].lower() == "sweep":
        names = names[:-1]                                 # `... sweep env_time` (.ev# header, RF guide p.274)
    if not names:
        return None, "no signal names"
    xname = toks[xpos].lower()
    freq = kind in _FREQ_KINDS or xname == "hertz"
    widths = [_ac_width(n) if freq else 1 for n in names]
    cw = _count_widths(rd, xpos, s, names) if freq else None
    lay, why = _fits_widths(rd, heads, xpos, s, kind, names, widths)
    if cw is None or cw == widths:
        return (lay._replace(name_widths=widths, count_widths=cw) if lay is not None else None), why
    kinds = lambda ws: ["complex" if w == 2 else "real" for w in ws]
    diff = ", ".join("%s (names: %s, counts: %s)" % (n, a, b) for n, a, b in zip(names, kinds(widths), kinds(cw))
                     if a != b)
    fields = " ".join("%04d" % v for v in rd.header_counts)
    if lay is not None:
        lay_c, _ = _fits_widths(rd, heads, xpos, s, kind, names, cw)
        note = ("the name rule and the header count fields (%s) both give a layout that fits and they disagree for "
                "%s; the name rule is used" % (fields, diff)) if lay_c is not None else ""
        return lay._replace(name_widths=widths, count_widths=cw, width_note=note), why
    lay_c, why_c = _fits_widths(rd, heads, xpos, s, kind, names, cw)
    if lay_c is None:
        return None, "%s; with the column widths of the header count fields: %s" % (why, why_c)
    note = ("column widths from the header count fields %s (C4: the first field counts x and the complex plain "
            "signals, the second the real typed/scalar outputs) because the name rule does not fit (%s); they differ "
            "from the name rule for %s" % (fields, why, diff))
    return lay_c._replace(width_rule="counts", name_widths=widths, count_widths=cw, width_note=note), ""


def _fits_widths(rd, heads, xpos, s, kind, names, widths):
    """One candidate with given column widths -> (_Layout or None, reason)."""
    toks = rd.tokens
    xname = toks[xpos].lower()
    ncols = 1 + sum(widths)
    strict = xname in ("time", "hertz")
    inc_only = xname == "time"
    complete = [sp for sp in rd.spans if sp.complete]
    for j, sp in enumerate(rd.spans):
        size = sp.v1 - sp.v0
        if sp.complete and (size - s <= 0 or (size - s) % ncols):
            return None, "table %d has %d values: %d sweep value(s) + rows of %d columns do not fit" % (
                j, size, s, ncols)
    xs = []
    for j, sp in enumerate(rd.spans):
        h = heads[j]
        rows = max(0, (h.size - s) // ncols)
        xs.append(h[s:s + rows * ncols:ncols])
    bad = [j for j, x in enumerate(xs) if not _monotonic(x, strict, inc_only)]
    if not bad:
        return _Layout(xpos, s, names, widths, ncols, False, 0, False), ""
    if kind in _RELAXED_X and _harmonic_list_ok(xs):
        return _Layout(xpos, s, names, widths, ncols, False, 0, True), ""
    if s == 0 and len(complete) == 1 and len(rd.spans) == 1 and not strict:
        lay = _flat(rd, heads[0], names, widths, ncols, xpos)
        if lay is not None:
            return lay, ""
    return None, "%s is not monotonic in table %d" % (toks[xpos], bad[0])


def _flat(rd, h, names, widths, ncols, xpos):
    """A7: one table holding a nested DC sweep: equal monotonic segments of the inner sweep."""
    rows = h.size // ncols
    x = h[:rows * ncols:ncols]
    if x.size < 3:
        return None
    d = np.diff(x)
    sgn = np.sign(d[0])
    if sgn == 0:
        return None
    br = np.flatnonzero(np.sign(d) != sgn)
    if br.size == 0:
        return None
    n_inner = int(br[0]) + 1
    size = rd.spans[0].v1 - rd.spans[0].v0
    if n_inner < 2 or size % (n_inner * ncols) or size // (n_inner * ncols) < 2:
        return None
    seg = x[:n_inner]
    if x.size >= 2 * n_inner and not np.array_equal(x[n_inner:2 * n_inner], seg):
        return None
    return _Layout(xpos, 0, names, widths, ncols, True, n_inner, False)


def _x_strict(rd, heads, lay):
    """B2 ranking: is x strictly monotonic (increasing or decreasing) in every table (first values)?"""
    if lay.flat or lay.relaxed:
        return False
    for j in range(len(rd.spans)):
        h = heads[j]
        rows = max(0, (h.size - lay.n_sweep) // lay.ncols)
        x = h[lay.n_sweep:lay.n_sweep + rows * lay.ncols:lay.ncols]
        if x.size >= 2:
            d = np.diff(x)
            if not (np.all(d > 0) or np.all(d < 0)):
                return False
    return True


def _choose(rd, heads, kind, xname, n_sweep):
    """Layout choice B1-B3 over the header tokenisations H1-H3 (see the module docstring); leaves the chosen
    tokenisation current in rd (rd.use) and its warnings in rd.warnings."""
    tried = []
    all_s = list(range(0, _MAX_SWEEP + 1))
    if n_sweep is None:
        hint_s = all_s
    elif isinstance(n_sweep, (int, np.integer)):
        hint_s = [int(n_sweep)]
    else:
        hint_s = [int(s) for s in n_sweep]
    default_x = _DEFAULT_X.get(kind)
    fixed_x = (xname.lower() if xname else default_x) if default_x is not None else None
    exact = bool(xname) and n_sweep is not None and len(hint_s) == 1
    tks = rd.tokenisations
    two = len(tks) > 1

    def candidates(tk, pick, sweeps):
        toks = tk.tokens
        L = len(toks)
        acc = []
        for i in range(tk.first_name, L):
            if not pick(i):
                continue
            for s in sweeps:
                if i + 1 >= L - s:
                    continue
                lay, why = _fits(rd, heads, i, s, kind)
                tried.append("%s%s with %d sweep value(s): %s" % ("[%s] " % tk.label if two else "", toks[i], s,
                                                                  "fits" if lay else why))
                if lay is not None:
                    acc.append(lay)
        return acc

    def describe(lay):
        return "%s with %d sweep value(s)" % (rd.tokens[lay.xpos], lay.n_sweep)

    def several(tk):
        rd.use(tks[0])
        return ResultError(_report(rd, heads, "several layouts fit", tried))

    counts = getattr(rd, "header_counts", None)

    def by_counts(tk, acc):
        """C3: among several fitting layouts, the one whose sweep count is the header's third count field
        (independent + probes + sweeps = number of names) -> (layout, alternatives) or None."""
        cs = _count_sweeps(counts, tk)
        if cs is None:
            return None
        pref = [lay for lay in acc if lay.n_sweep == cs]
        if len(pref) > 1:
            pref = [lay for lay in pref if lay.xpos == tk.first_name]
        if len(pref) != 1:
            return None
        return pref[0], ["%s (the header count fields give %d sweep value(s))" % (describe(lay), cs)
                         for lay in acc if lay is not pref[0]]

    def stage1(tk):
        """B1/B2 on one tokenisation -> (layout or None, warnings, inferred, alternatives)."""
        rd.use(tk)
        toks, first = tk.tokens, tk.first_name
        warns = []
        if first >= len(toks):
            return None, warns, False, []
        if fixed_x is not None and toks[first].lower() != fixed_x:
            # a kind with a fixed independent variable whose first name differs: today's hint behaviour
            warns.append("the first name in the header is %r, not the expected independent variable %r"
                         % (toks[first], fixed_x))
            acc = candidates(tk, lambda i: toks[i].lower() == fixed_x, hint_s)
            if len(acc) > 1:
                bc = by_counts(tk, acc)
                if bc is None:
                    raise several(tk)
                return bc[0], warns, True, bc[1]
            return (acc[0] if acc else None), warns, not exact, []
        acc = candidates(tk, lambda i: i == first, hint_s)
        if len(acc) <= 1:
            return (acc[0] if acc else None), warns, not exact, []
        bc = by_counts(tk, acc)
        if bc is not None:
            return bc[0], warns, True, bc[1]
        strict = [lay for lay in acc if _x_strict(rd, heads, lay)]
        tied = strict if strict else acc
        if len(tied) == 1:
            pick = tied[0]
        else:
            zero = [lay for lay in tied if lay.n_sweep == 0]
            if len(rd.spans) == 1 and len(zero) == 1:
                pick = zero[0]
            else:
                raise several(tk)
        alts = ["%s (%s)" % (describe(lay), "x not strictly monotonic" if (strict and lay not in strict) else
                             "0 sweep values preferred for a file of one table") for lay in acc if lay is not pick]
        return pick, warns, True, alts

    def done(lay, warns, inferred, alts):
        rd.warnings.extend(warns)
        toks = rd.tokens
        cs = _count_sweeps(counts, rd.tok)
        if n_sweep is not None and len(hint_s) == 1 and cs is not None and cs != hint_s[0]:
            rd.warnings.append("the deck gives %d sweep value(s) per table, the header count fields of the file %d "
                               "(fields %s); the deck's number is used" % (hint_s[0], cs, " ".join(
                                   "%04d" % c for c in counts)))
        if inferred:
            rd.warnings.append("layout inferred: independent variable %r, %d sweep value(s) per table%s%s"
                               % (toks[lay.xpos], lay.n_sweep, ", one flat table split in segments" if lay.flat else "",
                                  ("; other layouts that fit: " + "; ".join(alts)) if alts else ""))
        if lay.width_note:
            rd.warnings.append(lay.width_note)
        if lay.relaxed:
            rd.warnings.append("%s is not increasing in every table (harmonic / mixing-product order of a %s "
                               "spectrum); accepted because it is non-decreasing or the same list in every sweep "
                               "member" % (toks[lay.xpos], kind))
        return lay

    # stage 1: the first name token (or the fixed name) on every tokenisation, in trial order (H3)
    first_warns = None
    for k, tk in enumerate(tks):
        lay, warns, inferred, alts = stage1(tk)
        if first_warns is None:
            first_warns = warns
        if lay is None:
            continue
        if k > 0:
            warns = warns + [_fallback_warning(tk, tks[0])]
        return done(lay, warns, inferred, alts)
    # stage 2 (B3): today's inference over every token, on the first tokenisation only
    tk = tks[0]
    rd.use(tk)
    rd.warnings.extend(first_warns or [])
    if tk.first_name < len(tk.tokens):
        expect = fixed_x if (fixed_x is not None and tk.tokens[tk.first_name].lower() != fixed_x) else \
            "first name %r" % tk.tokens[tk.first_name]
        rd.warnings.append("the expected layout (%s, %s sweep value(s)) does not fit; inferring"
                           % (expect, "/".join(str(s) for s in hint_s)))
    if fixed_x is None and not xname and hint_s != all_s:
        acc = candidates(tk, lambda i: True, hint_s)
        if len(acc) == 1:
            return done(acc[0], [], True, [])
        bc = by_counts(tk, acc) if len(acc) > 1 else None
        if bc is not None:
            return done(bc[0], [], True, bc[1])
    acc = candidates(tk, lambda i: True, all_s)
    if len(acc) == 1:
        return done(acc[0], [], True, [])
    bc = by_counts(tk, acc) if len(acc) > 1 else None
    if bc is not None:
        return done(bc[0], [], True, bc[1])
    raise ResultError(_report(rd, heads, "no layout fits" if not acc else "several layouts fit", tried))


def _fallback_warning(used, first):
    """H3: the tokenisation used is not the first one tried; name the tokens concerned."""
    if used.label == "joined":
        return ("header names joined across line breaks (the names as split at the line breaks do not fit the "
                "data): %s" % " ".join(t for i, t in used.merged if i >= used.first_name)
                if any(i >= used.first_name for i, _ in used.merged) else
                "header tokens joined across line breaks: %s" % " ".join(t for _, t in used.merged[:12]))
    return ("header tokens split at the line breaks of this fixed-length header (joining them does not fit the "
            "data): %s read as separate tokens" % " ".join(t.replace("+", " | ") for _, t in first.merged[:12]))


def _report(rd, heads, what, tried):
    """Like gmid_char._table_report: what the file holds and what was tried."""
    sizes = [sp.v1 - sp.v0 for sp in rd.spans]
    uniq = OrderedDict()
    for s in sizes:
        uniq[s] = uniq.get(s, 0) + 1
    lines = ["%s: %s for the waveform data." % (rd.path, what),
             "  header tokens after the last integer token: %s" % " ".join(rd.tokens[rd.first_name:][:60]),
             "  %d table(s)%s; sizes (values: count): %s" % (
                 len(sizes), " (last one incomplete)" if rd.spans and not rd.spans[-1].complete else "",
                 ", ".join("%d: %d" % kv for kv in list(uniq.items())[:12]))]
    for tk in getattr(rd, "tokenisations", [])[1:]:
        lines.append("  the same with the header %s at its line breaks: %s" % (
            "names joined" if tk.label == "joined" else "split", " ".join(tk.tokens[tk.first_name:][:60])))
    if heads and heads[0].size:
        lines.append("  first values of table 0: %s" % " ".join("%.7g" % v for v in heads[0][:12]))
    tried = list(OrderedDict.fromkeys(tried))
    lines.append("  tried: " + ("; ".join(tried[:24]) if tried else "nothing (no name after the integer tokens)"))
    lines.append("  check: the deck's .dc/.ac/.tran line (sweep variable, SWEEP/DATA clauses) and %s" % _POST_FIX)
    return "\n".join(lines)


# ------------------------------------------------------------------------------------- public API
def is_post_file(path):
    """Cheap sniff: text file with the '$&%#' terminator (also cut by a line break, H4) within the first 8 MB."""
    try:
        with open(str(path), "rb") as f:
            first = f.read(1 << 16)
            if not first or b"\x00" in first[:4096]:
                return False
            if _find_terminator(first) is not None:
                return True
            buf, read = first[-16:], len(first)
            while read < (8 << 20):
                d = f.read(1 << 20)
                if not d:
                    return False
                if _find_terminator(buf + d) is not None:
                    return True
                buf, read = d[-16:], read + len(d)
    except (IOError, OSError):
        return False
    return False


def open_post(path, kind=None, xname=None, n_sweep=None):
    """Open an ASCII post file -> [PostTable] (one table; data loaded on first access).

    kind     analysis kind ('tran', 'dc', 'ac', ...); default from the suffix (kind_from_suffix)
    xname    expected independent-variable name (e.g. the deck's sweep variable 'vgs'); default 'time'
             for tran and 'hertz' for ac. Only kinds with a fixed name (time, hertz) search for it; for
             the others the first name token is the x column whatever its name (B1). Given together
             with a single n_sweep, the layout counts as known (no "layout inferred" warning)
    n_sweep  leading sweep values per table: an int, a sequence of allowed ints, or None (0 .. 3 tried)
    Raises ResultError when the file is not an ASCII post file or no single layout fits.
    """
    path = str(path)
    if kind is None:
        ext = os.path.splitext(path)[1]
        kind = kind_from_suffix(ext) if ext else "post"
    rd = _Reader(path)
    if not rd.spans:
        rd.warnings.append("no data after the header: the simulation has not written any point yet")
        toks = rd.tokens[rd.first_name:]
        xn = toks[0] if toks else (xname or "x")
        names = toks[1:] if toks else []
        return [_make_table(rd, kind, _Layout(rd.first_name, 0, names, [1] * len(names), 1 + len(names), False, 0, False),
                            xn, heads=[])]
    heads = []
    for j, sp in enumerate(rd.spans):
        heads.append(rd.head(sp, _HEAD_VALUES_FIRST if j < 2 else _HEAD_VALUES))
    lay = _choose(rd, heads, kind, xname, n_sweep)
    return [_make_table(rd, kind, lay, rd.tokens[lay.xpos], heads)]


def _make_table(rd, kind, lay, xname, heads):
    toks = rd.tokens
    stored, seen = [], {}
    warnings = list(rd.warnings)
    for n in lay.names:
        key = canonical_name(n)
        if key in seen or key == canonical_name(xname):
            seen[key] = seen.get(key, 1) + 1
            new = "%s#%d" % (n, seen[key])
            warnings.append("name %r occurs more than once; stored as %r" % (n, new))
            stored.append(new)
        else:
            seen[key] = 1
            stored.append(n)
    sweep_names = toks[len(toks) - lay.n_sweep:] if lay.n_sweep else []
    units = OrderedDict((s, unit_of(n, kind)) for s, n in zip(stored, lay.names))
    aliases = {}
    for s in stored:
        for a in lookup_aliases(s):
            aliases.setdefault(a, s)
    # N5: a plain request (nfmin, k_stability_factor) finds the one stored form of its base when that form is typed
    by_base = OrderedDict()
    freq = kind in _FREQ_KINDS or canonical_name(xname) == "hertz"
    for s in stored:
        ln = parse_name(s)
        if ln is None:
            continue
        by_base.setdefault(ln.base, []).append(ln)
        if freq and ln.cls == "unknown":
            warnings.append("signal %r: type word %r after the parenthesis is not a known type (db, mag/m, p/pd/ph..., "
                            "pr, r, i); read as one real column of unknown meaning" % (s, ln.word))
    for base, lns in by_base.items():
        if len(lns) == 1 and lns[0].word is not None:
            for key in (base, lns[0].written):
                aliases.setdefault(key, lns[0].stored)
    layout = []
    col = 1
    for s, wdt in zip(stored, lay.widths):
        layout.append((s, col, wdt == 2))
        col += wdt
    spans = rd.spans
    if spans and not spans[-1].complete:
        warnings.append("the last table has no end marker (simulation still running or aborted): only its "
                        "complete rows are shown")
    blocks, sweep_values, member_spans = [], [], []
    loader = _Loader(rd, lay, layout, warnings)
    if lay.flat:
        size = spans[0].v1 - spans[0].v0
        nseg = size // (lay.n_inner * lay.ncols)
        warnings.append("one table holds %d segments of %d points: the outer sweep values are not in the file "
                        "(segment numbers are shown)" % (nseg, lay.n_inner))
        for k in range(nseg):
            blocks.append(_bind(loader.load_flat, k))
            sweep_values.append(float(k))
        sweep_name = "segment"
    else:
        for j, sp in enumerate(spans):
            if not sp.complete and (sp.v1 - sp.v0) - lay.n_sweep < lay.ncols:
                warnings.append("the incomplete last table holds no complete row and is left out")
                continue
            blocks.append(_bind(loader.load, j))
            member_spans.append(j)
            if lay.n_sweep:
                h = heads[j] if j < len(heads) else np.zeros(0)
                vals = [float(h[i]) if i < h.size else float("nan") for i in range(lay.n_sweep)]
                sweep_values.append(vals[0] if lay.n_sweep == 1 else tuple(vals))
        sweep_name = ",".join(sweep_names) if lay.n_sweep else None
        if not lay.n_sweep:
            if len(blocks) > 1:
                sweep_name = "table"
                sweep_values = [float(i) for i in range(len(blocks))]
                warnings.append("%d tables without sweep values in the file: numbered 0 .. %d" % (len(blocks), len(blocks) - 1))
    info = {
        "path": rd.path, "format": "ascii", "kind": kind, "n_sweep": lay.n_sweep, "ncols": lay.ncols,
        "complex": [s for s, _, c in layout if c], "fixed_chunks": rd.fixed_chunks, "regex_chunks": rd.regex_chunks,
        "n_tables": len(spans), "flat": lay.flat,
        "tokenisation": rd.tok.label, "header_fixed_record": rd.fixed_record,
        "header_record_length": rd.record_length, "terminator_cut": rd.terminator_cut,
        "joined_names": [t for i, t in rd.tok.merged if i >= rd.first_name],
        "header_counts": _counts_info(rd),
        "carrier_mag": getattr(rd, "carrier_mag", None),
        "width_rule": lay.width_rule,
        "widths": OrderedDict((st, (w, nw, cw)) for st, w, nw, cw in zip(
            stored, lay.widths, lay.name_widths or lay.widths, lay.count_widths or [None] * len(stored))),
        "index_values": _index_values(lay, layout, heads, member_spans, freq),
        "index_max": _index_values(lay, layout, heads, member_spans, freq, spans),
    }
    tab = PostTable(kind, xname, unit_of(xname), stored, units, sweep_name, sweep_values, blocks,
                    aliases=aliases, warnings=warnings, info=info)
    loader.table = tab
    return tab


def _index_values(lay, layout, heads, member_spans, freq, spans=None):
    """For the harmonic-index / tone-frequency columns n<k> f<k> of a frequency-domain table (f0 of an .HBOSC /
    .SNOSC file: the oscillation frequency, O7, O8): {stored name: [one value per sweep member, None where the values
    read at open do not reach it]}. Without `spans` the value of the first row (info['index_values']); with `spans`
    the largest value of the column (info['index_max'], the highest harmonic index for n<k>), known only when the
    values read at open hold the whole member. Taken from the table heads already read at open: no extra file
    access, O(values read at open)."""
    out = OrderedDict()
    if not freq or lay.flat:
        return out
    for name, c0, cplx in layout:
        if cplx or not is_index_column(name):
            continue
        vals = []
        for j in member_spans:
            h = heads[j] if j < len(heads) else np.zeros(0)
            k = lay.n_sweep + c0
            if spans is None:
                vals.append(float(h[k]) if lay.n_sweep + lay.ncols <= h.size else None)
                continue
            sp = spans[j]
            col = h[k::lay.ncols][:max(0, (h.size - lay.n_sweep) // lay.ncols)]
            col = col[np.isfinite(col)]
            whole = sp.complete and h.size == sp.v1 - sp.v0
            vals.append(float(col.max()) if whole and col.size else None)
        out[name] = vals
    return out


def _counts_info(rd):
    """info['header_counts'] (C1-C2): None without the count fields, else the fields (five or six, the post version
    last) and whether they fit the names."""
    c = getattr(rd, "header_counts", None)
    if c is None:
        return None
    return {"independent": c[0], "probes": c[1], "sweeps": c[2], "post_version": c[-1], "fields": list(c),
            "names": len(rd.tokens) - rd.first_name, "matches_names": _count_sweeps(c, rd.tok) is not None}


def _bind(fn, k):
    return lambda: fn(k)


class _Loader(object):
    """Converts one table on first access (called through ResultTable's lazy blocks)."""

    def __init__(self, rd, lay, layout, warnings):
        self.rd, self.lay, self.layout = rd, lay, layout
        self.table = None
        self._flat_vals = None

    def _warn(self, msg):
        if self.table is not None and msg not in self.table.warnings:
            self.table.warnings.append(msg)

    def _split(self, vals, label, complete):
        lay = self.lay
        body = vals[lay.n_sweep:] if lay.n_sweep else vals
        nrows = body.size // lay.ncols
        rem = body.size - nrows * lay.ncols
        if rem:
            if complete:
                raise ResultError("%s: %s has %d values after its %d sweep value(s), not a whole number of rows of "
                                  "%d columns; the file is damaged -- rerun the simulation"
                                  % (self.rd.path, label, body.size, lay.n_sweep, lay.ncols))
            self._warn("%s is incomplete: %d complete rows read, %d trailing values dropped" % (label, nrows, rem))
        m = body[:nrows * lay.ncols].reshape(nrows, lay.ncols)
        x = np.ascontiguousarray(m[:, 0])
        cols = OrderedDict()
        for name, c0, cplx in self.layout:
            if cplx:
                y = np.empty(nrows, dtype=np.complex128)
                y.real = m[:, c0]
                y.imag = m[:, c0 + 1]
            else:
                y = np.ascontiguousarray(m[:, c0])
            cols[name] = y
        return x, cols

    def load(self, j):
        sp = self.rd.spans[j]
        vals = self.rd.values(sp.b0, sp.b1, expect=sp.v1 - sp.v0, allow_partial=not sp.complete)
        return self._split(vals, "table %d" % j, sp.complete)

    def load_flat(self, k):
        if self._flat_vals is None:
            sp = self.rd.spans[0]
            self._flat_vals = self.rd.values(sp.b0, sp.b1, expect=sp.v1 - sp.v0)
        n = self.lay.n_inner * self.lay.ncols
        return self._split(self._flat_vals[k * n:(k + 1) * n], "segment %d" % k, True)
