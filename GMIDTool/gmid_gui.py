#!/usr/bin/env python3
"""
gmid_gui.py -- interactive gm/Id explorer for LUTs made by gmid_char.py.
Needs numpy, matplotlib and tkinter; lookup and sizing come from gmid_plot.py.

  python3 gmid_gui.py                         # loads every .npz in ./luts
  python3 gmid_gui.py luts/nch_TT_27C.npz     # or give LUT files / folders

Sliders or text boxes set L, gm/Id, ID and the operating VDS. Six plots follow live:
  ro, A0 vs VDS                at the chosen (L, gm/Id, ID), VGS re-solved per point
  fT and FOM = fT*gm/Id vs VGS at the chosen (L, VDS); neither depends on W or ID
  Cgg vs VGS                   at the chosen (L, VDS) for the sized W
  input noise vs frequency     at the operating point
  (the noise plots need noise data in the LUT: gmid_char.py [noise])

Text boxes take SPICE-style engineering notation (case-insensitive):
  f p n u m k meg g t      e.g.  20u  20uA  1.5m  440mV  100nm  0.1u
  M means milli, as in SPICE; use meg for 1e6. Trailing units (A, V, m, ...) are ignored.
  L: a bare number is in um (0.1 = 100 nm); with a prefix it is in meters (100n).
All voltages are magnitudes (VSG/VSD for PMOS).
"""
import math
import re
import sys
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.ticker import EngFormatter, LogFormatter

from gmid_plot import load_lut, lookup, size_device, _curve, _eng, ID_FLOOR_REL

ID_RANGE = (1e-9, 10e-3)          # ID slider span (A); the text box accepts any value
DEFAULTS = {"gmid": 12.0, "id": 10e-6}
COLORS = {"ro": "#1f77b4", "a0": "#d95319", "ft": "#2ca02c", "cgg": "#7e57c2",
          "nz": "#c2185b", "fom": "#00838f"}


# ============================================================ engineering notation
_PREFIX = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
           "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9, "t": 1e12}
_ENG = re.compile(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)\s*(meg|[fpnuµμmkgt])?\s*([a-zΩω/]*)",
                  re.IGNORECASE)


def parse_eng(text):
    """'20u' -> (2e-05, True), '0.44V' -> (0.44, False). SPICE-style prefixes, any case.
    The flag says whether a prefix was given. Raises ValueError."""
    m = _ENG.fullmatch(text.strip())
    if not m:
        raise ValueError(f"cannot read '{text.strip()}'")
    num, pre, _unit = m.groups()
    v = float(num) * (_PREFIX[pre.lower()] if pre else 1.0)
    if not math.isfinite(v):
        raise ValueError(f"cannot read '{text.strip()}'")
    return v, pre is not None


def parse_value(text):
    return parse_eng(text)[0]


def parse_length_um(text):
    """L in um: '0.1' -> 0.1 (bare = um), '100n' / '100nm' / '0.1u' -> 0.1 (prefix = meters)."""
    v, prefixed = parse_eng(text)
    return v * 1e6 if prefixed or v < 1e-3 else v      # 1e-7 is clearly meters too


def fmt_length(um):
    return _eng(um * 1e-6) + "m"


# ============================================================ LUT helpers
def prepare(lut):
    """Precompute ratios so lookup() reads them directly instead of dividing on every call."""
    pairs = [("GM", "ID"), ("GDS", "ID"), ("GM", "GDS"), ("CGG", "ID"), ("GM", "CGG"),
             ("CGS", "ID"), ("CGD", "ID")]
    with np.errstate(divide="ignore", invalid="ignore"):
        for a, b in pairs:
            if a in lut and b in lut:
                lut[f"{a}_{b}"] = lut[a] / lut[b]
        lut["ID_W"] = lut["ID"] / lut["W"]
        if "SID" in lut:                              # noise per ampere, at each frequency
            lut["SID_ID"] = lut["SID"] / lut["ID"][..., None]
    return lut


