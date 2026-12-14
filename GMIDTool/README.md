# gm/Id Characterization & Sizing Toolkit (HSPICE)

Characterize MOSFETs from your own schematic testbench with HSPICE, store the results as lookup tables (LUTs), and size transistors with the gm/Id methodology: from the command line, from Python, or in an interactive GUI with live plots.

- **`gmid_char.py`**: runs HSPICE DC sweeps (and, optionally, noise analyses) and writes one LUT per device.
- **`gmid_plot.py`**: lookup and sizing library plus a command-line sizing report. Needs only numpy.
- **`gmid_gui.py`**: tkinter + matplotlib explorer. Sliders and text boxes set L, gm/Id, ID and VDS, and six plots update live.
- **`gmid_check.py`**: LUT sanity check for VGS mismatches against HSPICE (see [Troubleshooting](#troubleshooting)).

A faster Qt version of the GUI, with a circuit designer for current mirrors and OTAs, is in [`gui_qt/`](gui_qt/README.md).

**Using Cadence Spectre instead of HSPICE?** [`cadence/`](cadence/README.md) has a Spectre version of `gmid_char.py`. It takes an ADE-netlisted testbench (`.scs`) and writes the same LUTs, so all the tools below work on its output.

**Using ngspice?** [`ngspice/`](ngspice/README.md) has an ngspice version of `gmid_char.py`, with ready-to-run examples for the open SKY130 and IHP SG13G2 PDKs (with a local ngspice and PDKs, or in the [IIC-OSIC-TOOLS](https://github.com/iic-jku/IIC-OSIC-TOOLS) container). It takes an xschem-netlisted testbench (`.spice`) and writes the same LUTs.

| Device explorer | Circuit designer |
|---|---|
| ![Qt device explorer with live plots](docs/screenshots/explorer.png) | ![Qt circuit designer showing a two-stage OTA](docs/screenshots/designer_two_stage.png) |

*Screenshots use synthetic demo LUTs, not foundry data.*

The flow is ratiometric: every stored quantity is either independent of width (gm/Id, gm/gds, gm/Cgg, Id/W) or scales with it. **W is the output**: for a chosen L, gm/Id, ID and VDS the tools return W and everything that follows from it.

---

## Contents

- [Requirements](#requirements)
- [Quick start](#quick-start)
- [The testbench netlist](#the-testbench-netlist)
- [Configuration](#configuration)
- [Noise characterization](#noise-characterization)
- [LUT format](#lut-format)
- [The GUI](#the-gui)
- [Command-line sizing](#command-line-sizing)
- [Python API](#python-api)
- [How the lookup works](#how-the-lookup-works)
- [Troubleshooting](#troubleshooting)
- [Foundry data and NDA](#foundry-data-and-nda)

---

## Requirements

| Part | Needs |
|---|---|
| `gmid_char.py` | Python 3.8+ (tested on 3.10–3.13), numpy, HSPICE on `$PATH` (or a full path in the config). scipy is optional: it also writes `.mat` files. |
| `gmid_plot.py` | Python 3.8+, numpy |
| `gmid_gui.py` | Python 3.8+, numpy, matplotlib ≥ 3.3, tkinter |

The GUI has been tested with matplotlib 3.5 and 3.11. On RHEL/Fedora, tkinter is usually the `python3-tkinter` package; on Debian/Ubuntu it is `python3-tk`.

```bash
pip install numpy matplotlib
```

## Quick start

1. **Export a testbench** from your schematic as `netlist.sp` (see [the contract below](#the-testbench-netlist)).
2. **Create your config** from the example, then edit it: netlist parameter names, model library, sweep ranges, device instances.
   ```bash
   cp config.example.txt config.txt
   ```
   `config.txt` is git-ignored because it holds your PDK path.
3. **Characterize:**
   ```bash
   python3 gmid_char.py config.txt
   ```
   This writes `luts/<device>_<corner>_<temp>C.npz` (for example `luts/nch_TT_27C.npz`).
4. **Explore and size:**
   ```bash
   python3 gmid_gui.py                 # opens every .npz in ./luts
   python3 gmid_plot.py luts/nch_TT_27C.npz --L 0.1 --gmid 14 --id 20e-6 --vds 0.4
   ```

## The testbench netlist

`gmid_char.py` drives a schematic you export yourself, so your PDK's device wrappers, parasitics and options are used exactly as in design. The netlist only has to follow this contract:

| Device | Gate | Drain | Source = bulk |
|---|---|---|---|
| NMOS | `vgs` | `vds` | `0` |
| PMOS | `vdd - vgs` | `vdd - vds` | `vdd` |

- `l = L` on every device under test. W and nf are fixed in the schematic.
- `vgs`, `vds`, `vdd` and the length parameter(s) are `.param`s. Their names are set in `[netlist]`, and several length parameters (e.g. `len_n len_p`) are all set to the same L.
- `vdd` is held fixed, so for PMOS the swept values are VSG and VSD. **All voltages in the LUTs are magnitudes.**

The script rewrites a copy of the netlist for each run. It removes your definitions of the swept parameters, any existing analyses (`.dc`, `.tran`, `.ac`, `.op`, `.noise`, …), `.temp`, `.end` and output-format options. It then appends its own `.temp`, `.lib`, `.param`, sweep and probes. Your original file is never modified.

For noise runs, the device's instance line is rewired: **its first node must be the drain**, which is true for plain MOSFETs and the usual PDK subcircuit wrappers.

## Configuration

`config.txt` (start from `config.example.txt`) is an INI-style file: `[section]` headers, `key = value` lines, `#` comments, space-separated lists.

### `[simulator]`

| Key | Meaning |
|---|---|
| `command` | HSPICE executable (default `hspice`) |
| `n_jobs` | Parallel HSPICE runs. Each run takes a license. |
| `workdir` | Generated netlists, `.lis`, `.sw0`, `.ac0` (default `gmid_runs`) |
| `outdir` | Final LUTs (default `luts`) |

### `[netlist]`

| Key | Meaning |
|---|---|
| `file` | The exported testbench |
| `param_L` | Length parameter name(s), space-separated |
| `param_vgs`, `param_vds`, `param_vdd` | Names of the bias parameters |

### `[process]`

| Key | Meaning |
|---|---|
| `lib` | Model library path. Leave empty if the netlist already includes the models. |
| `corner` | Library section, e.g. `TT`. Also used in the output file name. |
| `temp` | Temperature in °C. Also used in the output file name. |

### `[sweep]`

| Key | Meaning |
|---|---|
| `L` | Channel lengths in µm, e.g. `0.03 0.05 0.1 0.2 0.5 1` |
| `vgs`, `vds` | `start stop step` in volts |
| `vdd` | Fixed supply (used by the PMOS testbench) |

### `[device <name>]` (one per transistor)

| Key | Meaning |
|---|---|
| `type` | `nmos` or `pmos` |
| `instance` | Instance name in the netlist. Hierarchical names such as `xmn.main` are allowed. |
| `W` | Width in µm as drawn in the schematic. Used for the Id/W normalization. |
| `nf` | Number of fingers, stored for reference |

### `[probes]`

The left side is the LUT key; the right side is the HSPICE output name, probed as `<name>(<instance>)`. `ID`, `GM` and `GDS` are required. Add `CGG` for fT, FOM and Cgg, and `CGS`/`CGD` if you want them in the results table.

```ini
[probes]
ID  = id
GM  = gm
GDS = gds
CGG = cgg
CGD = cgd
CGS = cgs
```

### `[noise]` (optional)

Delete the section to skip noise.

| Key | Meaning |
|---|---|
| `fmin`, `fmax` | Frequency range in Hz. `fmax/fmin` must be a whole number of decades. |
| `points` | Points per decade (`.ac dec <points> fmin fmax`) |
| `vgs_step`, `vds_step` | Bias grid of the noise runs, in V. Can be coarser than `[sweep]`; see below. |

## Noise characterization

With a `[noise]` section, `gmid_char.py` makes one extra HSPICE run per device and per L.

**How it works.**
1. The device's drain is rerouted through a 0 V sense source, and a current-controlled voltage source (1 V/A) copies that current to a node.
2. `.noise` reads that node, so **ONOISE is the device's total drain noise current** in A/√Hz: thermal, flicker and parasitic resistances together, as the model computes them.
3. The bias points are swept with `.ac … SWEEP DATA`.
4. The plain spectrum is stored, with no fitting or separation into components.

**Output.** `SID` (A²/Hz) at every bias point and frequency, plus `NOISE_F`. Drain noise scales with W like ID does, so `SID/ID` is ratiometric. The sizing code reports **input-referred noise** `vn = √SID / gm` in V/√Hz.

**Sanity check.** After each device the script prints, for example:

```
noise check: SID(1e+09 Hz) / (4kT gm) median 0.88 (normally ~0.5-3; ...)
```

At the top frequency flicker noise has died away, so this ratio is roughly the thermal noise factor γ: about 2/3 for long devices and around 1 for short ones. A value of that order confirms the units and the bias ordering. Many orders of magnitude off means something is wrong.

**Bias grid and cost.** Each noise point is a full `.noise` analysis at every frequency, so by default the noise grid is coarser in VGS (10 mV) than the DC grid (1 mV). Noise is filled in at the DC grid's VGS points by straight-line interpolation on a log scale between neighbouring simulated points, which tracks the exponential subthreshold behaviour exactly. To store HSPICE values only, set the noise steps equal to the `[sweep]` steps; the run takes about 10× longer.

## LUT format

One `.npz` per device (plus `.mat` if scipy is installed). Arrays are indexed `[L, VGS, VDS]`, and all values are magnitudes.

| Key | Shape | Meaning |
|---|---|---|
| `L` | `[nL]` | Lengths, µm (ascending) |
| `VGS`, `VDS` | `[nVGS]`, `[nVDS]` | Bias grid, V (VSG/VSD for PMOS) |
| `ID`, `GM`, `GDS`, … | `[nL, nVGS, nVDS]` | One array per `[probes]` entry, at the reference width |
| `W`, `NF` | scalar | Reference width (µm) and fingers |
| `TYPE`, `MODEL`, `INSTANCE`, `CORNER`, `TEMP` | scalar | Metadata |
| `SID` | `[nL, nVGS, nVDS, nF]` | Drain noise current PSD, A²/Hz (noise runs only) |
| `NOISE_F` | `[nF]` | Noise frequencies, Hz (noise runs only) |

```python
import numpy as np
lut = dict(np.load("luts/nch_TT_27C.npz"))
```

## The GUI

```bash
python3 gmid_gui.py                          # every .npz in ./luts
python3 gmid_gui.py luts/nch_TT_27C.npz      # specific files or folders
```

**Controls (left panel)**

- **Device LUT**: switch between loaded LUTs, or load more with **Open…**. PMOS labels switch to VSG/VSD.
- **L**: limited to the simulated range. **Snap L to simulated lengths** avoids interpolating between lengths.
- **gm/Id**: the slider range comes from the gm/Id the LUT can reach.
- **ID**: log slider from 1 nA to 10 mA. The text box accepts any value.
- **VDS**: the operating point.
- **Operating point table**: VGS, W, W/L, gm, ro, A0, fT, Cgg/Cgs/Cgd, Id/W, and input-referred noise at a few frequencies. **Copy results** puts it on the clipboard.

**Text boxes take SPICE-style engineering notation** (case-insensitive): `f p n u m k meg g t`, e.g. `20u`, `20uA`, `1.5m`, `440mV`, `100nm`. Press Enter to apply.

- As in SPICE, **`M` means milli**; use `meg` for 10⁶.
- For L, a bare number is in µm (`0.1` = 100 nm) and a number with a prefix is in metres (`100n`).
- Unreadable input turns the box red and shows a message.

**Plots**

| Plot | Shown at | Notes |
|---|---|---|
| ro vs VDS | chosen L, gm/Id, ID | VGS (and so W) is re-solved at every VDS for the chosen gm/Id and ID |
| A0 = gm/gds vs VDS | chosen L, gm/Id | |
| Input-referred noise vs frequency | operating point | The dots are the simulated frequencies. Needs noise data. |
| fT = gm / 2πCgg vs VGS | chosen L, VDS | Independent of W and ID |
| Cgg vs VGS | chosen L, VDS | For the sized W |
| FOM = fT · gm/Id vs VGS | chosen L, VDS | The box shows the value at the operating point and the peak |

A dot and dashed line mark the operating point on each plot. The toolbar under the plots zooms and pans, and saves PNG, SVG or PDF. If a gm/Id value cannot be reached at the chosen L and VDS, the plots and the status line say so.

## Command-line sizing

```bash
python3 gmid_plot.py luts/nch_TT_27C.npz --L 0.1 --gmid 14 --id 20e-6 --vds 0.4
python3 gmid_plot.py luts/pch_TT_27C.npz --L 0.2 --gmid 12 --id 50e-6 --vds 0.6 --out p.svg --csv p.csv
```

| Option | Meaning |
|---|---|
| `--L` | Length, µm |
| `--gmid` | gm/Id, S/A |
| `--id` | Drain current, A |
| `--vds` | Operating \|VDS\|, V |
| `--vdd` | Optional end of the VDS axis in the plot |
| `--out` | SVG with ro and A0 vs VDS (default `size.svg`) |
| `--csv` | Optional: also write VDS, ro, A0 to a CSV file |

It prints a sizing report covering VGS, 2/(gm/Id), W, gm, ro, A0, Id/W and fT, plus input-referred noise at each decade frequency if the LUT has noise data.

## Python API

```python
from gmid_plot import load_lut, lookup, size_device

n = load_lut("luts/nch_TT_27C.npz")

# Any ratio of LUT keys, at a target gm/Id or VGS (linear in L and VDS):
lookup(n, "GM_CGG", L=0.2, VDS=0.6, GM_ID=15)      # wT at gm/Id = 15
lookup(n, "ID_W",   L=0.2, VDS=0.6, VGS=0.5)       # A/um at VGS = 0.5

# Full sizing of one device:
r = size_device(n, L=0.1, GM_ID=14, ID=20e-6, VDS=0.4)
r["W"], r["VGS"], r["GM"], r["RO"], r["A0"], r["FT"]
r["NOISE_F"], r["VN"]                               # if the LUT has noise data
```

`lookup` takes `"A_B"` to mean `A / B` for any two LUT keys (`GM_ID`, `GM_GDS`, `GDS_ID`, `CGG_ID`, `ID_W`, …). It returns NaN outside the LUT.

## How the lookup works

1. **L and VDS.** The quantity is interpolated linearly between the two nearest simulated lengths and the two nearest VDS points, giving a curve vs VGS.
2. **gm/Id → VGS.** Along that curve the target gm/Id is found on the branch above the gm/Id peak, ignoring points at leakage level. The quantity is interpolated there.
3. **Width.** `W = ID / (Id/W)`, scaled from the reference width. Everything else scales with W.

**Practical notes**

- **Simulate the lengths you design with.** Results are exact at the simulated L values; between them they are a linear blend, which can be off by tens of percent for W and fT when lengths are far apart. A denser `[sweep] L` list (especially near minimum length) helps most.
- **Keep the reference W close to the widths you design.** Scaling with W is linear, so narrow-width and layout-dependent effects are not captured far from the reference.
- **Source is tied to bulk** (VSB = 0). Devices whose source sits above the bulk will have a higher threshold than the LUT assumes.
- Curves vs VDS hold gm/Id and ID fixed, so **each point is sized for its own VDS**. This is intentional: it shows what you get when you design for that VDS.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `HSPICE failed for …` | Open the `.lis` in `workdir`. Usually a model path or corner name, or a netlist error. |
| `not an ASCII post file` | The script removes output-format options from your netlist and sets `.option post=2`. Look in the `.lis` for warnings about options or included files that set them again. |
| `could not find [...] among the header signals` | The message lists the header names HSPICE wrote. Check the `[probes]` names against your HSPICE version's output names. |
| `tables are not all the same size` | The message names the odd table and shows its raw text and any non-numeric content. |
| `noise: instance '…' not found` | `instance` in `[device …]` must match the top-level instance name in the netlist. |
| Sized VGS differs from an HSPICE run of the device | Run `python3 gmid_check.py luts/<lut>.npz`. It flags repeated VGS points, a gm/Id curve that is not monotonic past its peak (one gm/Id at two VGS), and a probed `gm` that differs from the terminal dID/dVGS in the same LUT (two gm/Id values at one VGS: series S/D resistance in the wrapper, or a probe on the inner device). It prints the resulting VGS offset in mV at a few gm/Id values. |
| GUI: `No module named tkinter` | Install your distribution's tkinter package (`python3-tkinter` / `python3-tk`). |
| GUI: `Failed to import tkagg backend` | Some standalone Python builds have an incompatible Tk. Use the system Python or a newer build. |

## Foundry data and NDA

**Do not commit foundry data.** The netlist, model paths, LUTs and HSPICE outputs are all derived from the PDK. The repository's `.gitignore` keeps them out:

| Ignored | Why |
|---|---|
| `netlist.sp`, `*.sp` | Exported testbench and generated netlists |
| `config.txt` | Holds your model library path. `config.example.txt`, with a placeholder path, is committed instead. |
| `luts/`, `*.npz`, `*.mat` | Lookup tables built from the PDK models |
| `gmid_runs/`, `*.lis`, `*.sw0`, `*.ac0`, … | HSPICE runs and outputs |
| `*.svg`, `*.csv` | Sizing plots and data from `gmid_plot.py` |

Before your first push, check what git will include:

```bash
git status --ignored
```

If a PDK-derived file was committed before the `.gitignore` existed, `.gitignore` will not remove it. Untrack it with `git rm --cached <file>`, and note that it stays in the history.
