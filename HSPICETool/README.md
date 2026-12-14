# HSPICETool

HSPICETool sets up, runs and views Synopsys HSPICE simulations of a schematic-only netlist. The engineer exports the schematic as an HSPICE netlist (elements, subcircuits and parameters, no analyses) and describes everything else in a setup window: analyses, model files and corners, design variables, Monte Carlo, probes and measures with spec limits, options. HSPICETool writes one complete deck per corner and temperature (one deck per repetition when the setup repeats an analysis type), runs the decks in parallel, judges every run from its listing and opens the results in its own waveform viewer. The netlist file itself is never changed.

**Workflow**

1. Export the schematic as an HSPICE netlist (`my_amp.sp`).
2. Open it with `python3 hspice.py my_amp.sp`.
3. Describe the simulation on the tabs of the setup window; the setup is saved beside the netlist.
4. Press **Run**: one deck per corner and temperature is written to `output/<run>/` and simulated.
5. Open **Waveforms**: overlay the runs, place cursors, evaluate measurements, check the specs.

![Setup window, Analyses tab](docs/screenshots/setup_analyses.png)

![Waveform viewer, transient of three corners with cursors and rise-time measurements](docs/screenshots/viewer_transient.png)

**Status:** tested on synthetic data and in two server self-check runs against HSPICE (2026-12-12, 2026-12-13; engineer's reports); see [Verification status and limitations](#verification-status-and-limitations) and run the [server self-check](#server-self-check) first.

## Contents

- [Requirements and installation](#requirements-and-installation)
- [Quick start](#quick-start)
- [The netlist](#the-netlist)
- [Setup window](#setup-window)
- [Waveform viewer](#waveform-viewer)
- [Command line](#command-line)
- [GMIDTool link](#gmidtool-link)
- [Server self-check](#server-self-check)
- [Verification status and limitations](#verification-status-and-limitations)
- [Troubleshooting](#troubleshooting)
- [Files and development](#files-and-development)

## Requirements and installation

| Component | Requirement |
|---|---|
| Python | 3.8 or newer |
| Packages | `numpy`, `PyQt5>=5.12`, `pyqtgraph>=0.12.4` (`requirements.txt`) |
| Simulator | Synopsys HSPICE 2020 or later, started as `hspice` from `$PATH` or by the command set on the Options tab |
| RF analyses | the same `hspice` binary with an HSPICE RF licence |
| gm/Id tab | GMIDTool, found through the tab, `$GMIDTOOL_HOME` or `../GMIDTool` beside the HSPICETool directory |

**Python packages** (no root needed):

```bash
python3 -m pip install --user -r requirements.txt
```

**X11 libraries.** A desktop installation usually has the libraries Qt needs. On AlmaLinux 8/9 they are:

```bash
sudo dnf install libxkbcommon-x11 xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil
```

PyQt5 is the tested binding. When `PYQTGRAPH_QT_LIB` is not set and PyQt5 is installed, HSPICETool selects it. The command-line modes `--deck`, `--run`, `--unchecked` and `--selfcheck` need only numpy.

**Simulator command.** HSPICETool starts the simulator as `<command> -i <stem>.sp -o <stem> [-mt N] [extra arguments]` in the run directory. The command may be a full path or a wrapper script (for example a job-queue submission that waits for the job).

## Quick start

1. **Open the netlist:** `python3 hspice.py my_amp.sp`. The window title shows the netlist. The window starts with an empty setup. When a saved setup `my_amp.sp.hspicetool.json` exists, the status bar and the log (**Log** button) name it with its modification date; **Setup > Load Saved Setup** (Ctrl+L) loads it, and `python3 hspice.py my_amp.sp --restore` loads it at start.
2. **Models & Corners:** add the model library with **Add model file…**, give its default section, then add corners with **Add typical set…** or **Add** and type the temperatures (for example `-40 27 125`).
3. **Analyses:** choose **Add ▾**, pick an analysis, fill the fields marked `*`. The statement preview shows the line that goes into the deck.
4. **Outputs:** add probes (`v(out)`) and measures; give spec limits where the Measures view should mark pass and fail.
5. **Run** (Ctrl+R). When the run table shows `ok` for every run, press **Waveforms** (Ctrl+W) and double-click a signal in the results tree.

The problems badge in the top right corner must read **No problems** before **Run** is enabled; click it for the list.

## The netlist

**What the netlist may contain:** elements, subcircuits (`.SUBCKT`/`.MACRO`), `.PARAM`, `.GLOBAL`, `.MODEL`, `.INCLUDE`/`.LIB`/`.HDL`/`.VEC`, `.DATA` blocks and `.IF` blocks. The first line of the file is the title (HSPICE rule). Continuation lines (`+`), `*` comment lines and `$` in-line comments follow the HSPICE rules; names compare case-insensitively.

**What HSPICETool does with the rest.** The netlist is embedded into each deck through a rewrite; every change is listed in a rewrite report (Options tab, *Netlist controls*, and the Deck dialog) with file, line number and reason, so nothing is removed silently.

| Netlist content | Treatment in the deck |
|---|---|
| Title line | turned into a comment |
| Analyses, `.TEMP`, `.PROBE`, `.PRINT`, `.PLOT`, `.GRAPH`, `.LPRINT`, `.MEASURE` | commented out with the prefix `*HSPICETool* ` (switch *Comment out analyses…* on the Options tab, on by default) |
| `.OPTION` keys the tool sets (`POST`, `POST_VERSION`, `PROBE`, `PSF`, `CSDF`, `WDF`, `ARTIST`, `MEASFORM`, the keys of the Options tab, the Monte Carlo seed and options) | removed from the statement; the other keys stay |
| Top-level `.PARAM` of a name that is also a design variable or a corner parameter | removed from its statement (the old statement is kept as a comment) |
| Relative `.INCLUDE`/`.LIB`/`.HDL`/`.VEC` path | made absolute when the file exists relative to the netlist directory, otherwise left unchanged with a warning (the deck lives in `output/<run>/`) |
| `.END` and everything after it | removed; the deck writer adds its own `.END` |
| `.ALTER` | refused: reported as a problem that blocks the run; use corners instead |
| Control statements inside included files | not stripped; reported as a warning |

`.END` or `.ALTER` in the extra lines of the Options tab is a problem as well.

**The netlist file is never modified.** It is read again automatically when it changes on disk (checked every 2 s) and with **Rescan**.

**Setup file.** Everything entered in the setup window is stored in `<netlist file>.hspicetool.json` beside the netlist (for example `my_amp.sp.hspicetool.json`), saved 500 ms after each change by an atomic rename. Paths below the setup file's directory are stored relative to it. `--setup <file>` selects another setup file, in the GUI and on the command line. An unreadable setup file is copied to `<file>.broken` before the first save.

**Start state of the setup window.** The window starts with an empty setup, so that no probe, analysis value or plot of an earlier session is taken for the current one. The saved setup file is loaded only on request:

| Request | Effect |
|---|---|
| `--restore` | loads `<netlist file>.hspicetool.json` at start |
| `--setup <file>` | loads that file at start |
| **Setup > Load Saved Setup** (Ctrl+L) | loads the setup as it was on disk when the window started; asks first when the window holds a setup that is not empty; disabled when there is nothing to load |

- **No write without an edit:** a session that starts empty and is never edited leaves the setup file unchanged.
- **Backup before the first write:** a session that did not load the setup file copies it to `<setup file>.bak` before its first save, and says so in the log. One backup is kept; the next such session replaces it.
- **Load Saved Setup after the first write:** it loads the `.bak` of this session and copies it back over the setup file. The window is then in the state of a `--restore` start.
- **Batch modes:** `--deck` and `--run` always load the setup file.

**Generated decks are refused as netlists.** A deck written by HSPICETool (`output/<run>/<stem>.sp`, `<stem>__p<k>.sp`, a Monte Carlo chunk or a deck of a deck) starts with the header `* <title> | HSPICETool <run>`, `* generated <time>`, `* netlist: <path>`, `* corner …`. The setup window, `--deck` and `--run` refuse such a file with exit code 2 and write nothing; the message names the run and the netlist the deck was generated from. Wrapping a deck again would nest its results under `output/<run>/output/<run>/` and give two result sets the same run name.

**Output layout.** Each run writes into `<netlist dir>/output/<run label>/`. Before a run, only the files `<stem>.*` and `<stem>__p<k>.*` of that directory are deleted (also those of deck parts the setup no longer has); `<stem>` is the netlist file name without extension, with characters other than letters, digits, `_`, `+` and `-` replaced by `_`. A netlist whose own stem ends in `__p<number>` is refused (a deck problem), because that name belongs to the deck parts.

**Repeated analyses: one deck per repetition.** The first run on the installed HSPICE (2020 or newer) wrote no `.mt0` for the first of two `.TRAN` statements of one deck, only the `.mt1` of the second. A setup that repeats an analysis type is therefore written as several decks per run, each run as a simulator job of its own, so that every job holds at most one statement of a type and its results are numbered 0:

- The enabled analyses without a requirement (OP, DC, AC, TRAN, TF, PZ, SENS, DCMATCH, STATEYE, HB, HBOSC, HBLSP, SN, SNOSC, ENV, ENVOSC) are grouped by type in list order. Deck part 1, `<stem>.sp`, holds the first analysis of every type; part k, `<stem>__p<k>.sp`, holds the k-th analysis of every type that has one.
- Analyses that need another one (NOISE, ACMATCH, LSTB, DISTO, FFT, FOUR, TRANNOISE, the HB/SN follow-ups, PHASENOISE, ACPHASENOISE, ENVFFT) and the `.LIN` entries (LIN, LINNF: they reuse the first `.AC` entry or write their own `.AC`) stay in part 1, so they run with the first analysis of their host type only; the deck notes say so.
- Every part holds the same title (with `deck k of n` and its types added), `.TEMP`, model files, `.PARAM`, netlist body, extra lines and `.OPTION` line; its own analyses; and the `.PROBE` and `.MEASURE` lines whose keyword an analysis of the part provides (part 1 holds all of them). A `.MEASURE TRAN` line is therefore in every part that holds a `.TRAN`, as HSPICE applies it to every `.TRAN` of one deck.
- Monte Carlo chunks apply to every part. A setup without a repeated type gives exactly the one deck of earlier versions.
- Since every part runs in its own simulation, two OP, TF, HB, SN, … entries are no longer the "only one per simulation, only the last one is used" problem; it stays for the entries kept in part 1 (two NOISE, ACMATCH, HBAC, HBXF, SNAC).

The viewer loads all parts of a run into one dataset (a part k ≥ 2 only when its deck `<stem>__p<k>.sp` exists). A file number of part k counts on from the same kind in the parts before it, so the names are those of the one-deck layout: two `.TRAN` give the tables `tran` and `tran#1`, and the measures of part 2's `.mt0` the names an `.mt1` had (`trise#1` when part 1's `.mt0` has `trise` too).

| File | Content |
|---|---|
| `<stem>.sp` | the deck of the run (part 1) |
| `<stem>__p<k>.sp` and `<stem>__p<k>.*` | deck part k ≥ 2 and its results, listing and console log, with the same suffixes as below |
| `<stem>.lis` | the HSPICE listing (judged for the run status) |
| `<stem>.console.log` | standard output and standard error of the simulator |
| `<stem>.tr#`, `.sw#`, `.ac#` | transient, DC and AC/noise waveforms (ASCII, read by the viewer) |
| `<stem>.hb#`, `.hr#`, `.xf#`, `.pn#`, `.snpn#`, `.jt#`, `.sn#`, `.snf#`, `.snac#`, `.snxf#`, `.ptn#`, `.snptn#`, `.ev#`, `.fe#`, `.hl#`, `.ls#`, `.ss#`, `.snft#`, `.trnz#` | HSPICE RF waveform files, opened when they are ASCII post files; `.snf#` is the Shooting Newton spectrum (SNFD probes of `.SN`/`.SNOSC`), shown as *SN spectrum* |
| `<stem>.mt#`, `.ms#`, `.ma#` and the RF `.mb#`, `.mp#`, `.mpn#`, `.msnpn#`, `.msnptn#` | measure results |
| `<stem>.sNp` | Touchstone files (`.LIN`) |
| `.sc#`, `.print*`, `.p2d#`, `.citi#` | listed in the results tree and opened as text, not parsed |

The gm/Id tab writes into `output/gmid/<run label>/` (see [GMIDTool link](#gmidtool-link)).

## Setup window

The window has a menu bar (**Setup > Load Saved Setup**), a header (netlist name and path, **Rescan**, theme switch, problems badge), seven tabs and the run bar with the run table below them. The log is a separate window (see [Run bar, run table and log window](#run-bar-run-table-and-log-window)). The setup is the single source of truth: every edit is saved, and the decks of all runs are rebuilt in the background to update the problems badge.

### Analyses

The list on the left holds the analyses in deck order. The check box enables an entry; drag to reorder; **Duplicate** and **Delete** (Delete key) act on the selection, Ctrl+Z restores the last deleted entry. **Add ▾** lists every analysis of the tab. The form on the right shows the fields of the selected analysis (`*` marks a required field, units in brackets), a collapsible **Syntax and notes** section with the reference syntax, the **Sweep** box, the **Statement** preview and the problems of this entry. Values take SPICE suffixes (`10p`, `1meg`; `M` is milli).

The tables below are generated from the analysis registry by `docs/make_tables.py`. *Syntax in the reference* states whether the generated syntax was confirmed in the HSPICE reference extract the registry was built from (command reference E-2010.12, simulation and analysis guide B-2008.09, RF user guide of the same period); the note says what is unconfirmed.

<!-- generated by docs/make_tables.py: analyses-main -->
| Statement | Analysis | Purpose | Prerequisites | Sweep | Syntax in the reference |
|---|---|---|---|---|---|
| `.OP` | Operating point | Operating point. | one per simulation | — | confirmed |
| `.DC` | DC sweep | DC sweep. | — | data, Monte Carlo | confirmed |
| `.AC` | AC small-signal | AC small-signal analysis. | — | parameter, data, Monte Carlo | confirmed |
| `.NOISE` | Noise | Noise analysis at the frequencies of the .AC sweep. | an enabled .AC; one per simulation | — | confirmed |
| `.TRAN` | Transient | Transient analysis. | — | parameter, data, Monte Carlo | confirmed |
| `.TRANNOISE` | Transient noise | Transient noise. | an enabled .TRAN | Monte Carlo | not confirmed: the SWEEP MONTE form is taken from one cmdref example (p.320) |
| `.TF` | Transfer function | DC small-signal transfer function. | one per simulation | — | confirmed |
| `.PZ` | Pole-zero | Pole-zero analysis. | — | — | confirmed |
| `.SENS` | DC sensitivity | DC small-signal sensitivities. | one per simulation | — | confirmed |
| `.DCMATCH` | DC mismatch | DC mismatch analysis. | one per simulation | — | confirmed |
| `.ACMATCH` | AC mismatch | AC mismatch analysis. | an enabled .AC; one per simulation | — | confirmed |
| `.LSTB` | Loop stability | Loop gain by Middlebrook injection. | an enabled .AC | — | confirmed |
| `.DISTO` | Distortion | AC small-signal distortion. | an enabled .AC | — | confirmed |
| `.FFT` | FFT | Spectrum of a transient result. | an enabled .TRAN | — | confirmed |
| `.FOUR` | Fourier | Fourier analysis. | an enabled .TRAN | — | confirmed |
| `.STATEYE` | Statistical eye | Statistical eye analysis. | P (port) elements in the netlist | — | confirmed |
<!-- end of generated: analyses-main -->

**Sweep kinds** (the `SWEEP` clause of an analysis; the *Sweep* column above lists which kinds an analysis accepts):

| Kind | Written as | Fields |
|---|---|---|
| None | no clause | — |
| Parameter | `SWEEP var LIN\|DEC\|OCT np start stop`, `SWEEP var POI n v1 v2 …`, `SWEEP var start stop step` | variable, type, start, stop, points or step, POI values |
| Data | `SWEEP DATA=name` | name of a `.DATA` block in the extra lines or the netlist |
| Monte Carlo | `SWEEP MONTE=n [firstrun=k]` or `SWEEP MONTE=list(…)` | number of samples, first sample, or a list such as `1:10 15 20:30` |

For `LIN`, `DEC` and `OCT` the third value is a **number of points** (per decade or octave for `DEC`/`OCT`): a positive integer, a parameter name or a quoted expression. `vg LIN 0.01 0.3 0.9` (0.01 points) is a problem; for start, stop and increment use the type `STEP`. The same holds for the two sweeps of `.DC`.

With a netlist loaded, a sweep variable that is not `TEMP`, a top-level source or element, a `.PARAM` of the netlist, or a parameter of the Variables tab or of a corner gives the note `sweep variable '<name>' is not a parameter or source of the netlist or the Variables tab (it must then be defined in a model file or an included file)`; it does not block the run.

`.DC` has its own nested second sweep in its form instead of a `SWEEP` parameter clause. The sweep variable of `.AC` (also for the LIN and noise-figure entries) is an independent source named as in the netlist, a parameter whose name does not start with V or I, or `TEMP`; with a netlist loaded, a V/I name must be a top-level source.

### RF Analyses

![RF Analyses tab with harmonic balance selected](docs/screenshots/setup_rf.png)

The RF tab works like the Analyses tab. **Insert source…** appends an RF source template (HB voltage, current or power source, two-tone source, HBAC/SNAC small-signal source, ports, HBOSC probe source) to the extra lines of the Options tab, to be edited there. RF analyses run with the same `hspice` command and need an HSPICE RF licence.

<!-- generated by docs/make_tables.py: analyses-rf -->
| Statement | Analysis | Purpose | Prerequisites | Sweep | Syntax in the reference |
|---|---|---|---|---|---|
| `.LIN` | Linear network (S-parameters) | Linear network parameters from P (port) elements. | P (port) elements in the netlist | parameter, data, Monte Carlo | confirmed |
| `.LIN` | Noise figure (two-port, .LIN) | Two-port noise figure and noise parameters (LNA) through .LIN noisecalc=1. | P (port) elements in the netlist | parameter, data | confirmed |
| `.HB` | Harmonic balance | Harmonic balance steady state. | one per simulation | parameter, data, Monte Carlo | confirmed |
| `.HBOSC` | HB oscillator | Harmonic-balance oscillator analysis. | one per simulation | parameter | confirmed |
| `.HBAC` | HB AC (periodic AC) | Periodic small-signal AC around the HB steady state. | an enabled .HB or .HBOSC; one per simulation | — | confirmed |
| `.HBNOISE` | HB noise | Cyclostationary noise around the HB steady state. | an enabled .HB or .HBOSC | — | confirmed |
| `.HBXF` | HB transfer function | Transfer function from every source to one output around the HB steady state. | an enabled .HB or .HBOSC; one per simulation | — | confirmed |
| `.HBLSP` | HB large-signal S-parameters | Power-dependent S-parameters of a two-port. | P (port) elements in the netlist | — | confirmed |
| `.HBLIN` | HB frequency-translation S-parameters | Frequency-translation S-parameters and noise figure. | an enabled .HB or .HBOSC; P (port) elements in the netlist | — | confirmed |
| `.SN` | Shooting Newton | Shooting-Newton periodic steady state. | one per simulation | parameter | not confirmed: .MEASURE SN/SNFD appears only in an example |
| `.SNOSC` | Shooting Newton oscillator | Shooting-Newton oscillator analysis. | one per simulation | parameter | not confirmed: SWEEP clause assumed to follow the .SN form 'SWEEP parameter_sweep' (manual example .SN tres=10p period=2n SWEEP phase POI 5 0.0 22.5 45.0 67.5 90.0); no .SNOSC example |
| `.SNAC` | SN AC | Periodic AC around the SN steady state. | an enabled .SN or .SNOSC; one per simulation | — | not confirmed: output keyword: the syntax prints '.PRINT/.PROBE SN', the example uses '.print snac'; '.MEASURE SNAC' appears only in that example; probes default to SN, SNAC is accepted |
| `.SNNOISE` | SN noise | Cyclostationary noise around the SN steady state. | an enabled .SN or .SNOSC | — | confirmed |
| `.SNXF` | SN transfer function | Transfer function around the SN steady state. | an enabled .SN or .SNOSC | — | confirmed |
| `.SNFT` | SN Fourier transform | FFT of an SN result. | an enabled .SN or .SNOSC | — | not confirmed: the need for an enabled .SN/.SNOSC is inferred, not stated |
| `.PHASENOISE` | Phase noise | Oscillator phase noise. | an enabled .HBOSC or .SNOSC | — | confirmed |
| `.ACPHASENOISE` | AC phase noise (PLL) | Small-signal phase-domain noise of a closed-loop PLL, used with a normal .AC. | an enabled .AC | — | confirmed |
| `.PTDNOISE` | Periodic time-dependent noise | Periodic time-dependent noise. | an enabled .SN or .SNOSC | — | confirmed |
| `.ENV` | Envelope | Envelope simulation (HB at each envelope step). | — | — | confirmed |
| `.ENVOSC` | Envelope oscillator | Oscillator start-up/shut-down by envelope simulation. | — | — | confirmed |
| `.ENVFFT` | Envelope FFT | FFT of an envelope result. | an enabled .ENV or .ENVOSC | — | not confirmed: the need for an enabled .ENV/.ENVOSC is inferred, not stated |
<!-- end of generated: analyses-rf -->

#### Noise figure of an LNA against bias

The entry **Noise figure (two-port, .LIN)** (key `LINNF`) computes the two-port noise parameters through `.LIN noisecalc=1`, for example NFmin against a swept gate bias.

1. **Ports:** place a P element with `port=1` at the input and one with `port=2` at the output (for example `p1 in 0 port=1 z0=50`). Further ports are terminated in their reference impedance; with fewer than two ports the noise calculation is skipped, so this is a problem that blocks the run.
2. **Bias:** sweep an independent source by its name (`vg`), or a `.PARAM` whose name does not start with V or I (`.AC SWEEP` does not accept such a parameter name); `TEMP` is allowed as well. With a netlist loaded, a V/I name must be a top-level source.
3. **Analysis:** add the entry on the RF tab, keep the frequency sweep `POI 1 2.4G` (one frequency) or give a range, and choose the sweep kind *Bias or parameter sweep* (for example `vg`, start 0.3, stop 0.9, step 0.01). Adding the entry also adds the probe line `.PROBE AC nfmin nf rn gamma_opt(m) gamma_opt(p) g_as s21(db) s11(db) s22(db) k_stability_factor` unless it exists. The deck receives exactly:

   ```text
   .AC POI 1 2.4G SWEEP vg 0.3 0.9 0.01
   .LIN noisecalc=1
   .PROBE AC nfmin nf rn gamma_opt(m) gamma_opt(p) g_as s21(db) s11(db) s22(db) k_stability_factor
   ```

   A plain `gamma_opt` probe writes only |Γopt| (observed, see below), so the entry asks for magnitude and phase. The typed forms `(m)` and `(p)` of the 2008 user guide are accepted by HSPICE 2020 or newer and written `gamma_op(mag` and `gamma_op(phase`, the phase in degrees (observed on the third server run).

   Only one `.LIN` is allowed per deck: use either this entry or the LIN entry (with `noisecalc=1` there when its other options are needed). As for LIN, an enabled AC entry is reused instead of the entry's own frequency sweep.
4. **Run** as usual.
5. **Plot:** double-click `nfmin` in the results tree. A swept table with one frequency point per member is plotted against the sweep variable (graph *AC vs vg*), so cursors, the trace table and `xmin(nfmin)` work on NFmin(bias) directly. **Tools > LNA Noise Summary** (also in the context menu of the analysis in the results tree) draws NFmin and NF (axis *noise figure (dB)*), and S21 and G_AS (axis *gain (dB)*), against the bias and adds per run: minimum NFmin, the bias where it occurs, NF, Rn and |Γopt| there; cursor A marks the minimum.

**Two stored forms, one meaning.** The same physical data reach the tool in two forms, and `hspicetool/results/linparams.py` gives every consumer (viewer, LNA summary, noise circles, self-check) the same canonical values from either:

| Quantity | Form of the 2008 guide | Form written by HSPICE 2020 or newer (observed, O4) | Canonical value |
|---|---|---|---|
| NFMIN, NF | `nfmin`, `nf`: power ratio | `nfmin(db`, `nf(db`: dB (10·log10 of the ratio) | power ratio |
| G_AS (G_MAX …) | `g_as`: power ratio | `g_as(mag`: power ratio | power ratio |
| RN | `rn`: Ω | `rn(mag`: Ω | Ω |
| K_STABILITY_FACTOR | `k_stability_factor` | `k_stabil(mag` | linear |
| GAMMA_OPT | `gamma_opt`: complex, two columns | `gamma_op(mag`: \|Γopt\| only; with `gamma_opt(m) gamma_opt(p)` also `gamma_op(phase` in degrees (observed, O5) | complex |

Names are cut to 8 characters and carry a type word after an unclosed parenthesis in the observed form. The stored names and values are kept as written; nothing is converted on read. A plain request finds the one typed form of its base (`nfmin` finds `nfmin(db`); with `gamma_opt(m)` and `gamma_opt(p)` stored, a plain `gamma_opt` finds no stored signal, and the viewer builds the complex Γopt from magnitude and phase. With only \|Γopt\| stored, the noise circles are refused with a status line that names the stored signal and the probes to add.

**Display and reference temperature.** A ratio (plain `nfmin`, `g_as(mag` …) is shown in dB as 10·log10 (display mode *dB10*, chip label `[dB10]`) with the ratio as the mode *Ratio*; a dB form (`nfmin(db`) is shown as written, so both forms give the same dB numbers. In the calculator, `db10(nfmin)` is NFmin in dB only for the ratio form; with the observed form `nfmin` is already in dB. What `.MEASURE AC ... nfmin` returns (dB or ratio) is not observed. The noise factor is F = 1 + Na/(Ga·k·T0·Δf) with the fixed reference **T0 = 290 K**, independent of the simulation temperature. The NF of the HB and SN noise analyses is written in dB and is not converted.

**Noise circles.** **Tools > Noise Circles on Smith Chart…** draws Γopt and the circles of constant NF at NFmin + 0.25, 0.5, 1 and 2 dB (editable) for one sweep member and frequency (default: those of the smallest NFmin), with rn = Rn/z0 and z0 the Smith chart's reference impedance:

N_i = (F_i − Fmin)·|1 + Γopt|²/(4·rn), centre Γopt/(1 + N_i), radius √(N_i·(N_i + 1 − |Γopt|²))/(1 + N_i),

the locus of F(Γs) = Fmin + 4·rn·|Γs − Γopt|²/((1 − |Γs|²)·|1 + Γopt|²) = F_i, all F as ratios.

![LNA noise summary: NFmin and NF in dB against the gate bias, minimum marked by cursor A](docs/screenshots/viewer_noisefigure.png)

### Models & Corners

![Models & Corners tab with two model files and three corners](docs/screenshots/setup_corners.png)

- **Model files:** each file is written as `.LIB '<path>' <section>` (kind `lib`) or `.INCLUDE '<path>'` (kind `include`), with a default section.
- **Corners:** name, one column per model file with the section of that corner (`(default)` uses the file's default section, `(omit)` leaves the file out of that corner), temperatures in °C, and parameter overrides such as `vdd=0.72`.
- **Add typical set…** creates any of the TT, SS, FF, SF and FS corners for one library at the given temperatures, with the closest section names found in the library preselected.
- **Nominal temperature** is used by a corner without temperatures and by the run `nominal` when no corner is defined.
- The summary line counts the runs: corners × temperatures, and the Monte Carlo split.

**Run label rule.** A run is one enabled corner at one temperature, labelled `<corner>_<temperature>C`:

| Element | Rule | Example |
|---|---|---|
| Corner name | characters other than letters, digits, `_`, `+`, `-` become `_` | `ss` |
| Temperature | integer as is, `m` for minus, `p` for the decimal point | `27`, `m40`, `27p5`, `m0p25` |
| Duplicate label | `_2`, `_3`, … appended (compared case-insensitively) | `tt_27C_2` |
| No corner defined | one run `nominal_<nominal temperature>C` | `nominal_27C` |
| Monte Carlo split | `<label>__mc<first>-<last>` per chunk | `ss_m40C__mc1-10` |

### Variables

The design variables are written as `.PARAM name=value` in the parameters block, before the netlist body, so netlist expressions can use them; the netlist's own top-level definition of the same name is removed. A corner parameter replaces the global value of the same name (one definition per name in each deck). **Import from netlist…** copies top-level parameters; the *Netlist* column shows the netlist value.

**Monte Carlo** is switched on per analysis with the sweep kind *Monte Carlo*. This tab holds the common settings: **Seed** (`.OPTION SEED=`), **Sampling method** (`.OPTION SAMPLING_METHOD=`, option name not confirmed), further options, and **Split into N parallel jobs**. Statistical variations come from the model files or from parameters such as `agauss(…)`.

**Job splitting.** With N > 1, the samples 1 … n are divided into N contiguous chunks whose sizes differ by at most one, and each chunk becomes a run of its own with `SWEEP MONTE=<count> firstrun=<first>`, for every corner and temperature. Splitting requires that every Monte Carlo sweep uses a plain sample count (no first run, no list) and that all use the same count; otherwise the runs are not split and a note says why. Whether the chunks reproduce the samples of one unsplit run with the same seed is not confirmed. The viewer merges the measure values of the chunks back into one sample list per run.

### Outputs

![Outputs tab with probes and measures with spec limits](docs/screenshots/setup_outputs.png)

- **Signals to save:** all node voltages and source currents (HSPICE default) or only the probes (`.OPTION PROBE`).
- **Probes:** one row per analysis keyword and expression list, written as `.PROBE <keyword> <expressions>`; **Add from netlist…** picks nodes and instances from the hierarchy, **Template ▾** offers typical expressions per analysis.
- **Measurements:** name, analysis keyword and body, written as `.MEASURE <keyword> <name> <body>`; **Spec min**, **Spec max** and **Unit** are not written to the deck, they set the pass/fail colouring of the viewer's Measures tab and the histogram limits.
- A probe or measure whose analysis is not enabled is a problem. Measure names are case-insensitive and must be unique; a note warns above 16 characters.
- In a harmonic frequency-domain probe (keywords `HB`, `HBOSC`, `SNFD`) a bare `hertz` without a harmonic index is a problem: HSPICE stored it as `par(hertz)` with 0 in every row (observed 2026-12-14). Write `hertz[1]` (not yet confirmed on the installed version) or nothing: the `.snf#` of `.SNOSC` and the `.hb#` of `.HBOSC` hold the oscillation frequency as column `f0` without a probe. An enabled `.SN` or `.SNOSC` without an `SNFD` probe gives a note: HSPICE then writes no `.snf#`, so the viewer has no SN spectrum and no `f0`.

### Options

- **Simulator:** command, extra arguments, threads (`-mt N`, *off* = not given), parallel jobs (runs at the same time; each job takes a licence).
- **.OPTION:** `POST` (2 = ASCII, the only format the viewer reads), `POST_VERSION` (2001 default), run level, integration method, `ACCURATE`, `SCALE`, further keys, and verbatim option lines.
- **Extra lines:** written after the netlist and the design variables, before the options and analyses: stimuli, `.IC`/`.NODESET`, `.DATA` blocks, RF sources.
- **Netlist controls:** the switch that comments out the netlist's analyses and output statements, and the rewrite report of the first run's deck.

**Deck block order.** Each block starts with a `* ---- <block> ----` comment. The same setup gives identical decks except for the `* generated <time>` line.

| Order | Block | Content |
|---|---|---|
| 1 | header | `* <title> \| HSPICETool <run>` (with `\| deck k of n (<types>)` when the run has several decks), generation time, netlist path, corner and temperature (and Monte Carlo samples) |
| 2 | temperature | `.TEMP <t>` |
| 3 | model files | `.LIB` / `.INCLUDE` lines of the corner |
| 4 | parameters | `.PARAM` per design variable and corner parameter, corner value wins |
| 5 | netlist | the rewritten netlist body |
| 6 | extra lines | as typed on the Options tab |
| 7 | options | `.OPTION POST=2 POST_VERSION=2001 …` and the verbatim option lines (last, so the tool's options win) |
| 8 | analyses | the enabled analyses of this deck part in list order |
| 9 | probes | `.PROBE` lines (part k ≥ 2: those its analyses provide) |
| 10 | measures | `.MEASURE` lines (part k ≥ 2: those its analyses provide) |
| 11 | end | `.END` |

### gm/Id

The gm/Id tab is a front-end for GMIDTool's characterization of a gm/Id testbench netlist; see [GMIDTool link](#gmidtool-link).

### Run bar, run table and log window

![Finished run: run bar and run table](docs/screenshots/setup_run.png)

| Control | Action |
|---|---|
| **Run** (Ctrl+R) | write the decks of all runs and start them (one job per deck), at most *parallel jobs* at a time; disabled while the badge reports problems |
| **Stop** (Ctrl+.) | stop every running simulation (SIGTERM to its process group, SIGKILL 5 s later) and drop the queued ones |
| Closing the window | while simulations or gm/Id jobs run, asks *Stop and close* or *Keep waiting*; *Stop and close* sends SIGTERM to every process group, waits at most 5 s under the message *Stopping simulations…*, sends SIGKILL to what is left, then closes |
| **Deck…** (Ctrl+D) | show the deck of any run exactly as written (without the time line), with its rewrite report; a run with several decks shows them one after another, each under a `* ==== deck k of n: <file> ====` header |
| **Waveforms** (Ctrl+W) | open the viewer on `output/`; when a run has finished since the viewer last read the results, or the viewer was closed in between, the results are read again |
| **Output folder** | open `output/` in the file manager |
| **Log** | show the log window and bring it to the front |
| *Open waveforms when the run finishes* | open or reload the viewer after the last run (remembered per user) |
| Problems badge | **No problems** or the number of problems over all runs; click for the list, double-click a problem to go to its tab |
| Run table | one row per simulator job: status, elapsed time, errors, warnings, first error; a run with several decks has one row per deck (`<run>` for part 1, `<run> [TRAN #2]` for part 2); double-click opens the row's listing; the context menu opens the listing, the folder, the deck or reruns the whole run |
| Log window | simulator output and every event of the setup window, in a window of its own; **Clear** empties it (see below) |
| Ctrl+S | save the setup now (it is saved automatically 500 ms after each change) |
| **Setup > Load Saved Setup** (Ctrl+L) | replace the setup in the window by the saved setup (see [Start state of the setup window](#the-netlist)) |

**Run status rule.** A run is `ok` only when the simulator exits with code 0, the listing `<stem>.lis` exists, it contains `job concluded` and it contains no `**error**` line. Otherwise the run is `failed`, and the first error line (or the missing listing) is shown. Other states: `queued`, `running`, `cancelled`, `not started`. Warnings (`**warning**` lines) are counted but do not fail a run. A run of several decks passes only when every one of its jobs is `ok`; the summary then reads `PASS: n/n runs ok (m jobs)` or `FAIL: k of n runs failed (j of m jobs failed)`. The corner summary on the Models & Corners tab gives the job count when it differs from the run count.

**Log window.** The log is a separate top-level window titled `HSPICE log — <netlist file>`, not a pane of the setup window. It opens when simulations start (**Run**, a rerun from the run table, a gm/Id characterization), without taking the keyboard focus, so Ctrl+. still stops the runs; when it is already open it comes to the front, when minimized it is restored. It does not open at start or when a run is refused for deck problems (the problems list opens instead); the **Log** button opens it at any time. On its first opening in a session it has the size of the setup window and sits beside it (right, else left; when the screen has no room, offset from the setup window's top-left corner); afterwards it keeps the size and position you give it, also after it was closed. Closing it only hides it: the text is kept and new lines keep arriving. Closing the setup window closes it too. It holds the last 5000 lines.

![Log window after the demo run](docs/screenshots/setup_log.png)

The setup window geometry and the open-on-finish check box are stored per user in `QSettings('EmbeddedSilicon', 'HSPICETool')`, as is the theme. The log window's size and position are kept for the session only.

## Waveform viewer

The viewer opens from the setup window (**Waveforms**) or alone with `python3 hspice.py --view <files or directories>`. It opens with the results tree and no graph, trace, cursor or measurement.

**Plots within a session and saved plots.** Within a session the plots stay through **Reload** and re-simulation. Opened from the setup window, the viewer state (graphs, traces, cursors, measurements, panels) is stored in the setup file from the first plot of the session on; opening the viewer alone changes nothing in the file. **File > Restore Saved Plots** shows the plots stored in the setup when the setup window loaded it (`--restore`, `--setup` or **Load Saved Setup**), with the spec limits of the current setup. The action is disabled when that setup holds no plots, after an empty start until **Load Saved Setup**, and in the standalone viewer.

**Results browser.** The tree lists each run, its analyses, the signals grouped by instance path, a *Measures* node with the measure results and a *Files* node with the text files. The filter field takes text or wildcards (also instance paths such as `x1.x2.`); the toggles **V**, **I** and **…** show or hide voltages, currents and other signals. Double-click plots a signal; drag signals onto a strip, or below the last strip for a new one. HSPICE stores signal names without the closing parenthesis (`v(out`); the viewer shows them with it (`v(out)`, a repeated name `v(out)#2`) in the tree, the trace labels and table, titles, dialogs and exported headers, and inserts that form into the calculator (by drag, completion or *Plot Against…*). Either spelling works in expressions: `v(out)` as it is, the stored `v(out` in quotes (`'v(out'`). The context menu offers *Plot in New Strip*, *Plot in Active Strip*, *Plot for All Runs*, *Plot Family Members…*, *Use as X*, *Bode*, *Smith Chart*, *Polar*, *Spectrum…*, *Eye Diagram…*, and for swept measures *Histogram* and *Values vs Sample Index*.

**Values against a sweep.** A swept table whose members hold one x point each (such as `.AC POI 1 f SWEEP vg …`) is plotted as value against the sweep variable instead of a family of one-point traces. For a swept table with several points per member, *Plot vs Sweep at Frequency…* (context menu of the signal or the trace) plots the value at one x of every member against the sweep variable. The sweep variable has a unit when the deck `<stem>.sp` in the run directory shows a top-level independent source of that name (`v…`: V, `i…`: A; also the x axis of a `.DC` source sweep) or when it is `TEMP` (°C); any other sweep variable (a parameter) has none.

**Graphs and strips.** Each analysis has a graph tab; a graph holds strips that share the x axis. New traces go into a new strip, or into the active strip when **Overlay** is ticked. Strips can be merged, split and deleted from the context menu. Frequency axes start logarithmic when they span more than two decades.

**Cursors.** Cursors A and B are placed at the mouse with the keys A and B (or the toolbar buttons) and can be dragged; Esc clears them. The readout above the graph gives A, B, Δx and 1/Δx; *Zoom to Cursors A–B* (Z) zooms to them. *Snap Cursors* places them on samples of the selected trace. *Horizontal Cursors* (strip context menu) adds two draggable y cursors.

**Families.** A swept analysis (Monte Carlo, parameter or data sweep) plots all members of the selected signal; *Family Members…* chooses members and switches on the min/max envelope. Up to 12 members are drawn as separate traces, more as one bundle.

**Runs panel.** One line per run with its colour; untick a run to hide it in every graph and in the measurements. *Plot for All Runs* gives each run its own fixed colour.

**Trace table.** Rows grouped by strip: value at the mouse (@hover), at A and B, Δ(B−A), slope, and Min, Max, Pk-Pk, Mean and RMS over the visible x window (x-weighted, exact on linear segments). The check box hides a trace; **Copy table** copies the table. The context menu of a trace sets the display mode of complex signals (dB20, magnitude, phase, real, imaginary, group delay) and of `.LIN` power ratios (dB10, ratio), style, *Plot Against…*, solo, rename and strip moves.

**Calculator.** The line below the graph evaluates an expression on the analysis of the active graph, for every visible run. A waveform result is plotted; a scalar result is added to the measurements list. **ƒx** inserts a function; Up and Down recall earlier expressions; Esc clears the line. Signals are written as in HSPICE (`v(out)`, `i(x1.m3)`, `v(a,b)`, `v(out)[2]`); numbers take SPICE suffixes; operators are `+ - * / ^`; constants `pi`, `twopi`, `kb`, `q`.

Conventions that matter:

- **FFT amplitude:** `fft` is single-sided; `|fft|` at a bin is the **peak amplitude** of a sinusoid at that frequency.
- **PSD:** `psd` is one-sided in unit²/Hz; its integral over 0 … fs/2 is the mean square of the record.
- **Noise:** `rmsnoise` and `intnoise` take a one-sided noise density in unit/√Hz (HSPICE `onoise`/`inoise`) and integrate w² over frequency; `psd2rms` takes unit²/Hz.
- **Phase margin:** `pm` is 180° plus the phase at the unity-gain frequency, with the phase referred to the sign of the low-frequency gain after removing integrators, so an inverting loop gain gives the same margin as the non-inverting one.
- **Bandwidth:** `bw(w)` defaults to 3 dB below the low-frequency value; `bw(w, db=6)` sets another drop.
- **Phase:** `ph` is in degrees, unwrapped along x; `phrad` in radians.
- **Power ratios:** the `.LIN` noise outputs `nfmin`, `nf` and the gains `g_as`, `g_max` … enter as ratios; `db10(nfmin)` is NFmin in dB.
- **Display of dB and degrees:** values in dB, dBm, dBc and degrees are shown without SI prefix (0.45 dB, not 450 mdB).
- **Values without unit:** a quantity without unit is shown as a plain number (|Γopt| 0.55, not 550 m), in exponent form only below 1e-4 and from 1e6: on the axes (no SI prefix in the title or the ticks), in the cursor readout, the trace table, the measurements list, tooltips and the status bar. Quantities with a unit keep the SI prefix (560 mV).

The function table is generated from `wavemath.FUNCTIONS` by `docs/make_tables.py`.

<!-- generated by docs/make_tables.py: functions -->
**Math**

| Function | Alias | Meaning |
|---|---|---|
| `abs(w)` | — | Absolute value; \|w\| for complex input. Keeps the unit. |
| `sqrt(w)` | — | Square root (NaN for negative real input, principal root for complex). |
| `exp(w)` | — | e to the power w (complex allowed). |
| `ln(w)` | — | Natural logarithm; complex input uses \|w\|. |
| `log10(w)` | — | Base-10 logarithm; complex input uses \|w\|. |
| `sin(w)` | — | Sine (radians). |
| `cos(w)` | — | Cosine (radians). |
| `tan(w)` | — | Tangent (radians). |
| `atan(w)` | — | Arc tangent (radians). |
| `min(a, b)` | — | Element-wise minimum of two waveforms or numbers (ymin(w) is the smallest value of w). |
| `max(a, b)` | — | Element-wise maximum of two waveforms or numbers (ymax(w) is the largest value of w). |
| `pow(a, b)` | — | a to the power b, the same as a^b. |

**Complex / AC**

| Function | Alias | Meaning |
|---|---|---|
| `mag(w)` | — | Magnitude \|w\|. Keeps the unit. |
| `db20(w)` | `db` | 20·log10\|w\| in dB (voltage/current ratio). |
| `db10(w)` | — | 10·log10\|w\| in dB (power ratio). Apply it only to a .LIN output stored as a ratio: plain nfmin, nf, g_as ... (the form of the 2008 guide) or g_as(mag; db10(nfmin) is then NFmin in dB. The .ac# file of HSPICE 2020 or newer holds nfmin(db and nf(db already in dB (a plain nfmin then finds nfmin(db): use them as they are, without db10. |
| `ph(w)` | `phase` | Phase in degrees, unwrapped along x. |
| `phrad(w)` | — | Phase in radians, unwrapped along x. |
| `real(w)` | `re` | Real part. Keeps the unit. |
| `imag(w)` | `im` | Imaginary part (zero for real input). Keeps the unit. |
| `conj(w)` | — | Complex conjugate. Keeps the unit. |
| `unwrap(w, period=360)` | — | Removes jumps larger than period/2 from a phase waveform (period 360 for degrees, 2\*pi for radians; default 2\*pi if the unit is rad, else 360). Complex input: the unwrapped phase in degrees, as ph(w). |
| `gd(w)` | — | Group delay -dφ/dω in seconds, φ the unwrapped phase in radians and ω = 2π·f (x in Hz). |

**Waveform**

| Function | Alias | Meaning |
|---|---|---|
| `deriv(w)` | — | Derivative dw/dx (second-order differences on non-uniform x). |
| `integ(w)` | — | Running integral ∫w dx from the first point (trapezoid rule). |
| `clip(w, x1, x2)` | — | The part of w between x1 and x2, with interpolated end points. |
| `shift(w, dx)` | — | w moved along x by dx: the result at x + dx is w at x. |
| `xscale(w, k)` | — | x multiplied by k (the x unit is cleared unless k = 1). |
| `resample(w, n)` | — | n uniformly spaced points over the x range (linear interpolation). |
| `smooth(w, n)` | — | Moving average over n samples (centred; fewer samples at the ends). Sample-based, not x-weighted. |
| `freq(w, dir="rise", level=mid)` | — | Frequency 1/T of each cycle between consecutive crossings, at the middle of the cycle (level default (max+min)/2). |
| `period(w, dir="rise", level=mid)` | — | Period T of each cycle between consecutive crossings, at the middle of the cycle. |
| `duty(w, level=mid)` | — | Duty cycle in % of each cycle between rising crossings (high time / T), at the middle of the cycle. |
| `tie(w, dir="rise", level=mid)` | — | Time-interval error of each crossing against the least-squares ideal clock t0 + k·T (actual − ideal, positive = late), in x units, at the crossing times. A missing cycle is not detected. |
| `envelope_hi(w)` | — | Upper envelope: linear interpolation through the local maxima, held flat before the first and after the last. |
| `envelope_lo(w)` | — | Lower envelope: linear interpolation through the local minima, held flat before the first and after the last. |

**Time-domain measure**

| Function | Alias | Meaning |
|---|---|---|
| `ymax(w)` | — | Largest value (NaN samples skipped). |
| `ymin(w)` | — | Smallest value (NaN samples skipped). |
| `xmax(w)` | — | x of the largest value (the first one on ties). |
| `xmin(w)` | — | x of the smallest value (the first one on ties). |
| `pp(w)` | — | Peak-to-peak: ymax − ymin. |
| `average(w)` | `avg` | x-weighted mean (1/Δx)∫w dx by the trapezoid rule (correct for non-uniform steps). One point: its value. |
| `rms(w)` | — | x-weighted RMS sqrt((1/Δx)∫w² dx), ∫w² exact on each linear segment. One point: its magnitude. |
| `stddev(w)` | — | x-weighted standard deviation: the RMS of w − average(w). |
| `initial(w)` | — | Value at the first x (magnitude for complex). |
| `final(w)` | — | Value at the last x (magnitude for complex). |
| `value(w, x)` | — | Value at x by linear interpolation (magnitude for complex; take real/imag/ph first for parts); NaN outside. |
| `cross(w, level, n=1, dir="either")` | — | x of the n-th crossing of level (n &lt; 0 counts from the end), linear interpolation; dir rise, fall or either. |
| `risetime(w, lo=10, hi=90)` | — | Time from lo % to hi % of the step initial → final (first rising edge through hi %, from the last lo % crossing before it). The waveform must rise (final &gt; initial). |
| `falltime(w, hi=90, lo=10)` | — | Time from hi % to lo % of the step final → initial (levels as % of the swing above the final value). The waveform must fall (final &lt; initial). |
| `slewrate(w, lo=10, hi=90)` | — | Slope between the lo % and hi % levels of the step: positive for a rising, negative for a falling waveform. |
| `delay(w1, w2, level1=mid, level2=mid, dir1="either", dir2="either", n1=1, n2=1)` | — | cross(w2, level2, n2, dir2) − cross(w1, level1, n1, dir1); levels default to (max+min)/2 of each waveform. |
| `overshoot(w)` | — | Peak beyond the final value in % of the step initial → final. |
| `undershoot(w)` | — | Largest excursion back below the final value after the waveform first reaches it (above it for a falling step), in % of the step initial → final; 0 if it never reaches the final value. |
| `settling(w, tol=1)` | — | Time from the first sample after which w stays within ±tol % of the step around the final value (the band edge is interpolated). |
| `frequency(w, dir="rise", level=mid)` | — | Average frequency (N − 1)/(t_N − t_1) over the N crossings (as ICDesigner); NaN with fewer than two. |
| `periodjitter(w, dir="rise", level=mid)` | — | Standard deviation (population, ddof = 0) of the cycle periods, in x units; NaN with fewer than two periods. |
| `dutycycle(w, level=mid)` | — | Mean of the per-cycle duty cycle, in %. |

**AC measure**

| Function | Alias | Meaning |
|---|---|---|
| `dcgain(w)` | — | Magnitude \|w\| at the lowest frequency (linear); equals the gain when the AC source magnitude is 1. A node voltage gives a unitless ratio (the AC source magnitude is the reference), a current keeps its unit. |
| `bw(w, db=3)` | — | First frequency where \|w\| falls db below its low-frequency value (interpolated in dB vs log f). |
| `ugf(w)` | — | Unity-gain frequency: first fall of \|w\| through 0 dB (interpolated in dB vs log f). |
| `pm(w)` | — | Phase margin in degrees: 180 + phase at the unity-gain frequency. The phase is referred to the sign of the low-frequency gain after removing integrators (counted from the low-frequency slope), so an inverting loop gain gives the same margin as the non-inverting one and K(1+s/z)/s² keeps its −180°. |
| `gainmargin(w)` | `gm` | Gain margin in dB: −20·log10\|w\| at the first fall of the referred phase (see pm) through −180°. |
| `gbw(w)` | — | Gain-bandwidth product dcgain(w)·bw(w) in Hz. |
| `peaking(w)` | — | Largest \|w\| in dB minus the low-frequency \|w\| in dB (&gt;= 0). |
| `fpeak(w)` | — | Frequency of the largest \|w\| (the sample, not interpolated). |

**Spectrum**

| Function | Alias | Meaning |
|---|---|---|
| `fft(w, n=0, window="hann", x1=start, x2=end)` | — | Single-sided complex spectrum vs Hz; \|fft\| is the peak amplitude of a sinusoid at that bin. The window [x1, x2] is resampled to n points unless uniform (n = 0: next power of two, at most 2^20). Windows: rect, hann, hamming, blackman, blackmanharris, flattop, kaiser&lt;beta&gt;. |
| `psd(w, n=0, window="hann", x1=start, x2=end)` | — | One-sided power spectral density in unit²/Hz: 2·\|X\|²/(fs·Σw²) (no factor 2 at DC and Nyquist), so ∫psd df is the mean square of the record. Same windowing and resampling as fft. |
| `thd(w, f0=None, nharm=9)` | — | Total harmonic distortion in % (amplitude ratio) of harmonics 2 … nharm (aliased ones folded into 0 … fs/2), each the largest bin within the main lobe around k·f0. f0 default: the largest non-DC bin. w: a time waveform (fft with defaults is applied) or an fft() result. |
| `thd_db(w, f0=None, nharm=9)` | — | Total harmonic distortion in dBc: 10·log10(P_harmonics/P_signal). |
| `sfdr(w, f0=None)` | — | Spurious-free dynamic range in dBc: fundamental peak bin over the largest bin outside the DC and fundamental main lobes (peak-bin reading: use flattop for non-coherent tones). |
| `snr(w, f0=None, nharm=9)` | — | Signal-to-noise ratio in dB: signal over the noise in 0 … fs/2 without DC and harmonics 2 … nharm. |
| `sinad(w, f0=None)` | `sndr` | Signal-to-noise-and-distortion ratio in dB: signal over everything else in 0 … fs/2 except DC. |
| `enob(w, f0=None)` | — | Effective number of bits: (SINAD − 1.76 dB)/6.02 dB. |

**Noise**

| Function | Alias | Meaning |
|---|---|---|
| `rmsnoise(w, f1=start, f2=end)` | — | RMS noise sqrt(∫w² df) of a one-sided density w in unit/√Hz (HSPICE onoise/inoise), log-log interpolated between points (exact for white and 1/f segments). |
| `intnoise(w)` | — | Running RMS noise sqrt(∫w² df) from the first frequency, against frequency (w in unit/√Hz). |
| `psd2rms(w, f1=start, f2=end)` | — | RMS value sqrt(∫w df) of a one-sided power spectral density w in unit²/Hz, log-log interpolated. A psd() result is summed bin by bin (bins with f1 &lt;= f &lt;= f2), so the full band gives the record's RMS exactly. |

**X-Y**

| Function | Alias | Meaning |
|---|---|---|
| `yvsy(y, x)` | — | X-Y waveform: y against x over the sweep of y (the sweep becomes the curve parameter). Complex operands enter as their magnitude (a Nyquist plot is yvsy(imag(w), real(w))). x on another grid is interpolated onto the sweep points of y where the two overlap. |
<!-- end of generated: functions -->

**Measurements list.** Every scalar expression appears with one row per run (and per member for swept runs). **Plot vs Sweep** plots the last measurement against the run or the sweep variable; **Histogram** shows its distribution. Rows can be deleted; **Clear all** empties the list.

![Bode plot with phase margin, unity-gain frequency and DC gain in the measurements list](docs/screenshots/viewer_bode.png)

**Measures tab and specs.** The fixed tab *Measures* shows the measure-file results of all runs in one table with Min, Max, spec limits and a status per row. A value inside its spec is marked ✓, outside ✗; a missing or failed measure with a spec counts as a fail (the spec is not demonstrated), without a spec it has no status. The CSV export of the result library (`results.collect.export_measures_csv`) uses the same rule (`collect.check_spec`). Measures with one value per sample (Monte Carlo, sweeps) are summarised below with n, failed, mean, σ, min, max, median and yield (fraction of all samples inside the spec, failed samples counted as outside); double-click a row for its histogram. **Export CSV…** writes both tables. The spec limits come from the Outputs tab when the viewer is opened from the setup window.

![Measures tab with pass and fail against the spec limits](docs/screenshots/viewer_measures.png)

**Histogram.** Freedman–Diaconis bins (overridable), the normal curve from mean and σ, the spec limits as lines, the yield, and a cursor readout of count and cumulative percentage. *vs sample index* plots the values against the sample number.

![Histogram of a Monte Carlo measure with spec limits and yield](docs/screenshots/viewer_histogram.png)

**Spectrum.** *Spectrum…* on a time-domain trace opens a dialog for window (rect, hann, hamming, blackman, blackmanharris, flattop, kaiser&lt;β&gt;), number of points, record range (default: cursors A–B, else the visible range) and y scale (dBV, dBc, linear; dBV is 20·log10 of the peak amplitude in volts). The graph marks the harmonics and reads out f0, A(f0), THD, SNR, SINAD, ENOB and SFDR. These figures are clean only with **coherent sampling**: an integer number of signal periods in the record and a uniform time step (`.TRAN` with a fixed step and `.OPTION DELMAX`); otherwise leakage spreads the tone and the window choice matters (flattop for amplitudes, blackmanharris for a low noise floor).

![Spectrum of an ADC record with harmonic markers and THD, SNR, ENOB](docs/screenshots/viewer_spectrum.png)

**Eye diagram.** *Eye Diagram…* folds a transient trace with the unit interval (UI; *from frequency* takes 1/`frequency` of the trace), an offset, the number of UI shown and a threshold. Eye width is the UI minus the spread of the threshold crossings folded into one UI; eye height is the lowest sample above the threshold minus the highest sample below it at the eye centre (half a UI after the crossing centre, ±5 % UI); the jitter readout is the peak-to-peak crossing spread.

**Smith chart and polar plot.** Complex signals (S-parameters from Touchstone or `.LIN` files, AC signals) can be shown on a Smith chart or a polar plot. The readout at the mouse gives f, |Γ|, ∠Γ, Z and the equivalent series L or C for the reference impedance z0 (default 50 Ω, editable). *S-Parameter Overview* plots all S-parameters of a run in dB.

**HB spectrum and time reconstruction.** HB results are drawn as stems over frequency; `p(…)` signals default to dBm (10·log10(|P|/1 mW)), voltages to dBV. *Reconstruct Time Waveform* computes x(t) = Re Σ A_k·exp(j2π·f_k·t), with the DC term taken once, over two periods of the lowest non-zero frequency. This **assumes that the harmonics A_k are peak amplitudes**; the self-check with `--rf` (check `rf.hb.vin`) confirms or refutes it on the installed HSPICE. *Plot Harmonic vs Sweep…* plots one harmonic against an HB sweep.

**SN spectrum.** The Shooting Newton spectrum `<stem>.snf#` (the SNFD probes of `.SNOSC`) is drawn like the HB spectrum: stems over frequency, voltages in dBV by default, `p(…)` in dBm, readout of phase and harmonic index, *Plot Harmonic vs Sweep…* for a swept table. *Reconstruct Time Waveform* is not offered for it: the peak-phasor convention is confirmed for `.hb0` only, and the SN time waveform is in `<stem>.sn#`. As for `.hb#`, the deck gives the reader no layout hint, so the table carries a "layout inferred" warning; the file with the frequency probe also carries one naming the column widths taken from the header count fields (`par(hertz)` complex). The layout is observed on one server run (O8 in `hspicetool/results/postfile.py`); a swept `.snf0` is read on the engineer's server and shown as one stem plot per sweep member (engineer's report, 2026-12-14), but its layout has not been described in detail; not observed are `.SN` without an oscillator and more than one tone.

**Frequency of a harmonic against the sweep.** For a swept harmonic table (`.snf#`, `.hb#` of `.HBOSC` or `.HB` with a `SWEEP`, with the index column `n0`), *Plot Frequency vs <sweep>…* (context menu of the table item, of a signal or of a trace; the status line and the table tooltip name it) asks for a harmonic k from 1 to the highest `n0` and plots, for every sweep member, the frequency of the row whose `n0` equals k against the sweep variable (k = 1: the oscillation frequency f0, the tuning curve of a VCO; k = 2: the range of the second harmonic). Each harmonic is one curve `H<k>` in the graph *Frequency vs <sweep>*; every visible run with the same swept table adds its own curve in its run colour, runs with another sweep are named in the status line, which also gives the lowest and highest frequency with their sweep values and the range. A member without that row has no point. The manual route is `k*ymax(f0)` in the calculator, Evaluate, then *Plot vs Sweep*. The swept `.snf#` file of the tests (`synth.write_snosc_post` with a sweep) assumes the layout of the swept `.tr#`/`.ac#` files; it is not a copy of a server file.

**Harmonic index columns.** In the HB and SN spectra (`.hb#`, `.snf#`) the columns `n0` (harmonic index) and `f0` (fundamental, the same in every row; `n1 f1 …` for further tones) are facts of the table, not signals: the results tree does not list them; the table's item shows `f0 = 1 GHz · 87 harmonics` and its tooltip gives each tone with its highest harmonic index. For `.HBOSC` and `.SNOSC`, f0 is the oscillation frequency; for a swept table the tooltip gives the range of f0 over the members. The status line repeats it when the graph opens or a trace is selected, and the jitter dialog takes f0 as the default carrier when the run stores no carrier value. The columns stay in the table: `f0` and `n0` work in calculator expressions.

**Phase noise and integrated jitter.** Phase-noise results L(f) in dBc/Hz are plotted against offset frequency. HSPICE 2020 or newer writes the phase noise of `.PHASENOISE` method 0 as `nlp_l(f)` (observed); the trace keeps that name, and `phnoise` in the calculator finds it when it is the only `<method>_l(f)` signal of the table. *Integrated Jitter Between Cursors…* (Tools menu or graph context menu) adds the RMS jitter over the band f1 … f2 (default: cursors A–B) to the measurements:

σ_t = (1 / (2π·f0)) · √(2 · ∫ 10^(L(f)/10) df) over f1 … f2,

with f0 the carrier (taken from the run when it is stored there) and power-law interpolation between the points. The factor 2 counts both sidebands of the single-sideband L(f).

**Reload and auto-reload.** **Reload** (F5) reads every source again and redraws the same plots; traces stay bound to run, analysis and signal. **Auto-reload** reloads every 2 s while result files change, for watching a running simulation. Large files load in a background thread with a progress indicator and **Cancel**.

**Sessions and export.** *Save Session…* / *Load Session…* store the viewer state as JSON; *Restore Saved Plots* applies the plots of the loaded setup. *Export CSV…* writes the visible traces (optionally clipped to the x window); *Save PNG…* (2× resolution), *Save SVG…* and *Copy Image* export the current graph. Listings open in a text tab with line numbers, find (Ctrl+F) and jumps to the next error or warning.

**Mouse and keyboard reference**

| Input | Action |
|---|---|
| Wheel | zoom x at the mouse |
| Ctrl+wheel | zoom y |
| Shift+wheel | pan x |
| Left drag | zoom box (x only for a flat box, x and y when taller than 12 px) |
| Middle drag, Shift+left drag | pan |
| Click | select the nearest trace and the strip |
| Alt+click | solo the nearest trace |
| Double-click | fit all data |
| Right-click | graph and trace context menu |
| F, Shift+F or `[`, `]` | fit, previous zoom, next zoom |
| `+` or `=`, `-` | zoom in, zoom out |
| A, B, Esc | cursor A or B at the mouse, clear cursors |
| Z | zoom to cursors A–B |
| X, Y, G, P | log x, log y of the active strip, grid, sample points |
| T | show or hide the Traces panel |
| Del | delete the selected trace |
| F5 | reload |
| Ctrl+O, Ctrl+Shift+O | open file, open directory |
| Ctrl+S | save session |
| Ctrl+Shift+C | copy the graph image |
| Ctrl+Shift+L | switch the light and dark theme |
| Ctrl+W | close the viewer window |

## Command line

```text
python3 hspice.py <netlist.sp> [--restore] [--setup FILE] [--theme dark|light]
                                                                        open the setup window
python3 hspice.py <netlist.sp> --deck [--setup FILE]                    write the decks, print paths and problems
python3 hspice.py <netlist.sp> --run [-j N] [--setup FILE]              write the decks and run them without the GUI
python3 hspice.py --view FILE_OR_DIR [...] [--theme dark|light]         open only the waveform viewer
python3 hspice.py --unchecked                                           list the syntax not confirmed by the reference
python3 hspice.py --selfcheck [--hspice CMD] [--workdir DIR] [-j N] [--mc] [--rf] [--pn] [--keep]
python3 hspice.py --version | --help
```

| Option | Meaning |
|---|---|
| `netlist` | the schematic netlist (`.sp`) |
| `--deck` | write the decks of all runs; print each path (every deck part), then `note:` and `problem:` lines and `PASS: n deck(s) written` or `FAIL: k problem(s) in n deck(s)` (with `for r run(s)` added when a run has several decks) |
| `--run` | write the decks and run them, one job per deck; one line per finished job (`<run>` or `<run> [TRAN #2]`), then `PASS: n/n runs ok` or `FAIL: k of n runs failed` (with the job count added when a run has several decks; a run passes only when all its jobs pass); nothing starts when a deck has a problem |
| `-j`, `--jobs N` | parallel simulator jobs for `--run` (default: the setup's parallel jobs) and `--selfcheck` (default 1); each job takes a licence |
| `--setup FILE` | setup file instead of `<netlist>.hspicetool.json` (GUI, `--deck`, `--run`); the setup window loads it at start |
| `--restore` | setup window only: load the saved setup file at start (without it the window starts with an empty setup); refused with `--deck` and `--run`, which always load the setup file |
| `--view FILE_OR_DIR …` | open the viewer on waveform, measure or Touchstone files, run directories or an `output/` directory |
| `--theme dark\|light` | colour theme of the GUI (default: the last one used) |
| `--unchecked` | print the analyses, options and templates whose syntax is not confirmed by the reference |
| `--selfcheck` and its options | see [Server self-check](#server-self-check) |
| `--version` | print the version |

**Exit codes:** 0 success, 1 problems in the decks or failed runs (self-check: FAIL), 2 usage error, netlist not found, a missing component, or a netlist that is a deck written by HSPICETool (setup window, `--deck` and `--run`; nothing is written).

Without a setup file, `--deck` and `--run` print `note: no setup file …; using defaults`.

**Output into a pipe.** When the reader of a pipe goes away (`python3 hspice.py my_amp.sp --run | head -3`), the rest of the output is discarded without a traceback; the command goes on to its normal end: `--run` lets the simulations finish and exits with its own code, the listing commands with 0. Ctrl-C keeps its behaviour: the runs are stopped (SIGTERM, SIGKILL 5 s later) and the command waits for them.

**Batch examples**

```bash
# check every deck of a setup before a long run
python3 hspice.py my_amp.sp --deck

# run all corners, four simulations at a time, and keep the console output
python3 hspice.py my_amp.sp --run -j 4 2>&1 | tee run.log

# the same netlist with a second setup (for example a Monte Carlo study)
python3 hspice.py my_amp.sp --setup my_amp_mc.hspicetool.json --run -j 8

# look at the results of one run, or of all runs
python3 hspice.py --view output/tt_27C
python3 hspice.py --view output
```

## GMIDTool link

The gm/Id tab drives GMIDTool's `gmid_char.py` on a gm/Id testbench netlist opened in HSPICETool. The testbench follows the GMIDTool contract (GMIDTool README, section *The testbench netlist*): NMOS gate at `vgs`, drain at `vds`, source and bulk at `0`; PMOS gate at `vdd − vgs`, drain at `vdd − vds`, source and bulk at `vdd`; `l = L` on every device under test; for noise runs the first node of the device is the drain. `vgs`, `vds`, `vdd` and the length parameter(s) must be used by the netlist (in a source value, an `l=` value or another parameter value); a `.PARAM` definition of them is optional, because `gmid_char.py` removes any definition of these names and appends its own `.param` line. A testbench exported from a schematic often has none.

**Use.** **Suggest from netlist** fills the parameter names and the MOSFET instances (see *Suggestions* below); set the L list (µm), the vgs and vds sweeps (start stop step, V), vdd, the probes (ID, GM and GDS are required), optional noise settings, parallel runs and the LUT directory; tick corner × temperature pairs (none ticked: all runs). **Characterize** writes, per selected run:

| File | Content |
|---|---|
| `output/gmid/<run>/<stem>_gmid.sp` | testbench copy: title, the run's `.LIB`/`.INCLUDE` lines, design parameters, options, the netlist body with its controls stripped |
| `output/gmid/<run>/gmid_config.txt` | the GMIDTool configuration of that run (absolute paths, `[process] lib` empty, corner and temperature of the run) |
| `output/gmid/<run>/gmid_runs/` | GMIDTool's work directory |

It then runs `gmid_char.py <config>` in the GMIDTool directory, one corner after the other; each starts its own parallel simulator runs. **Open LUTs in gm/Id Explorer** starts `gui_qt/gmid_gui_qt.py <LUT directory>`.

**Suggestions.** The parameter lists offer the netlist's top-level `.PARAM`s, the names the netlist uses (element parameter values, source values, `.SUBCKT` parameter defaults and `.PARAM` values; names local to a subcircuit and the analyses do not count) and the enabled design variables.

| Field | Suggested from |
|---|---|
| L parameter(s) | the `l=` value of each device under test: a bare name (quotes and braces removed), defined or not; in an expression its only name, or its only name that looks like a length (`l`, `len…`, `l_…`, `lch…`); several devices give several names |
| vgs, vds, vdd parameters | name patterns (`vgs`, `vvgs`, `vg`; `vds`, `vvds`, `vd`; `vdd`, `vvdd`, `vsup…`, `supply…`), first among the names a voltage source uses, then among all listed names |
| vdd value and the vgs, vds sweep ranges | the netlist's definition of the vdd parameter, else the design variable, else 0.8 V |
| W and nf of a device | the number on the instance; a parameter name is resolved through the design variables, then the netlist's `.PARAM`s, as in the testbench copy, where a design variable replaces the netlist's definition. A value that cannot be resolved (an expression, an undefined name) leaves the field empty, and **Characterize** stays blocked until it is filled in |

**Checks of the parameter names.** A name that the netlist neither uses nor defines (a `.PARAM`, a design variable or a corner parameter) blocks **Characterize**. A name that is defined but used nowhere gives a note: its sweep would have no effect. A parameter used on a device under test that is neither swept nor defined in the netlist, the design variables or a corner gives a note: the simulator would stop on it.

**LUT names.** GMIDTool names each LUT `<device>_<corner>_<temperature>C.npz` in the LUT directory (default `<netlist dir>/luts`), with characters other than letters, digits and `_` replaced by `_`. The corner is the HSPICETool corner name and the temperature the run temperature, so corner `ss` at −40 °C gives `nch_ss__40C.npz` for device `nch`.

**GMIDTool location:** the path on the tab, else `$GMIDTOOL_HOME`, else `../GMIDTool` beside the HSPICETool directory; the directory must contain `gmid_char.py`. The simulator command must be a single word (a path or a wrapper script), because `gmid_char.py` takes one executable; it does not pass the extra arguments or `-mt`.

## Server self-check

The self-check is the hand-over test on the engineer's HSPICE installation. It simulates the generic RC low pass `examples/rc_check/rc.sp` (ideal source, R = 1 kΩ, C = 1 nF; no PDK, no design data) at two parameter corners (`rnom`: R = 1 kΩ, `r2k`: R = 2 kΩ) and two temperatures (27 °C, 125 °C), with OP, DC, AC, NOISE, TRAN and a TRAN swept over C. Everything HSPICETool reads back is compared with closed-form answers.

```bash
python3 hspice.py --selfcheck                                  # hspice from $PATH, work directory ./hspicetool_selfcheck
python3 hspice.py --selfcheck --hspice /path/to/hspice -j 2    # another command, two runs at a time
python3 hspice.py --selfcheck --mc --rf                        # add the Monte Carlo and the HB/.LIN checks
python3 hspice.py --selfcheck --pn                             # add the phase-noise check (.HBOSC + .PHASENOISE)
```

| Option | Meaning |
|---|---|
| `--hspice COMMAND` | simulator command (default `hspice`); a full path or a wrapper |
| `--workdir DIR` | work directory (default `./hspicetool_selfcheck`); an existing directory is used only when empty or made by an earlier self-check |
| `-j N` | parallel runs (default 1) |
| `--mc` | add the Monte Carlo check: R = `agauss(1k,100,3)`, 30 samples |
| `--rf` | add the HB, `.LIN` and two-port noise-figure checks (HSPICE RF licence); every RF check is SKIP when its run fails |
| `--pn` | add the phase-noise check of a van der Pol LC oscillator, `.HBOSC` + `.PHASENOISE` at 27 °C and 125 °C (HSPICE RF licence); see [Phase-noise case](#phase-noise-case---pn); its checks FAIL, not SKIP, when the run fails |
| `--keep` | keep the waveform and measure files after a PASS (they are always kept after a FAIL) |

Each check prints one line `PASS|FAIL|SKIP <id> <what, with the formula> got <value> expected <value> tol <tol>`; the report ends with `SELFCHECK PASS: n checks` or `SELFCHECK FAIL: k of n checks failed -- look at: <files>`, and is also written to `<workdir>/selfcheck_report.txt`. Exit code 0 PASS, 1 FAIL, 2 when the work directory is refused or the example is missing.

**What PASS means.** The installed HSPICE writes the file layouts the readers assume (the inferences A1, A3 and the documented facts R5, R6 below), the units and conventions match (`vp` in degrees, noise densities one-sided in V/√Hz, with `--rf` HB phasors as peak amplitudes), measure files and listings are read correctly, the run-status rule holds, and the calculator functions used give the closed-form values. With `--rf` it also confirms that the swept `.ac0` of `.LIN noisecalc=1` opens, that NF and NFMIN (in dB or as ratios, `rf.nf.forms` names the form) are referred to T0 = 290 K, and that magnitude and phase of Γopt are written. With `--pn` it confirms that `.HBOSC` and `.PHASENOISE` run, that the oscillation frequency, amplitude and third harmonic of `.hb0` and the single-sideband phase noise of `.pn0` (level, slope, temperature) match the closed forms, and that the viewer's jitter function gives the integrated jitter (see [Phase-noise case](#phase-noise-case---pn)). It does not cover the analyses and file kinds the generic circuits do not produce.

The checks, for every run where applicable (τ = R·C, fc = 1/(2π·R·C), H the low-pass transfer function, T in kelvin):

| Id | Check | Tolerance |
|---|---|---|
| `deck.*` | decks of the main, mc, hb, lin, nf and pn setups written without problems | — |
| `run.<run>` | run status `ok` in both listings `rc.lis` and `rc__p2.lis`: `job concluded`, no error | — |
| `files.<run>` | `rc.sw0 rc.ac0 rc.tr0 rc.ma0 rc.mt0 rc.lis` (deck 1) and `rc__p2.tr0 rc__p2.mt0 rc__p2.lis` (deck 2) present | — |
| `struct.tran_x`, `struct.dc_x` | independent variable `time` (inference A1); `.sw0`: `volts` (observed) or `vin`, the name found is printed | — |
| `struct.swept` | swept `rc__p2.tr0`: 3 tables, each led by its `cval` value (R5) | — |
| `struct.ac_cols` | `v(out)` complex; `vdb(out)`, `vp(out)`, `onoise`, `inoise` one real column each (R6, A3) | — |
| (shown, not checked) | the `struct.tran_x`, `struct.dc_x`, `struct.swept` and `struct.ac_cols` lines and `rf.nf.table` also print the header count fields of the file (C1) | — |
| `struct.noise_names` | `onoise` and `inoise` found by name in `.ac0`; the line also shows whether the header lines have a fixed length and which names were joined across a line break (`inoise(m+ag`) | — |
| `struct.inferred`, `struct.time_repeat` | no "layout inferred" warning; no repeated time value | — |
| `dc.vout`, `dc.ivin` | v(out) = v(in); i(vin) = 0 | 1 µV; 1 nA |
| `ac.mag`, `ac.phase` | \|v(out)\| = 1/√(1+(f/fc)²); phase = −atan(f/fc) | rel 1e-3; 0.1° |
| `ac.vdb`, `ac.vp` | `vdb` = 20·log10\|v(out)\|; `vp` = phase in degrees | 1e-3 dB; 0.01° |
| `ac.bw` | `bw(v(out))` = fc·√((1+(f0/fc)²)·10^(3/10) − 1), f0 = 1 kHz | rel 0.2 % |
| `noise.onoise`, `noise.inoise` | onoise(1 kHz) = √(4kTR)·\|H\|; inoise = √(4kTR) | rel 1 % |
| `noise.rms` | `rmsnoise(onoise, 1k, 100meg)` = √(4kTR·fc·(atan(f2/fc) − atan(f1/fc))) | rel 1 % |
| `noise.temp` | onoise ratio 125 °C / 27 °C = √(T2/T1) | rel 0.5 % |
| `tran.wave` | exact response to the 1 ns ramp: 1 − (τ/tr)·(e^(tr/τ) − 1)·e^(−t/τ); on FAIL the number of time points and the largest time step are printed | 2 mV |
| `tran.risetime` | `risetime(v(out))` = τ·ln((1 − 0.1·v_end)/(1 − 0.9·v_end)) | rel 1 % |
| `sweep.risetime`, `sweep.meas` | per C member: wavemath rise time of `rc__p2.tr0` and `rc__p2.mt0` rows = R·C·ln 9 | rel 1 % |
| `meas.trise`, `meas.vfinal` | τ·ln 9; v(out) at 9 µs from the formula of `tran.wave` | rel 1 %; 2 mV |
| `meas.f3db`, `meas.gdc` | fc·√(10^(3.0103/10) − 1); −10·log10(1+(1 kHz/fc)²) | rel 0.2 %; 1e-3 dB |
| `meas.vfail`, `meas.temper` | an impossible `WHEN` is reported as failed (`rc.mt0`); `temper` = run temperature in `rc.mt0`, `rc__p2.mt0`, `rc.ma0` | —; 1e-6 |
| `corners.table` | 4 runs × 5 measures in the corner table | — |
| `mc.*` (`--mc`) | 30 tables and 30 rows; table k belongs to row k; mean trise = R·C·ln 9 | rel 1 %; rel 3 % |
| `rf.hb.*` (`--rf`) | `.hb0` opens, x = `HERTZ`; \|v(in)\| at 200 kHz = 1 V (peak); \|v(out)\| and phase as `ac.*` | rel 1e-3; 0.1° |
| `rf.lin.*` (`--rf`) | Touchstone file listed; \|S21\| = \|2·Z0/(2·Z0 + R + jωC·Z0·(Z0 + R))\| | rel 1e-3 |
| `rf.nf.run`, `rf.nf.table` (`--rf`) | `nf_lin.sp` (series `rser`, shunt 200 Ω, 50 Ω ports), `.AC POI 1 1MEG SWEEP rser 10 100 10` with `.LIN noisecalc=1`: listing ok; `.ac0` swept over `rser`, one point per member; the line shows the header names and count fields found, also on FAIL | — |
| `rf.nf.forms` (`--rf`) | stored name(s) and type class of nfmin, nf, rn, gamma_opt, g_as, k_stability_factor; PASS when all six are found and no type word is unknown (observed: `gamma_op(mag` and `gamma_op(phase`) | — |
| `rf.nf.nf` (`--rf`) | nf = 1 + (L − 1)·T/T0, L = 1/Ga for a 50 Ω source, T = 300.15 K, T0 = 290 K, read as a ratio from either form (the line names the form and gives ratio and dB); a plain `nf` holding the dB value or a match with T0 = T is reported as a finding | rel 0.5 % |
| `rf.nf.nfmin` (`--rf`) | nfmin ≤ nf at every point; nfmin = numerical minimum over Zs of 1 + (1/Ga(Zs) − 1)·T/T0 (ratio and dB shown) | rel 1 % |
| `rf.nf.rn_gopt` (`--rf`) | nf = nfmin + 4·rn·\|Γopt\|²/\|1 + Γopt\|², rn = RN/50 (NF at Γs = 0), with the complex Γopt; FAIL naming the stored signal when only \|Γopt\| is in the file | rel 1 % |
| `rf.nf.gopt` (`--rf`) | Γopt = (Zopt − Z0)/(Zopt + Z0), Z0 = 50 Ω, Zopt from the numerical minimum of the noise factor; with only \|Γopt\| stored the magnitude is compared and the check FAILs because the phase is not in the file | abs 2e-3 |

**Two decks per main run.** The main case has two `.TRAN` (the second swept over `cval`), so each of its 4 runs is written as `rc.sp` (OP, DC, AC, NOISE, the first `.TRAN`) and `rc__p2.sp` (the swept `.TRAN`): 8 simulator jobs, `hspice -i rc.sp -o rc` and `hspice -i rc__p2.sp -o rc__p2` in each run directory; the report header names both commands, and every check names the file it reads. The `--mc`, `--rf` and `--pn` setups repeat no analysis type and keep one deck per run.

The transient cases (main and `--mc`) set `.OPTION DELMAX=10n` (maximum internal time step; HSPICE command reference E-2010.12, *version-dependent*; honoured by the installed version, see the second server run), so that `tran.wave` and the rise-time checks measure the tool and not the integration error of a coarse step. A file that cannot be read is explained once, under the first check that needs it; later checks name that check. When a result file is missing, the `files.<run>` line also lists the reader's warning about missing measure files, the rows and column names of every measure file present and how often each measure name is echoed in the listing (names and counts only).

**What to report back:** the final `SELFCHECK` line and every `FAIL` line with its indented explanation; after a `--pn` run also the `pn.hb.open`, `pn.open` and `pn.files.*` lines, which show the file names, header names and count fields even on PASS. These lines contain only the generic RC, resistive two-port and LC oscillator circuits and their numbers, no PDK data.

**First server run (2026-12-12, HSPICE 2020 or newer, main case only; `--mc` and `--rf` not run).** 64 of 98 checks failed. Observed: (1) `.tr0` has the independent variable `TIME`, and the swept `.tr1` holds 3 tables, each led by its sweep value; both were read correctly. (2) `.sw0` names its independent variable `VOLTS`, not the swept source `vin` (`VOLTS v(in v(out i(vin`, 11 rows × 4 columns); the reader insisted on `vin`, fell back to inference and refused the file ("several layouts fit"). (3) In `.ac0` a header line break falls inside the name `inoise(mag` (`... onoise(mag inoise(m ag`); the reader took `ag` as one more signal and every AC and noise value was read from the wrong column. (4) `tran.wave` failed on accuracy only for τ = 1 µs (752.99 mV against 749.76 mV at 1.39 µs, 34 time points in 10 µs): the trapezoidal error of the simulator's own step, not a reader error. (5) `.mt0`, the measure file of the first (unswept) `.TRAN`, is missing in all four runs; `.mt1` and `.ma0` were read correctly. Why `.mt0` is missing is not known. Changed after that run: the first name of the header is the x column whatever it is called (`VOLTS`, unit V), with a ranking when several sweep counts fit; header names cut by a line break are joined; `struct.dc_x` accepts `volts`; the new `struct.noise_names`; `.OPTION DELMAX=10n`; the diagnostics for a missing measure file. Still unobserved: the AC column widths and the noise values read with the joined header, the `.mt0` of the first `.TRAN`, whether DELMAX is honoured, the Monte Carlo and RF parts. Changed after that, on the engineer's decision: a repeated analysis type is written into a deck of its own and run as a job of its own (see *Repeated analyses* under [The netlist](#the-netlist)), so the swept `.TRAN` of the self-check now runs as `rc__p2.sp` and its results are `rc__p2.tr0` and `rc__p2.mt0`; whether every deck then writes its `.mt0` is still to be observed on the server.

**Second server run (2026-12-13, same installation; engineer's report).** Main case: 99 checks, 0 failed, 2 skipped. With `--rf`: 116 checks, 4 failed, 1 skipped (`--mc` not run); the HB and `.LIN` S-parameter checks pass. All four failures are `rf.nf.*` (`table`, `nf`, `nfmin`, `rn_gopt`) with one cause: `nf_lin.ac0` was "not readable: several layouts fit". Confirmed by this run: header lines of fixed length 80 with `inoise(m` + `ag` joined; the AC and noise values; one `.TRAN` per job writes `rc.mt0` and `rc__p2.mt0`; DELMAX is honoured (`tran.wave` worst error 0.19 mV at 1009 time points); `.hb0` has the independent variable `HERTZ`; the Touchstone file `rc_lin.s2p`. New observation O4 (the `.ac0` of the noise-figure case): the header names are `HERTZ nfmin(db nf(db rn(mag gamma_op(mag g_as(mag s21(db s11(db s22(db k_stabil(mag rser`, every signal is one real column, NF and NFMIN are in dB and `gamma_op(mag` is \|Γopt\| only; the reader gave two columns to `gamma_op(mag` and `k_stabil(mag`. Changed after that run: the reader rule for typed `.LIN` names, the lookup aliases, `linparams.py` for the meaning, the probes `gamma_opt(m) gamma_opt(p)`, the checks `rf.nf.forms` and `rf.nf.gopt`, and the header count fields as a layout preference (C1–C3). The next `--rf` run is expected to report 118 checks; `rf.nf.forms` then shows the name written for the phase.

**Third server run (2026-12-13, same installation, `--selfcheck --rf`; engineer's report).** 118 checks, 0 failed, 1 skipped (`--mc` not run). Observed (O5): the typed probes `gamma_opt(m) gamma_opt(p)` are accepted and written `gamma_op(mag` and `gamma_op(phase`, the phase in degrees (the complex Γopt check passes at a point where the phase is 180°). Observed (O6), the first three header count fields and the names: `rc.tr0` and `rc.sw0` `0004 0000 0000` (4 names); the swept `rc__p2.tr0` `0004 0000 0001` (5 names, the sweep name last); `rc.ac0` `0002 0004 0000` (`HERTZ v(out vdb(out vp(out onoise(mag inoise(mag`; `v(out` complex, the other four real); `nf_lin.ac0` `0001 0010 0001` (12 names, all 10 signals real). So the first field counts the independent variable and the plain node voltages and currents, the second the typed and scalar outputs, and in a frequency-domain file the first group is complex and the second real: columns per row = 1 + 2·(first − 1) + second. This meaning of the two groups rests on two `.ac0` files; the counts of `.hb0` and `.pn0` are not observed. Changed after that run: the count-based column widths as a fallback (C4 below), the per-signal rule in the `rf.hb.open`, `pn.hb.open` and `pn.open` lines, and the typed Γopt probes are no longer listed by `--unchecked`.

**Fourth server run (2026-12-13, same installation, `--selfcheck --pn`; engineer's report).** 119 checks, 8 failed, 2 skipped; all 8 failures have one cause. Both phase-noise runs end with status ok, 0 errors, 0 warnings: `.HBOSC TONE=… NHARMS=… PROBENODE=… FSPTS=…`, `.PHASENOISE v(out) DEC 20 1k 100k method=0 carrierindex=1`, `.PROBE HB v(out)` with `.HBOSC`, `.PROBE PHASENOISE phnoise` and the `cur=` source in HB are accepted, and HB converges on the ideal circuit. `pn.fosc` (1.591301 MHz at both temperatures, 8.18e-4 above the TONE guess, so the solver moved off it), `pn.amp` (1 V: peak phasors) and `pn.h3` (0.00625) pass. Observed (O7): the files are `osc_pn.console.log osc_pn.hb0 osc_pn.lis osc_pn.pn0 osc_pn.sp`; `osc_pn.hb0` holds `HERTZ v(out) n0 f0` (`v(out)` complex, `n0` and `f0` real) with count fields `0004 0000 0000`, so the `.hb0` counts all its names in the first field and the complex/real reading of the groups (O6) does not describe it; `osc_pn.pn0` holds `HERTZ nlp_l(f)` with count fields `0001 0001 0000`, 41 offsets from 1 kHz to 100 kHz. There is no signal called `phnoise`: the phase noise of method 0 (NLP) is written as `nlp_l(f)`, so `pn.open` failed with "phnoise NOT FOUND" and `pn.level`, `pn.slope`, `pn.temp` and `pn.jitter` with "phnoise missing". The engineer's description of the 27 °C `.pn0`: header lines of 80 characters; the member count `0` glued to `carrier_mag:1.000020e+00`; 13-character numbers, 6 per line, lower-case exponent, x as `1.0000000e+03` and y as `-1.327974e+02`; the end marker `1.0000000e+30` alone on the last line. The orchestrator compared those values with the closed form (not a self-check run): `nlp_l(f)` is single-sideband L(f) in dBc/Hz, +0.0023 dB at 1 kHz, +0.0024 dB at 10 kHz, +0.0063 dB at 100 kHz, slope −19.9989 dB/decade, integrated jitter 1 kHz … 100 kHz 1.0198 ps against 1.0196 ps. Changed after that run: a request for `phnoise` finds the one stored `<method>_l(f)` signal (reader, calculator, viewer, self-check); `nlp_l(f)` is one real column with unit dBc/Hz by name; the count rule keeps `n<k>` `f<k>` real; the header's `carrier_mag` is kept and shown by `pn.open`; `.HBOSC`, `.PHASENOISE` and the `cur=` source leave the `--unchecked` list.

**Fifth server run (2026-12-13, same installation, `--selfcheck --pn`; engineer's report).** 119 checks, 0 failed, 2 skipped. `pn.open` finds `phnoise -> 'nlp_l(f)'` by name with unit dBc/Hz and shows the header `carrier_mag` 1.00002. `pn.level`: worst point −172.793 dBc/Hz against −172.800 at 100 kHz and 27 °C, −171.566 against −171.573 at 125 °C. `pn.slope`: −19.999 dB/decade in both runs. `pn.temp`: 1.2270 dB against 1.2271 dB. `pn.jitter`: 1.0198 ps against 1.0196 ps at 27 °C, 1.1746 ps against 1.1743 ps at 125 °C. The phase-noise case is confirmed from the deck to the viewer's jitter function.

**Sixth server run (2026-12-13, same installation, `--selfcheck --mc`; engineer's report).** 105 checks, 0 failed, 2 skipped; the Monte Carlo part passed on its first run. `mc.run`: 30 × job concluded, 0 errors. `mc.tables`: 30 tables in the `.tr0`, sweep name `MONTE_CARLO`, values 1 … 30. `mc.rows`: 30 rows in the `.mt0`, columns `index trise temper alter#`. `mc.order`: table k belongs to row k (sample 11: 2.3994 µs from the waveform, 2.4004 µs from the measure). `mc.mean`: 2.2061 µs against 2.1972 µs.

With the fake simulator of the tests the self-check runs end to end and ends in FAIL, because the stub writes listings but no waveform or measure files. The command runs in each run directory, so the stub is given with its absolute path (quoted, for paths with blanks):

```bash
python3 hspice.py --selfcheck --hspice "python3 '$PWD/tests/fake_hspice.py'" --workdir /tmp/selfcheck_fake
# ... SELFCHECK FAIL: 94 of 99 checks failed, 3 skipped -- look at (paths inside the work directory): ...
python3 hspice.py --selfcheck --hspice "python3 '$PWD/tests/fake_hspice.py'" --workdir /tmp/selfcheck_fake --mc --rf
# ... SELFCHECK FAIL: 111 of 124 checks failed, 1 skipped -- look at (paths inside the work directory): ...
python3 hspice.py --selfcheck --hspice "python3 '$PWD/tests/fake_hspice.py'" --workdir /tmp/selfcheck_fake --mc --rf --pn
# ... SELFCHECK FAIL: 128 of 144 checks failed -- look at (paths inside the work directory): ...
```

### Phase-noise case (`--pn`)

**Two server runs (fourth and fifth run, 2026-12-13); the case passes on the fifth.** The fourth showed that HSPICE accepts the deck (`.HBOSC`, `.PHASENOISE` with method 0, the `cur=` source in HB), that HB converges, and that `.hb0` gives the expected frequency, amplitude and third harmonic. It also showed that the phase noise is written as `nlp_l(f)`, not `phnoise`; the reader now finds it when `phnoise` is asked for (see the fourth run above). The values of `nlp_l(f)` agree with the single-sideband closed form within 0.007 dB in the orchestrator's check of the engineer's file, and the `pn.level`, `pn.slope`, `pn.temp` and `pn.jitter` lines confirm it on the fifth run at both temperatures. Every line names the files, header names, count fields and first values it found, also on FAIL; the checks FAIL rather than SKIP when the run fails.

```bash
python3 hspice.py --selfcheck --pn                             # main case plus phase noise: 8 + 2 simulator jobs
```

**Circuit.** `examples/rc_check/osc_pn.sp`, a van der Pol LC oscillator of ideal elements (copied into `<workdir>/pn/` like the other self-check netlists):

```spice
.param lval=10u cval=1n rval=2k gneg=1m gcub=0.6666667m
l1 out 0 lval
c1 out 0 cval
r1 out 0 rval
g1 out 0 cur='-gneg*v(out)+gcub*v(out)*v(out)*v(out)'
```

The G element carries the current −gneg·v + gcub·v³ from `out` to ground: a negative conductance with cubic limiting, without noise. The only noise source is `r1`. The `cur=` form follows the examples of the HSPICE simulation and analysis guide (`g1 1 2 cur='v(1,2)*0.001'`, editions 2008–2010, *version-dependent*); it is listed by `--unchecked`.

**Setup** (built through the tool's own `HBOSC` and `PHASENOISE` entries, one corner `rnom`, two runs at 27 °C and 125 °C, one deck per run):

```spice
.HBOSC TONE=1.59MEG NHARMS=7 PROBENODE=out,0,1 FSPTS=20,1.4MEG,1.8MEG
.PHASENOISE v(out) DEC 20 1k 100k method=0 carrierindex=1
.PROBE HB v(out)
.PROBE PHASENOISE phnoise
```

**Closed forms** (`selfcheck.py`: `vdp_eps`, `vdp_fosc`, `vdp_amplitude`, `vdp_h3_ratio`, `pn_level`, `pn_jitter`; the derivations are in their docstrings):

| Quantity | Closed form | Value |
|---|---|---|
| Net negative conductance, nonlinearity | gn = gneg − 1/R; ε = gn·√(L/C); normalised equation x'' − ε·(1 − x²)·x' + x = 0 | gn = 0.5 mS, ε = 0.05 |
| Oscillation frequency | f0·(1 − ε²/16), f0 = 1/(2π·√(L·C)) | f0 = 1.59155 MHz, fosc = 1.59130 MHz |
| Fundamental amplitude (peak) | V0 = 2·√(gn/(3·gcub)) | 1.0000 V |
| Third harmonic | \|V3\|/\|V1\| = ε/8 (first order in ε) | 0.00625 |
| Phase noise (single sideband) | L(df) = k·T/(R·C²·V0²·(2π·df)²) | −152.80 dBc/Hz at 10 kHz, 27 °C; −20 dB/decade |
| Temperature | L(125 °C) − L(27 °C) = 10·log10(398.15/300.15) | 1.227 dB |
| Integrated jitter, f1 … f2 | φrms = √(2·K·(1/f1 − 1/f2)) rad, K = k·T/(R·C²·V0²·4π²); σt = φrms/(2π·fosc) | 1.02 ps from 1 kHz to 100 kHz at 27 °C |

**Validity.** Small ε (0.05 here; the frequency and amplitude corrections are O(ε²)); offsets far above the Lorentzian linewidth (full width 2π·K, about 3e-7 Hz) and well below the carrier (100 kHz against 1.59 MHz); phase noise alone (`method=0`, no amplitude noise); the G element noiseless. The tests confirm fosc, V0 and \|V3\|/\|V1\| against an RK4 integration of the circuit equations (rel 1e-6, 1e-3 and 2 %) and L(df) against the impulse-sensitivity form of the same result.

| Id | Check | Tolerance |
|---|---|---|
| `deck.pn` | decks written without problems (2 decks: `.HBOSC` and `.PHASENOISE` in one deck per run) | — |
| `pn.run.<run>` | listing `osc_pn.lis`: `job concluded`, no error; on FAIL the first error line | — |
| `pn.files.<run>` | `osc_pn.hb0`, `osc_pn.pn0`, `osc_pn.lis` present; the line lists every file of the run directory that starts with `osc_pn`, so that another suffix (`.printpn0`, `.snpn0` …) is seen | — |
| `pn.hb.open` | `.hb0` opens: independent variable, points, signals (complex or real), header count fields | — |
| `pn.fosc.<run>` | first non-zero frequency of `.hb0` = f0·(1 − ε²/16); the line also gives the deviation from the TONE guess | rel 2e-3 |
| `pn.amp.<run>` | \|v(out)\| at the fundamental = V0 (peak phasor); RMS or half-amplitude storage is named on FAIL | rel 1 % |
| `pn.h3.<run>` | \|V3\|/\|V1\| = ε/8 | rel 10 % |
| `pn.open` | `.pn0` opens and the reader's lookup of `phnoise` finds the phase noise: `nlp_l(f)` as written for method 0 (observed), another `<method>_l(f)` (assumed for methods 1 and 2; with several stored the lookup refuses and the line names them), or `phnoise` itself (also typed or cut, such as `phnoise(db`); the line names the stored spelling, x name and unit, points, per-signal width rule, units, header count fields, names joined across header line breaks and the header's `carrier_mag` | — |
| `pn.level.<run>` | L(df) at every offset (the worst point is shown); findings on FAIL: values = closed form + 3.01 dB (double-sideband S_φ written instead of L), linear ratios instead of dB, a match with the simulated amplitude of `.hb0` instead of V0, a match at the other temperature, an x axis that is not the offset frequency | abs 0.5 dB |
| `pn.slope.<run>` | least-squares slope of L against log10(df) = −20 dB/decade | abs 0.2 dB/decade |
| `pn.temp` | L(10 kHz) at 125 °C − L(10 kHz) at 27 °C = 1.227 dB | abs 0.1 dB |
| `pn.jitter.<run>` | the viewer's integrated-jitter function (`compute.jitter_expression` evaluated by `compute.evaluate_measure`, the code path of *Integrated Jitter Between Cursors*) from 1 kHz to 100 kHz with the simulated fosc = the closed form; on FAIL also the same function on the exact curve at the file's offsets | rel 2 % |

`psd2rms` interpolates as a power law between points, which is exact for a 1/df² curve: on the exact curve at DEC 20 the function's integration error is about 2e-16 (rounding), so 20 points per decade are kept. The fake simulator writes listings only, so with `--pn` it gives `pn.run.*` PASS and the other `pn.*` checks FAIL with `file missing`.

## Verification status and limitations

**Tested on synthetic data; six self-check runs against HSPICE.** All 504 unit tests use synthetic netlists, synthetic result files written by `hspicetool/results/synth.py`, and `tests/fake_hspice.py` as the simulator. The only observations on a real HSPICE are those of the [server self-check](#server-self-check) runs of 2026-12-12 (HSPICE 2020 or newer, main case only) and 2026-12-13 (five runs: main case and `--rf`, `--rf`, `--pn` twice, `--mc`), as the engineer reported them:

| Observed | Consequence |
|---|---|
| `.tr0`: independent variable `TIME`; swept `.tr1`: one table per sweep value, led by its value | A1 and R5 confirmed |
| `.sw0` of `.DC vin`: independent variable `VOLTS` | the reader takes the first header name as x whatever its name (B1), unit V; the deck's sweep variable is kept with the table |
| `.ac0`: a header line break inside `inoise(mag` | header names cut by a line break are joined (H1–H3 below) |
| `tran.wave` off by 3.2 mV with 34 time points in 10 µs (τ = 1 µs) | `.OPTION DELMAX=10n` in the self-check (version-dependent) |
| no `.mt0` for the first `.TRAN` (cause unknown) | warning and self-check diagnostics; then a repeated analysis type goes into a deck and a job of its own (`<stem>__p2.sp`), so every job holds one `.TRAN` |
| second run: header lines of fixed length 80, `inoise(m` + `ag` joined; AC and noise values as expected | H1–H3 and the AC/noise column widths confirmed |
| second run: `rc.mt0` and `rc__p2.mt0` written, one `.TRAN` per job | the split into one job per repeated analysis confirmed |
| second run: `tran.wave` worst error 0.19 mV at 1009 time points | DELMAX honoured |
| second run: `.hb0` independent variable `HERTZ`; Touchstone `rc_lin.s2p` read | A8 for `.hb#` and the `.LIN` Touchstone output confirmed |
| second run, O4: `.ac0` of `.LIN noisecalc=1` with names `nfmin(db nf(db rn(mag gamma_op(mag g_as(mag s21(db s11(db s22(db k_stabil(mag`, base names cut to 8 characters, one real column each, NF and NFMIN in dB, `gamma_op(mag` = \|Γopt\| only | reader rule for typed `.LIN` names (A3), aliases (N5), `linparams.py` for the meaning, probes `gamma_opt(m) gamma_opt(p)`, checks `rf.nf.forms` and `rf.nf.gopt` |
| O4, header layout (engineer's description of that file): the first line starts with six 4-digit fields without separators, `0001 0009 0001 0000 0000 2001`, followed directly by the title; then title, date and copyright, the number of sweep members (10), 10 integer type codes (HERTZ and one per signal, none for the sweep name), the 11 names, `$&%#`; 13-character numbers, 6 per line | count fields read as (1) x and plain signals, (2) typed/scalar outputs, (3) sweeps, 0, 0, post version (C1–C3, meaning from O6): a preference among fitting layouts |
| third run, O5: `gamma_opt(m) gamma_opt(p)` accepted, written `gamma_op(mag` and `gamma_op(phase`, the phase in degrees | the typed Γopt probes leave the `--unchecked` list; `rf.nf.gopt` passes with the complex Γopt |
| third run, O6: count fields `0004 0000 0000` (`rc.tr0`, `rc.sw0`), `0004 0000 0001` (`rc__p2.tr0`), `0002 0004 0000` (`rc.ac0`, `v(out` complex, four real), `0001 0010 0001` (`nf_lin.ac0`, all real) | first field = x + plain node signals (complex in frequency-domain files), second = typed/scalar outputs (real); column widths from the counts are a fallback when the name rule does not fit (C4); the complex/real meaning rests on two `.ac0` files |
| fourth run, O7: `.HBOSC` + `.PHASENOISE` (method 0) with the `cur=` source accepted and converged; `.hb0` `HERTZ v(out) n0 f0`, counts `0004 0000 0000` (all names in field 1, `n0` `f0` real); `.pn0` `HERTZ nlp_l(f)`, counts `0001 0001 0000`, member count glued to `carrier_mag:…`, numbers `1.0000000e+03` / `-1.327974e+02`; no signal `phnoise` | `phnoise` finds the one `<method>_l(f)` signal (pattern beyond `nlp_l(f)` assumed); `nlp_l(f)` one real column in dBc/Hz; C4 keeps `n<k>` `f<k>` real; `carrier_mag` kept; values single-sideband L (orchestrator's check of the engineer's file, within 0.007 dB) |
| fifth run: all `pn.*` lines pass at 27 °C and 125 °C (level within 0.007 dB, slope −19.999 dB/decade, temperature step 1.2270 dB, jitter within 0.03 %) | `nlp_l(f)` is single-sideband L(f) in dBc/Hz, confirmed by a self-check run; the viewer's integrated jitter is confirmed on HSPICE data |
| sixth run: Monte Carlo `.tr0` with 30 tables under the sweep name `MONTE_CARLO` (values 1 … 30), `.mt0` with 30 rows and the column `index`; table k = row k | the Monte Carlo reading (tables, rows and their order) confirmed |
| 2026-12-14, O8 (engineer's description of a `.snf0`, POST_VERSION 9601): `.SNOSC` with SNFD voltage and frequency probes, names `HERTZ par(hertz) v(<node>) n0 f0`, five count fields `0005 0000 0000 0000 9601`, 11-character numbers, `par(hertz)` a complex pair (0 in every row), one table of 88 rows | the reader read the five count fields as no count fields and refused the file ("no layout fits"); now the five-field form is read (C1) and the count rule gives the widths (C4); the viewer shows the table as *SN spectrum* |

Still unobserved: the names written for `.PHASENOISE` methods 1 and 2 and for element contributions `phnoise(element)`; `.printpn0` (the deck has no `.PRINT`); positive values, three-digit exponents and sweeps in the number format of the `.pn0`; `.SN` without an oscillator, multi-tone `.snf#` files and the layout of a swept `.snf#` in detail (one is read on the server, engineer's report); whether `.MEASURE PHASENOISE` accepts `phnoise` as the signal name; what `.MEASURE AC` returns for NFMIN (dB or ratio); the header count fields of files other than `.tr0`, `.sw0`, `.ac0`, `.hb0` and `.pn0`; and every other statement in this guide about HSPICE behaviour.

| Area | Test modules | Tests |
|---|---|---|
| Netlist, setup, analyses, decks, units | `test_netlist`, `test_setup`, `test_analyses`, `test_deck`, `test_units` | 97 |
| Runner, command line, self-check evaluation | `test_runner`, `test_cli`, `test_selfcheck` | 73 |
| Result readers | `test_postfile`, `test_measfile`, `test_lisfile`, `test_touchstone`, `test_dataset`, `test_collect`, `test_linparams` | 110 |
| Calculator | `test_wavemath` | 53 |
| Setup window and theme | `test_gui_setup`, `test_theme` | 48 |
| Waveform viewer | `test_viewer_model`, `test_viewer_gui` | 100 |
| gm/Id link | `test_gmidlink` | 13 |
| Self-check schematics | `test_schematics` | 7 |
| Reference check | `test_check_refs` | 3 |

**Waveform reader.** Only ASCII post files are read (`.OPTION POST=2`, the default of the tool). The reader is built on the file layout handled by `read_sw0` in `GMIDTool/gmid_char.py`, which is in use on real HSPICE output (header terminated by `$&%#`, numbers with 2- or 3-digit exponents and touching fields, tables ended by a value above 1e29, outer sweep values at the start of each table, complex AC signals in two columns). The following are the reader's own inferences, to be confirmed on a real run:

| Id | Inference |
|---|---|
| A1 | the transient independent variable is named `time` (observed on the first server run) |
| A2 | the signal names start after the last integer-looking token of the header |
| A3 | typed and scalar quantities (`vdb(`, `vp(`, `vm(` …, `par(`, `nf`, `phnoise`, `nlp_l(f)` (O7), `jitter`, harmonic index columns `n<k>`/`f<k>`) take one column in frequency-domain files; a scalar or `.LIN` base written in full or cut to 8 characters with a type word (`gamma_op(mag`, `k_stabil(mag`, observed) is one real column; an unknown type word gives a warning; a plain complex `.LIN` name (`gamma_opt`) and other bases (`v(mag`, a node called mag) keep two columns |
| A4 | the outer-sweep names are the last header tokens; a `sweep` token before them is a keyword |
| A5 | units come from the signal names only (`volts` gives V); the x unit of a `.DC` table whose x name is not the deck's sweep variable comes from that variable in the deck |
| A6 | fixed-width conversion is used when all numbers of a chunk have the same length, otherwise a tokenizer |
| A7 | a nested DC sweep written as one flat table is split into equal monotonic segments (outer values not in the file) |
| A8 | every HSPICE RF waveform file has the `.tr#` layout, with plain `v(`, `i(`, `p(` complex in frequency-domain files; HB and envelope spectra need not be sorted in frequency |
| A9 | `.LIN noisecalc=1` outputs probed with `.PROBE AC` are written to the `.ac#` file (observed, O4); both the form of the 2008 guide (plain names, power ratios, complex GAMMA_OPT) and the observed form (`nfmin(db` … `gamma_op(mag`) are read, and `linparams.py` gives their canonical values |
| N5 | a typed name is also found by its full spellings (`gamma_op(mag` as `gamma_opt(m)` or `gamma_opt(mag)`); a plain request finds it only when it is the one stored form of its base |
| C1–C3 | a header starting with 24 digits holds six 4-digit count fields (independent, probes, sweeps, 0, 0, post version; meaning inferred from one file); a header whose fifth 4-digit field is 9601 or 9007 holds five (independent, probes, sweeps, 0, post version; 9601 observed, O8); when independent + probes + sweeps equals the number of header names, the third field picks among several fitting layouts; a disagreeing deck hint is kept with a warning; column widths are never taken from the counts |

**Header names and layout choice** (`hspicetool/results/postfile.py`, H1–H4 and B1–B3). The header is split into tokens in two ways: on every blank and line break as before, and with a line break removed where it cuts a name (non-blank characters on both sides). A header whose lines (all but the last) have one length is treated as fixed-length lines and is tried joined first; any other header is tried split first. The first way for which a layout fits is used; a warning names the tokens when it is not the first one tried. A terminator `$&%#` cut by a line break is accepted. The x column is the first name after the integer codes, with the sweep count from the deck; when several sweep counts fit, a strictly monotonic x wins, then (one table only) 0 sweep values. The real layout of the header before the names is not known.

When nothing fits there, the layout is inferred from the data and a "layout inferred" warning names the choice. A swept `.ac#` with one frequency point per member (the bias sweep of the noise-figure entry) fits several sweep counts: inside its run directory the deck gives the count; opened alone, the header count fields decide when present (C3), otherwise the reader refuses the file.

**Column widths from the header count fields (C4).** In a frequency-domain file the widths come from the names (plain `v(`/`i(` complex, typed and scalar outputs real). Only when that rule gives no fitting layout, and the count fields sum to the number of header names, are the widths taken from the counts: the signals of the first field (after x) complex, those of the second field real (O6), except the harmonic-index and tone-frequency columns `n<k>` `f<k>`, which stay one real column: the `.hb0` and the `.snf0` count all their names in the first field, `n0` and `f0` included (O7, O8). The `.snf0` with the frequency probe needs this rule: its `par(hertz)` is a complex pair, while the name rule gives `par(` one real column. The table records the rule used (`info['width_rule']`, per signal in `info['widths']`) and a warning names the signals whose width differs from the name rule; when both rules fit and disagree, the name rule is kept with a warning. Time-domain files are not affected.

**Two-port noise figure (`LINNF`).** The names, the column layout and the dB unit of NF and NFMIN in the `.ac0` are observed (O4); the meaning of every column agrees with the self-check's closed forms at rser = 10 Ω to 6 digits. The reading of both forms, the display and the self-check case are tested on synthetic data. The typed probes `gamma_opt(m) gamma_opt(p)` and the phase name `gamma_op(phase` (degrees) are observed (O5). Not yet confirmed on the server: the value `.MEASURE AC` returns for NFMIN.

**Syntax not confirmed.** The analysis syntax comes from HSPICE manuals of 2008 and 2010, while the target is HSPICE 2020 or later. The registry marks what the manuals did not confirm; `python3 hspice.py --unchecked` prints the list (generated below from the same registry):

<!-- generated by docs/make_tables.py: unchecked -->
- .TRANNOISE (Transient noise): the SWEEP MONTE form is taken from one cmdref example (p.320)
- .SN (Shooting Newton): .MEASURE SN/SNFD appears only in an example
- .SNOSC (Shooting Newton oscillator): SWEEP clause assumed to follow the .SN form 'SWEEP parameter_sweep' (manual example .SN tres=10p period=2n SWEEP phase POI 5 0.0 22.5 45.0 67.5 90.0); no .SNOSC example
- .SNAC (SN AC): output keyword: the syntax prints '.PRINT/.PROBE SN', the example uses '.print snac'; '.MEASURE SNAC' appears only in that example; probes default to SN, SNAC is accepted
- .SNFT (SN Fourier transform): the need for an enabled .SN/.SNOSC is inferred, not stated
- .ENVFFT (Envelope FFT): the need for an enabled .ENV/.ENVOSC is inferred, not stated
- .PROBE DC template lv9(m1) (MOSFET vth (LV9)): unchecked: from general knowledge, not in the reference
- .PROBE DC template lv10(m1) (MOSFET vdsat (LV10)): unchecked: from general knowledge, not in the reference
- .PROBE DC template gm(m1) (MOSFET named quantity): unchecked: from general knowledge, not in the reference
- .PROBE HB template par('10.\*LOG(P(rload)[1,0]/1.e-3)') (Power in dBm): unchecked: par() with indexed RF variables in .PROBE is not shown
- .PROBE HBLSP template nfmin gamma_opt(m) gamma_opt(p) rn (Two-port noise): unchecked: typed forms (M) (P) of GAMMA_OPT taken from the 2008 .LIN guide
- .PROBE SNFD template hertz[1] (Oscillation frequency): unchecked: whether hertz[1] gives a useful column on the installed version
- .MEASURE AC template WHEN vdb(out)='gain_db-3' FALL=1 (-3 dB bandwidth): unchecked: a measure result inside the WHEN value expression is not stated in the reference
- .MEASURE AC template FIND nfmin AT=2.4g (NFmin at a frequency): unchecked: NFMIN in .MEASURE AC is not shown in the reference, only in .PRINT/.PROBE AC
- .MEASURE AC template MIN nfmin (Minimum of NFmin over the sweep axis): unchecked: NFMIN in .MEASURE AC is not shown in the reference, only in .PRINT/.PROBE AC
- .MEASURE ENV template FIND v(out)[1] AT=1u (Harmonic envelope value): unchecked: the independent variable is described as 'the first tone'
- .MEASURE SN template find v(lo) at=0.5n (Value at a time): unchecked: no syntax section
- .MEASURE SNAC template find v(out)[1,-1] at=0.8g (SNAC conversion): unchecked: the syntax section prints SN
- .MEASURE SNFD template find v(lo)[1] at=1 (Harmonic value): unchecked: no syntax section
- .PROBE SNAC / .PROBE HBOSC accepted as keywords but only the SN / HB forms are printed in the syntax sections of the RF guide
- .DC forms not listed in the reference, written but flagged as notes: a nested second sweep after a typed (LIN/DEC/OCT/POI) first sweep; SWEEP MONTE=/DATA= after the plain start stop step form; DATA= or MONTE= with a typed second sweep
- Measure-file suffixes of SN, SNFD, SNAC, SNNOISE, HBTR, ENV, ACPHASENOISE are not stated (the run-directory cleaning matches every &lt;stem&gt;.\* file, so this does not matter there)
- .OPTION SAMPLING_METHOD (Monte Carlo sampling setting of the setup): option name from general knowledge, not in the reference
- Monte Carlo split runs: 'MONTE=n firstrun=k' per chunk is documented for .DC/.AC/.TRAN; the .HB sweep documents only MONTE=val, so 'firstrun' on .HB (split runs or a firstrun entered by the user) is unchecked; whether chunks reproduce the samples of one unsplit run (same seed) is not stated
<!-- end of generated: unchecked -->

**Not included:** binary waveform files (`POST=1`), parsing of `.PRINT` text tables (they are listed and opened as text), a second y axis, stability circles on the Smith chart.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `Could not load the Qt platform plugin "xcb"` | install the X11 libraries of [Requirements and installation](#requirements-and-installation); `QT_DEBUG_PLUGINS=1` names the missing library |
| Blank or black window over `ssh -X` | `export QT_X11_NO_MITSHM=1` before starting |
| `No module named PyQt5` or `pyqtgraph` | install with the same Python that runs HSPICETool (`python3 -m pip install --user -r requirements.txt`) |
| Runs show `not started` and the first error names the command | `hspice` is not on `$PATH`: set the full path or the wrapper on the Options tab (*Simulator > Command*) |
| Runs fail at once with "no listing" | a script in the command is given by a relative path or a path with an unquoted blank: the command runs in `output/<run>/`, so give absolute paths and quote paths with blanks (`python3 '/path with blank/wrapper.py'`) |
| A run is `failed` | double-click its row (or *Open listing (.lis)*): the listing opens with jumps to the next error and warning; `<stem>.console.log` holds the console output |
| The log is not visible | it is a window of its own: **Log** on the run bar shows it and brings it to the front (it may be behind other windows or on another workspace) |
| **Run** is disabled | the problems badge lists what blocks the decks; double-click a problem to go to its tab |
| Warning "layout inferred" | the waveform file did not match the layout expected from the deck; check the named variable and sweep count, and report the warning with the analysis |
| The viewer shows no SN spectrum although `<stem>.snf0` exists | hover the run in the results tree: its tooltip lists the reader's warnings, among them the one for `<stem>.snf0` (for example "no layout fits") |
| "not an ASCII post file" | set `POST` to 2 on the Options tab (binary output is not read) and run again |
| Runs stay `queued` or HSPICE waits for a licence | lower *Parallel jobs* (Options tab) or `-j`; each simulator job takes a licence, and a Monte Carlo split multiplies the runs |
| gm/Id tab: "parameter … does not occur in the netlist" | the name on the form is neither used by the netlist (source value, `l=` value, parameter value) nor defined; correct the name on the form or use **Suggest from netlist**. A `.PARAM` definition is not needed |
| gm/Id tab: W or nf of a device is empty | the instance gives W or nf as a parameter or expression that could not be resolved; enter the value (W in µm, nf an integer) or define the parameter as a design variable |
| gm/Id tab: GMIDTool not found | set the location on the tab or `export GMIDTOOL_HOME=<GMIDTool directory>`; the directory must contain `gmid_char.py` |
| Viewer shows no measures | the measure files `<stem>.mt#/.ms#/.ma#` are missing: check that the `.MEASURE` lines are enabled and that the run is `ok` |
| HSPICE stops with "definition … is used but contains an unresolved instance definition" or "missing model, subckt, or definition" | HSPICE does not name the missing definition. `python3 check_refs.py <netlist.sp>` lists every subcircuit and model name the netlist uses without defining it; with `--lib <model file> …` it also looks for each name in those files and reports the `.LIB` section it stands in (compare it with the corner's section). Names inside encrypted blocks cannot be seen. Common causes: a device kind whose section is not selected, device names of another netlist dialect, a lower-level cell that was not netlisted |
| The window refuses my netlist: it is a generated deck | the file is a deck written by HSPICETool (`output/<run>/<stem>.sp`); open the netlist the message names, which is the netlist the deck was generated from |
| The window shows no analyses, probes or plots of the last session | the window starts with an empty setup: **Setup > Load Saved Setup** (Ctrl+L) or `--restore` loads the saved setup; in the viewer, **File > Restore Saved Plots** shows its plots |

## Files and development

| Path | Content |
|---|---|
| `hspice.py` | launcher (`python3 hspice.py …`) |
| `hspicetool/cli.py` | command line |
| `hspicetool/netlist.py` | netlist scanner and rewriter |
| `hspicetool/analyses.py` | analysis registry: fields, emit, validate, templates, unchecked list |
| `hspicetool/setup.py` | setup data model and JSON file |
| `hspicetool/deck.py` | runs and deck writer |
| `hspicetool/runner.py` | job queue around the simulator processes, run-status rule |
| `hspicetool/gmidlink.py` | GMIDTool front-end logic |
| `hspicetool/selfcheck.py` | server self-check |
| `hspicetool/results/` | readers: ASCII post files, measure files, listings, Touchstone; datasets; `linparams.py` (meaning of the `.LIN` outputs in either stored form); synthetic writers |
| `hspicetool/wavemath/` | calculator: parser and function registry |
| `hspicetool/gui/` | setup window (tabs, run panel, log window, theme) |
| `hspicetool/gui/viewer/` | waveform viewer; `demo.py` holds the closed-form demo data |
| `examples/rc_check/` | the generic netlists of the self-check (RC low pass, HB and `.LIN` variants, the resistive two-port `nf_lin.sp`) and the main setup |
| `tests/` | unit tests and `fake_hspice.py`, the simulator stub |
| `docs/make_tables.py` | generates the reference tables of this README from the registries |
| `docs/make_screenshots.py` | regenerates `docs/screenshots/*.png` from synthetic data |

**Tests** (offscreen, no simulator; about one minute):

```bash
PYTHONDONTWRITEBYTECODE=1 PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
```

**Viewer self-test on the demo data** (prints `viewer selftest PASS`):

```bash
PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 -c "import sys; sys.path.insert(0, '.'); from hspicetool.gui.viewer import main; sys.exit(main(['--demo', '--selftest']))"
```

Without `QT_QPA_PLATFORM=offscreen` and `--selftest`, `main(['--demo'])` opens the viewer on the demo data.

**Tables and screenshots.** After a change to the analysis or function registry, regenerate the tables; `--check` fails when they are out of date. The screenshots use a demo netlist in a temporary directory, the fake simulator and the viewer demo data, in the light theme:

```bash
python3 docs/make_tables.py            # or: python3 docs/make_tables.py --check
PYQTGRAPH_QT_LIB=PyQt5 QT_QPA_PLATFORM=offscreen python3 docs/make_screenshots.py
```

**Version control policy.** Netlists, setup files, decks, results, listings and LUTs are derived from the PDK or from design data and are never committed; `.gitignore` excludes them (`*.sp`, `*.hspicetool.json`, `output/`, `luts/`, `*.lis`, the waveform and measure suffixes). Only the PDK-free examples under `examples/` and the documentation screenshots, which show synthetic data only, are part of the repository.