def gmid_span(lut):
    """Rough (min, max) gm/Id the LUT can reach, for the slider range."""
    vds = lut["VDS"]
    vmid = vds[len(vds) // 2]
    vals = []
    for L in lut["L"]:
        g, i = _curve(lut, "GM_ID", L, vmid), _curve(lut, "ID", L, vmid)
        ok = np.isfinite(g) & np.isfinite(i)
        if ok.any():
            ok &= i > ID_FLOOR_REL * np.max(i[ok])
            vals.append(g[ok])
    v = np.concatenate(vals) if vals else np.array([])
    if v.size < 2:
        return 2.0, 30.0
    return max(1.0, math.floor(v.min())), max(math.ceil(v.max()), math.floor(v.min()) + 2)


def find_luts(args):
    here = Path(__file__).resolve().parent
    targets = [Path(a) for a in args] or [Path.cwd() / "luts", here / "luts"]
    out = {}
    for t in targets:
        files = sorted(t.glob("*.npz")) if t.is_dir() else [t] if t.suffix == ".npz" and t.exists() else []
        for f in files:
            out.setdefault(f.resolve(), None)
    return list(out)


def _auto_layout(fig, on):
    """Turn constrained layout on/off (matplotlib >= 3.6 API, with a fallback for older)."""
    if hasattr(fig, "set_layout_engine"):
        fig.set_layout_engine("constrained" if on else "none")
    else:
        fig.set_constrained_layout(on)


class EngLogFormatter(LogFormatter):
    """Log-axis tick labels in engineering notation (10 kΩ, 1 GHz) with matplotlib's
    usual choice of which ticks get a label."""

    def __init__(self, unit, **kw):
        super().__init__(**kw)
        self._fmt = EngFormatter(unit=unit)

    def _num_to_string(self, x, vmin, vmax):
        return self._fmt(x)


# ============================================================ slider + text box
class Param:
    """A slider and a text box bound to one value. Log sliders work in log10 space."""

    def __init__(self, parent, label, fmt, parse, on_change, on_error,
                 log=False, clamp=True, quant=None, hint=""):
        self.fmt, self.parse = fmt, parse
        self.on_change, self.on_error = on_change, on_error
        self.log, self.clamp = log, clamp
        self.quant = quant or (lambda v: v)
        self.snap = None                  # optional: value -> nearest allowed value
        self.lo, self.hi, self.value = 0.0, 1.0, 0.0
        self._busy = False

        box = ttk.Frame(parent)
        box.pack(fill="x", pady=(10, 0))
        head = ttk.Frame(box)
        head.pack(fill="x")
        self.label = ttk.Label(head, text=label, style="Head.TLabel")
        self.label.pack(side="left")
        self.entry = tk.Entry(head, width=12, justify="right", relief="solid", bd=1,
                              highlightthickness=0)
        self.entry.pack(side="right")
        self._bg = self.entry.cget("background")
        self.scale = ttk.Scale(box, orient="horizontal", command=self._slid)
        self.scale.pack(fill="x", pady=(3, 0))
        rng = ttk.Frame(box)
        rng.pack(fill="x")
        self.rlo = ttk.Label(rng, style="Hint.TLabel")
        self.rlo.pack(side="left")
        self.rhi = ttk.Label(rng, style="Hint.TLabel")
        self.rhi.pack(side="right")
        if hint:
            ttk.Label(rng, text=hint, style="Hint.TLabel").pack()

        for ev in ("<Return>", "<KP_Enter>", "<FocusOut>"):
            self.entry.bind(ev, self._typed)
        self.entry.bind("<Escape>", lambda e: self._show())

    def _s(self, v):
        return math.log10(v) if self.log else v

    def _v(self, s):
        return 10.0 ** s if self.log else s

    def set_label(self, text):
        self.label.config(text=text)

    def set_range(self, lo, hi):
        self.lo, self.hi = lo, hi
        self._busy = True
        self.scale.configure(from_=self._s(lo), to=self._s(hi))
        self._busy = False
        self.rlo.config(text=self.fmt(lo))
        self.rhi.config(text=self.fmt(hi))

    def set(self, v, notify=True):
        if self.clamp:
            v = min(max(v, self.lo), self.hi)
        if self.snap:
            v = self.snap(v)
        self.value = v
        self._busy = True
        self.scale.set(self._s(min(max(v, self.lo), self.hi)))
        self._busy = False
        self._show()
        if notify:
            self.on_change()

    def _show(self):
        self.entry.config(background=self._bg)
        self.entry.delete(0, "end")
        self.entry.insert(0, self.fmt(self.value))

    def _slid(self, s):
        if self._busy:
            return
        v = self.quant(self._v(float(s)))
        if self.snap:
            v = self.snap(v)
        if v == self.value:
            return
        self.value = v
        self._show()
        self.on_change()

    def _typed(self, event=None):
        text = self.entry.get()
        if text.strip() == self.fmt(self.value):
            return
        try:
            v = self.parse(text)
            if self.log and v <= 0:
                raise ValueError(f"'{text.strip()}' must be positive")
        except ValueError as e:
            self.entry.config(background="#ffd6d6")
            self.on_error(f"{self.label.cget('text')}: {e}")
            return
        self.set(v)


# ============================================================ app
class App(tk.Tk):
    def __init__(self, paths):
        super().__init__()
        self.title("gm/Id Explorer")
        w, h = min(1440, self.winfo_screenwidth() - 60), min(900, self.winfo_screenheight() - 100)
        self.geometry(f"{w}x{h}")
        self.minsize(900, 560)
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self._style()

        self.files = {}           # combobox label -> path
        self.lut = None
        self._job = None
        self.last = None          # last computed curves / operating point

        side = self._scroll_panel(width=340)
        main = ttk.Frame(self)
        main.pack(side="left", fill="both", expand=True)

        # ---- device
        ttk.Label(side, text="Device LUT", style="Head.TLabel").pack(anchor="w")
        row = ttk.Frame(side)
        row.pack(fill="x", pady=(3, 0))
        self.dev = ttk.Combobox(row, state="readonly")
        self.dev.pack(side="left", fill="x", expand=True)
        self.dev.bind("<<ComboboxSelected>>", lambda e: self.select(self.dev.get()))
        ttk.Button(row, text="Open…", width=7, command=self.open_files).pack(side="right", padx=(6, 0))
        self.info = ttk.Label(side, style="Hint.TLabel", justify="left", wraplength=300)
        self.info.pack(anchor="w", pady=(4, 0))
        ttk.Separator(side).pack(fill="x", pady=(10, 0))

        # ---- inputs
        p = dict(on_change=self.schedule, on_error=self.status)
        self.pL = Param(side, "L", fmt_length, parse_length_um,
                        quant=lambda v: round(v * 1e3) / 1e3, hint="bare number = µm", **p)
        self.snapL = tk.BooleanVar(value=False)
        ttk.Checkbutton(side, text="Snap L to simulated lengths", variable=self.snapL,
                        command=self._snap_changed).pack(anchor="w", pady=(2, 0))
        self.pG = Param(side, "gm/Id  (S/A)", lambda v: f"{v:.3g}", parse_value,
                        quant=lambda v: round(v, 1), clamp=False, **p)
        self.pI = Param(side, "ID", lambda v: _eng(v) + "A", parse_value, log=True, clamp=False,
                        quant=lambda v: float(f"{v:.3g}"), **p)
        self.pV = Param(side, "VDS", lambda v: _eng(v) + "V", parse_value,
                        quant=lambda v: round(v, 3), hint="operating point", **p)
        self.pI.set_range(*ID_RANGE)
        ttk.Label(side, text="Boxes take 20u, 1.5m, 100n … (SPICE style) + Enter",
                  style="Hint.TLabel").pack(anchor="w", pady=(8, 0))
        ttk.Separator(side).pack(fill="x", pady=(10, 0))

        # ---- results
        ttk.Label(side, text="Operating point", style="Head.TLabel").pack(anchor="w", pady=(8, 2))
        self.table = ttk.Frame(side)
        self.table.pack(fill="x")
        self.table.columnconfigure(1, weight=1)
        self.rows = {}
        btns = ttk.Frame(side)
        btns.pack(fill="x", pady=(8, 0))
        ttk.Button(btns, text="Copy results", command=self.copy_results).pack(side="left")
        self.msg = ttk.Label(side, style="Err.TLabel", wraplength=300, justify="left")
        self.msg.pack(anchor="w", fill="x", pady=(8, 0))

        # ---- plots
        self.fig = Figure(figsize=(11, 7), dpi=100, constrained_layout=True)
        axs = self.fig.subplots(2, 3)
        self.ax = {"ro": axs[0, 0], "a0": axs[0, 1], "nz": axs[0, 2],
                   "ft": axs[1, 0], "cgg": axs[1, 1], "fom": axs[1, 2]}
        self.canvas = FigureCanvasTkAgg(self.fig, master=main)
        bar = NavigationToolbar2Tk(self.canvas, main, pack_toolbar=False)
        bar.update()
        bar.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.mpl_connect("resize_event", lambda e: self._settle_later())
        self._settle = None
        self._init_axes()

        self.add_files(paths)
        if not self.files:
            self.status("No LUTs found in ./luts. Use Open… to load a .npz from gmid_char.py.")

    # ------------------------------------------------ setup
    def _scroll_panel(self, width):
        """Left control panel that gets a scrollbar only when the window is too short."""
        outer = ttk.Frame(self, width=width)
        outer.pack(side="left", fill="y")
        outer.pack_propagate(False)
        bg = ttk.Style(self).lookup("TFrame", "background")
        cv = tk.Canvas(outer, highlightthickness=0, background=bg)
        sb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(cv, padding=(14, 10))
        win = cv.create_window(0, 0, window=inner, anchor="nw")

        def fit(event=None):
            cv.itemconfigure(win, width=cv.winfo_width())
            cv.configure(scrollregion=(0, 0, cv.winfo_width(), inner.winfo_reqheight()))
            need = inner.winfo_reqheight() > cv.winfo_height() > 1
            if need and not sb.winfo_ismapped():
                sb.pack(side="right", fill="y", before=cv)
            elif not need and sb.winfo_ismapped():
                sb.pack_forget()
                cv.yview_moveto(0)

        def wheel(event):
            w = self.winfo_containing(event.x_root, event.y_root)
            if sb.winfo_ismapped() and w is not None and str(w).startswith(str(outer)):
                cv.yview_scroll(-1 if (event.num == 4 or event.delta > 0) else 1, "units")

        inner.bind("<Configure>", fit)
        cv.bind("<Configure>", fit)
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(ev, wheel, add="+")
        return inner

    def _style(self):
        st = ttk.Style(self)
        if "clam" in st.theme_names():
            st.theme_use("clam")
        bold = tkfont.nametofont("TkDefaultFont").copy()
        bold.configure(weight="bold")
        st.configure("Head.TLabel", font=bold)
        st.configure("Hint.TLabel", foreground="#6b6b6b")
        st.configure("Key.TLabel", foreground="#444444")
        st.configure("Val.TLabel", font=tkfont.nametofont("TkFixedFont"))
        st.configure("Err.TLabel", foreground="#b3261e")

    def _init_axes(self):
        spec = {  # key: (title, y unit, log y, corner for the value label)
            "ro":  ("Output resistance  ro", "Ω", True, "left"),
            "a0":  ("Intrinsic gain  A0", None, False, "left"),
            "ft":  ("Transit frequency  fT", "Hz", True, "left"),
            "cgg": ("Gate capacitance  Cgg", "F", False, "left"),
            "nz":  ("Input-referred noise  vn(f)", "V/√Hz", True, "right"),
            "fom": ("FOM  fT · gm/Id", "Hz/V", True, "lower right"),
        }
        self.art = {}
        for k, ax in self.ax.items():
            title, unit, log, corner = spec[k]
            line, = ax.plot([], [], color=COLORS[k], lw=2)
            vline = ax.axvline(0, color="0.45", ls="--", lw=1, visible=False)
            dot, = ax.plot([], [], "o", color="black", ms=6, zorder=5)
            note = ax.text(0.5, 0.5, "", transform=ax.transAxes, ha="center", va="center",
                           color="0.4", wrap=True)
            ax.set_title(title, loc="left", fontsize=11)
            low, side = corner.startswith("lower"), corner.split()[-1]
            val = ax.text(0.03 if side == "left" else 0.97, 0.04 if low else 0.96, "",
                          transform=ax.transAxes, ha=side, va="bottom" if low else "top",
                          fontsize=9.5, color="0.15", zorder=6,
                          bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="0.8", alpha=0.85))
            if log:
                ax.set_yscale("log")
                ax.yaxis.set_major_formatter(EngLogFormatter(unit))
                ax.yaxis.set_minor_formatter(EngLogFormatter(unit))
                ax.grid(True, which="minor", alpha=0.15)
            elif unit:
                ax.yaxis.set_major_formatter(EngFormatter(unit=unit))
            ax.grid(True, which="major", alpha=0.45)
            self.art[k] = dict(line=line, vline=vline, dot=dot, note=note, log=log, val=val)
        self.ax["a0"].set_ylabel("V/V")

        nz = self.ax["nz"]
        nz.set_xscale("log")
        nz.xaxis.set_major_formatter(EngLogFormatter("Hz"))
        nz.xaxis.set_minor_formatter(EngLogFormatter("Hz"))
        nz.set_xlabel("Frequency")
        self.art["nz"]["line"].set_marker("o")
        self.art["nz"]["line"].set_markersize(4)

    # ------------------------------------------------ files
    def add_files(self, paths):
        """Add LUT files to the device list and show the first of them."""
        first = None
        for path in map(Path, paths):
            label = next((k for k, v in self.files.items() if v == path), None)
            if label is None:
                label = path.stem
                if label in self.files:
                    label = f"{label} ({path.parent.name})"
                self.files[label] = path
            first = first or label
        self.dev.config(values=list(self.files))
        if first:
            self.select(first)

    def open_files(self):
        names = filedialog.askopenfilenames(title="Open gm/Id LUT",
                                            filetypes=[("gm/Id LUT", "*.npz"), ("All files", "*")])
        if names:
            self.add_files([Path(n).resolve() for n in names])

    def select(self, label):
        try:
            lut = prepare(load_lut(self.files[label]))
            for k in ("ID", "GM", "GDS", "L", "VGS", "VDS", "W"):
                if k not in lut:
                    raise KeyError(f"missing '{k}'")
        except Exception as e:                       # bad / foreign file: keep the old one
            self.status(f"Could not load {self.files[label].name}: {e}")
            if self.lut is None:
                self.dev.set("")
            return
        first = self.lut is None
        self.lut, self.label = lut, label
        self.dev.set(label)

        pm = str(lut.get("TYPE", "")) == "pmos"
        self.vg, self.vd = ("VSG", "VSD") if pm else ("VGS", "VDS")
        Ls, vgs, vds = lut["L"], lut["VGS"], lut["VDS"]
        self.vds_axis = vds[vds > 0]
        self.info.config(text=(
            f"{str(lut.get('TYPE', '?')).upper()}  ·  {lut.get('CORNER', '?')}  ·  "
            f"{float(lut.get('TEMP', np.nan)):g} °C  ·  ref W = {fmt_length(float(lut['W']))}, "
            f"nf = {int(lut.get('NF', 1))}\n"
            f"L: {', '.join(fmt_length(x) for x in Ls)}\n"
            f"{self.vg} {vgs[0]:g}–{vgs[-1]:g} V,  {self.vd} {vds[0]:g}–{vds[-1]:g} V"))

        self.pV.set_label(self.vd)
        self.pL.set_range(float(Ls[0]), float(Ls[-1]))
        g0, g1 = gmid_span(lut)
        self.pG.set_range(g0, g1)
        self.pV.set_range(float(self.vds_axis[0]), float(self.vds_axis[-1]))
        self._snap_changed(notify=False)
        if first:
            self.pL.set(float(Ls[0]), notify=False)
            self.pG.set(min(max(DEFAULTS["gmid"], g0), g1), notify=False)
            self.pI.set(DEFAULTS["id"], notify=False)
            self.pV.set(float(vds[-1]) / 2, notify=False)
        else:                                        # keep values, clamp into the new LUT
            for prm in (self.pL, self.pG, self.pI, self.pV):
                prm.set(prm.value, notify=False)

        for k in ("ro", "a0"):
            self.ax[k].set_xlim(0, float(vds[-1]))
            self.ax[k].set_xlabel(f"{self.vd} (V)")
        for k in ("ft", "cgg", "fom"):
            self.ax[k].set_xlim(float(vgs[0]), float(vgs[-1]))
            self.ax[k].set_xlabel(f"{self.vg} (V)")
        self.ax["cgg"].set_visible("CGG" in lut)
        self.ax["ft"].set_visible("CGG" in lut)
        self.ax["fom"].set_visible("CGG" in lut)
        has_n = "SID" in lut
        self.ax["nz"].set_visible(has_n)
        # Without noise data the FOM plot also takes the empty noise slot above it.
        gs = self.ax["fom"].get_gridspec()
        self.ax["fom"].set_subplotspec(gs[1, 2] if has_n else gs[:, 2])
        if has_n:
            fn = lut["NOISE_F"]
            self.ax["nz"].set_xlim(fn[0], fn[-1])
        self.refresh()

    def _snap_changed(self, notify=True):
        if self.lut is None:
            return
        Ls = self.lut["L"]
        self.pL.snap = (lambda v: float(Ls[np.argmin(np.abs(Ls - v))])) if self.snapL.get() else None
        self.pL.set(self.pL.value, notify=notify)

    # ------------------------------------------------ compute + draw
    def schedule(self):
        """Coalesce bursts of slider events into one redraw."""
        if self._job is None:
            self._job = self.after(15, self.refresh)

    def refresh(self):
        self._job = None
        lut = self.lut
        if lut is None:
            return
        L, gmid, ID, VDS = self.pL.value, self.pG.value, self.pI.value, self.pV.value
        has_c, has_n = "CGG" in lut, "SID" in lut
        vds = self.vds_axis

        def sweep(expr):
            return np.array([lookup(lut, expr, L, v, GM_ID=gmid) for v in vds])

        with np.errstate(divide="ignore", invalid="ignore"):
            ro = 1.0 / (sweep("GDS_ID") * ID)
            a0 = sweep("GM_GDS")
            vgs = lut["VGS"]
            if has_c:
                ft = _curve(lut, "GM_CGG", L, VDS) / (2 * np.pi)
                idc = _curve(lut, "ID", L, VDS)
                ok = np.isfinite(idc)
                if ok.any():
                    ft[~ok | (idc <= ID_FLOOR_REL * np.max(idc[ok]))] = np.nan
                fom = ft * _curve(lut, "GM_ID", L, VDS)        # fT * gm/Id, W-independent

        try:
            r = size_device(lut, L, gmid, ID, VDS)
            err = None
        except ValueError as e:
            r, err = None, str(e)
        if r is not None:
            q = lambda e: lookup(lut, e, L, VDS, GM_ID=gmid) * ID
            for key, expr in (("CGG", "CGG_ID"), ("CGS", "CGS_ID"), ("CGD", "CGD_ID")):
                if expr in lut:
                    r[key] = q(expr)

        nan = float("nan")
        get = lambda k: r[k] if r is not None and k in r else nan
        if has_c:                                       # Cgg vs VGS of the sized device (fixed W)
            cgg = _curve(lut, "CGG", L, VDS) / float(lut["W"]) * get("W")
        vd, vg = self.vd, self.vg
        self._draw("ro", vds, ro, VDS, get("RO"), f"{_eng(get('RO'))}Ω @ {vd} = {_eng(VDS)}V")
        self._draw("a0", vds, a0, VDS, get("A0"), f"{get('A0'):.1f} V/V @ {vd} = {_eng(VDS)}V")
        if has_c:
            self._draw("ft", vgs, ft, get("VGS"), get("FT"),
                       f"{_eng(get('FT'))}Hz @ {vg} = {_eng(get('VGS'))}V", zero_ok=False)
            # Marker read off the plotted curve so it sits on it (between simulated
            # lengths the curve and the CGG_ID lookup blend L differently)
            cgg_m = float(np.interp(get("VGS"), vgs, cgg)) if np.isfinite(get("VGS")) else nan
            self._draw("cgg", vgs, cgg, get("VGS"), cgg_m,
                       f"{_eng(cgg_m)}F @ {vg} = {_eng(get('VGS'))}V,  W = {fmt_length(get('W'))}")
            ok = np.isfinite(fom)
            pk = int(np.nanargmax(np.where(ok, fom, -np.inf))) if ok.any() else None
            self._draw("fom", vgs, fom, get("VGS"), get("FT") * gmid,
                       f"{_eng(get('FT') * gmid)}Hz/V @ {vg} = {_eng(get('VGS'))}V"
                       + (f"\npeak {_eng(fom[pk])}Hz/V @ {vg} = {_eng(vgs[pk])}V" if pk is not None else ""),
                       zero_ok=False)
        if has_n:
            self._draw_noise(r)
        if err:
            for k in ("ro", "a0", "cgg", "nz"):
                self.art[k]["note"].set_text(
                    "gm/Id = %g is not reachable here" % gmid
                    if not np.isfinite(self.art[k]["line"].get_ydata()).any() else "")
        self.fig.suptitle(
            f"{lut.get('MODEL', self.label)}:  L = {fmt_length(L)},  gm/Id = {gmid:g} S/A,  "
            f"ID = {_eng(ID)}A,  {vd} = {_eng(VDS)}V", fontsize=12)
        # Auto-layout roughly doubles the draw time: while values are changing quickly
        # (a drag), keep the last layout and redo it once they stop.
        if self._settle is not None:
            _auto_layout(self.fig, False)
        self.canvas.draw_idle()
        self._settle_later()

        self.last = dict(L=L, gmid=gmid, ID=ID, VDS=VDS, r=r)
        self._fill_table(r)
        self.status(err or "")

    def _settle_later(self):
        if self._settle is not None:
            self.after_cancel(self._settle)
        self._settle = self.after(250, self._relayout)

    def _relayout(self):
        self._settle = None
        _auto_layout(self.fig, True)
        self.canvas.draw_idle()

    def _draw_noise(self, r):
        fn = self.lut["NOISE_F"]
        if r is not None:
            self._draw("nz", fn, r["VN"], np.nan, np.nan,
                       f"{_eng(r['VN'][0])}V/√Hz @ {_eng(fn[0])}Hz\n"
                       f"{_eng(r['VN'][-1])}V/√Hz @ {_eng(fn[-1])}Hz", force_label=True)
        else:
            self._draw("nz", fn, np.full(len(fn), np.nan), np.nan, np.nan, "")

    def _draw(self, k, x, y, xm, ym, label, zero_ok=True, limits=None, force_label=False):
        a, ax = self.art[k], self.ax[k]
        log = a["log"]
        x, y = np.asarray(x, float), np.asarray(y, float)
        a["line"].set_data(x, y)
        ly = y if limits is None else np.asarray(limits, float)
        ok = np.isfinite(ly) & ((ly > 0) if log else True)
        if ok.any():
            y0, y1 = float(ly[ok].min()), float(ly[ok].max())
            if log:
                l0, l1 = math.log10(y0), math.log10(y1)
                pad = max(0.06 * (l1 - l0), 0.05)
                ax.set_ylim(10 ** (l0 - pad), 10 ** (l1 + pad))
            else:
                if zero_ok and y0 >= 0 and k == "a0":
                    y0 = 0.0
                pad = 0.06 * (y1 - y0) or 0.05 * abs(y1) or 1.0
                ax.set_ylim(y0 - (0 if y0 == 0 else pad), y1 + pad)
            a["note"].set_text("")
        else:
            a["note"].set_text("no data in this range")
        mark = np.isfinite(xm) and np.isfinite(ym) and (ym > 0 or not log)
        a["dot"].set_data([xm] if mark else [], [ym] if mark else [])
        a["vline"].set_visible(bool(np.isfinite(xm)))
        if np.isfinite(xm):
            a["vline"].set_xdata([xm, xm])
        a["val"].set_text(label)
        a["val"].set_visible(bool((mark or force_label) and label))

    def _fill_table(self, r):
        rows = []
        if r is not None:
            L, ID = self.last["L"], self.last["ID"]
            rows = [
                (self.vg, f"{r['VGS'] * 1e3:.1f} mV"),
                (f"{self.vg} − VT", f"{r['VOV'] * 1e3:.1f} mV") if np.isfinite(r["VOV"]) else None,
                ("2/(gm/Id)", f"{r['VEFF'] * 1e3:.1f} mV"),
                ("W", f"{fmt_length(r['W'])}"),
                ("W/L", f"{r['W'] / L:.3g}"),
                ("gm", f"{_eng(r['GM'])}S"),
                ("ro", f"{_eng(r['RO'])}Ω"),
                ("A0", f"{r['A0']:.1f} V/V  ({20 * math.log10(r['A0']):.1f} dB)"
                 if r["A0"] > 0 else "—"),
                ("fT", f"{_eng(r['FT'])}Hz") if "FT" in r else None,
                ("Cgg", f"{_eng(r['CGG'])}F") if "CGG" in r else None,
                ("Cgs", f"{_eng(r['CGS'])}F") if "CGS" in r else None,
                ("Cgd", f"{_eng(r['CGD'])}F") if "CGD" in r else None,
                ("ID/W", f"{r['ID_W'] * 1e6:.3g} µA/µm"),
            ]
            if "SID" in r:                              # input noise at a few frequencies
                fn = r["NOISE_F"]
                show = {0, len(fn) - 1} | {int(np.argmin(np.abs(np.log10(fn / f))))
                                           for f in (1e3, 1e6) if fn[0] < f < fn[-1]}
                rows += [(f"vn @ {_eng(fn[i])}Hz", f"{_eng(r['VN'][i])}V/√Hz") for i in sorted(show)]
            rows = [x for x in rows if x]
        self.result_rows = rows
        shown = rows or [("—", "")]
        while len(self.rows) < len(shown):          # reuse label pairs; add more if needed
            i = len(self.rows)
            self.rows[i] = (ttk.Label(self.table, style="Key.TLabel"),
                            ttk.Label(self.table, style="Val.TLabel"))
        for i, (kl, vl) in self.rows.items():
            if i < len(shown):
                kl.config(text=shown[i][0])
                vl.config(text=shown[i][1])
                kl.grid(row=i, column=0, sticky="w")
                vl.grid(row=i, column=1, sticky="e")
            else:
                kl.grid_remove()
                vl.grid_remove()

    # ------------------------------------------------ misc
    def status(self, text):
        self.msg.config(text=text)

    def copy_results(self):
        if not self.last or not getattr(self, "result_rows", None):
            return
        s = self.last
        head = (f"{self.label}: L = {fmt_length(s['L'])}, gm/Id = {s['gmid']:g} S/A, "
                f"ID = {_eng(s['ID'])}A, {self.vd} = {_eng(s['VDS'])}V")
        text = "\n".join([head] + [f"{k:<10} {v}" for k, v in self.result_rows])
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status("Results copied to the clipboard.")

    def _quit(self):
        self.quit()
        self.destroy()


def main(argv):
    App(find_luts(argv)).mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
