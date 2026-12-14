# gm/Id Characterization with ngspice

This folder is the ngspice port of [`gmid_char.py`](../gmid_char.py). It runs DC sweeps (and, optionally, noise analyses) on an ngspice testbench, for example one netlisted from xschem, and writes the **same LUT format** as the HSPICE flow. So the sizing and plotting tools in the repository root work on its output unchanged:

| Tool | Use |
|---|---|
| `ngspice/gmid_char.py` | Characterize with ngspice and write `luts/<device>_<corner>_<temp>C.npz` |
| [`../gmid_plot.py`](../README.md#command-line-sizing) | Command-line sizing and Python API |
| [`../gmid_gui.py`](../README.md#the-gui), [`../gui_qt/`](../gui_qt/README.md) | Interactive explorer and circuit designer |
| [`../gmid_check.py`](../README.md#troubleshooting) | LUT sanity checks |

For the LUT format, the lookup method and the GUI, see the [main README](../README.md). This page only covers what differs for ngspice.

Ready-to-run examples for the open **SKY130** and **IHP SG13G2** PDKs are in [`examples/`](examples/). They run as-is with ngspice and the PDKs installed locally (found through `$PDK_ROOT`), or in the [IIC-OSIC-TOOLS](https://github.com/iic-jku/IIC-OSIC-TOOLS) container.

## Requirements

Python 3.8+ with numpy, and `ngspice` on `$PATH` (or a full path in the config); tested with ngspice 45 (Ubuntu package) and ngspice-47 (local build, and IIC-OSIC-TOOLS 2026.11). scipy is optional: with it the script also writes `.mat` files. PDKs that load Verilog-A models through OSDI (IHP SG13G2's PSP MOSFETs) need the PDK's `.spiceinit`; see [`spiceinit_dir`](#configuration).

## Quick start

Run these in this folder (`ngspice/`).

1. **Create your config** from the example:
   ```bash
   cp config.example.txt config.txt
   ```
   As it is, it characterizes the SKY130 example testbench (`examples/sky130/`) and writes the LUTs to `../luts`. For IHP SG13G2, copy `examples/ihp-sg13g2/config.txt` instead and set `file = examples/ihp-sg13g2/tb_gmid.spice` and `outdir = ../luts`.
2. **For your own testbench,** netlist it (in xschem: *Simulation → Netlist*, with ngspice selected), check it follows [the contract below](#the-testbench-netlist), and point `[netlist] file` at it.
3. **Characterize:**
   ```bash
   python3 gmid_char.py config.txt
   ```
4. **Explore and size**, from the GMIDTool folder (the GUIs open `./luts` by default):
   ```bash
   cd ..
   python3 gui_qt/gmid_gui_qt.py          # or: python3 gmid_gui.py
   python3 gmid_plot.py luts/nch_tt_27C.npz --L 0.5 --gmid 12 --id 10e-6 --vds 0.6
   ```

### PDK paths

The example testbenches and configs find the PDKs through `$PDK_ROOT`, the folder that holds `sky130A/` and `ihp-sg13g2/`; ngspice expands it in `.lib` lines and in IHP's `.spiceinit`. Set it for the runs, e.g. for PDKs installed in `~/eda/pdks`:

```bash
export PDK_ROOT=~/eda/pdks
python3 gmid_char.py config.txt
```

In OpenSourceICD the `ngspice` command is a launcher that sets `PDK_ROOT` itself; in the IIC-OSIC-TOOLS container it is already set (`/foss/pdks`). Each example takes 5 to 20 s, noise included. The example configs in `examples/<pdk>/` also run from their own folder (`python3 ../../gmid_char.py config.txt`), writing `examples/<pdk>/luts/`.

## The testbench netlist

The contract is the same as for HSPICE:

| Device | Gate | Drain | Source = bulk |
|---|---|---|---|
| NMOS | `vgs` | `vds` | `0` |
| PMOS | `vdd - vgs` | `vdd - vds` | `vdd` |

- `l = L` on every device under test. W and nf are fixed in the schematic.
- `vgs`, `vds`, `vdd` and the length parameter(s) are `.param`s. Their names are set in `[netlist]`.
- **The gate and drain must be driven by independent voltage sources** (`V…`) at the top level of the netlist whose values use `vgs`/`vds`, e.g. `{vgs}`, `'vdd-vgs'` or a `.param` derived from them. That is what an xschem `vsource` with value `{vgs}` produces.
- `vdd` is held fixed, so for PMOS the swept values are VSG and VSD. All voltages in the LUTs are magnitudes.
- Line 1 of a SPICE netlist is its title. The script keeps it as a comment, as ngspice would ignore it.

### Why the sources are rewritten

ngspice's `dc` analysis sweeps sources, resistors and temperature, but not `.param`s (`dc vgs …` fails with *Voltage source, current source, or resistor named "vgs" is not in the circuit*). So the script adds two sweep sources and moves every source that uses a swept parameter onto them, keeping its name, nodes and branch current:

```
vgmid_vgs gmid_vgs 0 dc 0                    * added: VGS sweep
vgmid_vds gmid_vds 0 dc 0                    * added: VDS sweep
Vgp gp GND {vvdd-vvgs}           becomes     Vgp gp gmid_b3 dc 0
                                             bgmid_3 gmid_b3 GND v = vvdd-V(gmid_vgs)
```

A `.param` derived from a swept one (`.param vgp={vvdd-vvgs}`, then `Vgp gp 0 {vgp}`) is expanded into the B-source expression. The script warns about any other line that still uses `vgs` or `vds` (a device parameter, a controlled source, a source inside a subcircuit), because ngspice evaluates it once, with the swept parameter at 0.

### What else the script changes

The script writes a new netlist for each run into `workdir`. Your file is never modified.

**Removed:**
- `.control … .endc` blocks (xschem puts its `save`, `dc`, `write` there).
- Analyses and output statements: `.dc`, `.op`, `.ac`, `.tran`, `.noise`, `.save`, `.print`, `.plot`, `.meas`, `.probe`, `.four`, `.sens`, `.tf`, `.pz`, `.disto`, `.sp`, `.alter`, `.temp`, `.end`.
- Definitions of the swept parameters from `.param` lines.
- `temp` and `savecurrents` from `.options` lines.

**Kept:** everything else, including `.lib`, `.include`, `.subckt`, `.global` and `.options`. A relative `.include`/`.lib` path is made absolute (relative to the netlist's folder), as ngspice runs in `workdir`.

**Added at the top:**
```
.param len_n=<L><L_unit> len_p=<L><L_unit> vvgs=0 vvds=0 vvdd=<vdd>
.temp <temp>
.lib <lib> <corner>                      * only if [process] lib is set
vgmid_vgs gmid_vgs 0 dc 0
vgmid_vds gmid_vds 0 dc 0
```

**Added at the end:**
```
.control
set num_threads=1
set filetype=binary
save v(gmid_vgs) v(gmid_vds)
save @m.xmn.m…[id] @m.xmn.m…[gm] …       * one save per device, [probes] on [device] instance
dc vgmid_vgs 0 1.8 0.001 vgmid_vds 0 1.8 0.01
write <tag>.raw
quit
.endc
```

ngspice runs as `ngspice -b -o <tag>.log <tag>.cir` in `workdir`. The script reads the binary rawfile back and checks every point's VGS and VDS (it saves the two sweep nodes for that). With several probes that use the same parameter, it is saved once.

## Configuration

`config.txt` has the same layout as the [HSPICE config](../README.md#configuration). The differences:

| Section / key | ngspice version |
|---|---|
| `[simulator] command` | Default `ngspice` |
| `[simulator] threads` | OpenMP threads per run, written as `set num_threads` (default 1; ngspice's own default is 8, which only adds overhead for a small testbench). Parallelize with `n_jobs` instead. |
| `[simulator] env` | Optional extra environment for the runs, as space-separated `NAME=value` pairs. IHP's `.spiceinit` loads its OSDI models from `$PDK_ROOT/$PDK/…`, so the IHP example sets `env = PDK=ihp-sg13g2`; it then works whatever PDK the shell is set to. |
| `[simulator] spiceinit_dir` | Optional. Folder with the `.spiceinit` to use; sets `SPICE_USERINIT_DIR` for the runs. Environment variables are expanded; a relative path is taken from where you run the script. Needed for PDKs that load OSDI models there (IHP: `$PDK_ROOT/ihp-sg13g2/libs.tech/ngspice`). SKY130's ngspice folder has no `.spiceinit` (only `spinit`), so the SKY130 example brings its own, [`examples/sky130/.spiceinit`](examples/sky130/.spiceinit): `ngbehavior=hsa`, `ng_nomodcheck`, `enable_noisy_r`, as open_pdks and the IIC-OSIC-TOOLS container (its `~/.spiceinit`) use for SKY130. Without a `spiceinit_dir`, ngspice reads `./.spiceinit` or `~/.spiceinit`, if there is one. |
| `[netlist] file` | Default `netlist.spice` |
| `[netlist] L_unit` | Suffix written after the L value. `u` (default) writes `0.15u`, for models in real units (IHP). Empty writes `0.15`, for models that take µm (SKY130 sets `.option scale=1e-6`). `[sweep] L` is always in µm. |
| `[process] lib` | Adds `.lib <lib> <corner>`. Leave it empty when the netlist already includes the models (xschem netlists usually do). Environment variables (`$PDK_ROOT`) are expanded. `corner` then only labels the output files. |
| `[device] instance` | The device whose parameters are saved. For a PDK device that is a subcircuit wrapper, give the path to the inner device, as `<instance>.<inner>`: `xm1.msky130_fd_pr__nfet_01v8` (SKY130) or `xm1.nsg13_lv_nmos` (IHP). The script saves it as `@m.xm1.msky130_fd_pr__nfet_01v8[gm]`, prefixing the inner device's letter as ngspice does; the ngspice spelling itself (`m.xm1.m…`) works too. The first part (`xm1`) is the top-level element that the noise run rewires. |
| `[probes]` | ngspice device parameter names, saved as `@<device>[<name>]`, or an expression of them with `+ - * /`, numbers and parentheses (e.g. `cgg + cgso + cgdo + cgbo`). The names depend on the model: see [Probe names](#probe-names). |

### Probe names

| LUT key | BSIM4 (SKY130) | PSP 103 via OSDI (IHP SG13G2) |
|---|---|---|
| `ID` | `id` | `ids` |
| `GM` | `gm` | `gm` |
| `GDS` | `gds` | `gds` |
| `CGG` | `cgg + cgso + cgdo + cgbo` | `cgg + cgsol + cgdol` |
| `CGS` | `cgso - cgs` | `cgs + cgsol` |
| `CGD` | `cgdo - cgd` | `cgd + cgdol` |

**Use the sums for the capacitances.** In ngspice, the op-point `cgg`, `cgs` and `cgd` of both models are intrinsic only; the overlap capacitances are separate parameters. Probing `cgg` alone gives 5 % (SKY130 pfet) to 25 % (IHP nmos) too little Cgg at L = 0.5 µm, so fT comes out up to a third too high, and `cgd` is almost nothing in saturation (0.007 fF intrinsic next to 0.25 fF of overlap for a 1 µm SKY130 nfet). The sums above were checked against the gate capacitance from an AC run, Im(I<sub>G</sub>)/(2πf) with drain, source and bulk AC-grounded: they agree to 0.0 % (IHP nmos, and SKY130 with `nrd`/`nrs` set to 0) and within 0.8 % (IHP pmos, slightly low: a small gate-bulk term is not among PSP's op-point outputs). With the `nrd = nrs = 0.29/W` that xschem's SKY130 symbols write, the terminal AC value is lower, because the series source resistance degenerates the gate drive; the LUT keeps the intrinsic value (see [the SKY130 series resistance](#what-the-pdks-need-from-you)). BSIM4 reports `cgs` and `cgd` as dQ<sub>G</sub>/dV, which is negative for Cgs, hence `cgso - cgs`; PSP reports them as positive capacitances.

To list what a model offers, run an `op` on the testbench in ngspice and type `show` (or `show <device>`).

## Noise characterization

This works like the [HSPICE noise flow](../README.md#noise-characterization), with ngspice syntax:

1. The device's drain is rerouted through a 0 V sense source, `vgmid_sense`. A CCVS, `hgmid_sense gmid_nout 0 vgmid_sense 1`, copies that current to node `gmid_nout`.
2. Each noise analysis reads `v(gmid_nout)`, so `onoise_spectrum` is the device's total drain noise current in A/√Hz (one-sided, as in HSPICE and Spectre). The sense source carries `ac 1`, because ngspice aborts a noise analysis whose input source has no AC value; it does not change the output noise.
3. ngspice has no `SWEEP DATA`, so a `.control` loop sets each bias point of the noise grid (`alter vgmid_vds`, `alter vgmid_vgs`) and runs `noise v(gmid_nout) vgmid_sense dec <points> <fmin> <fmax>` there. The operating point is recomputed at every point.

The result is stored as `SID` (A²/Hz) and `NOISE_F`, exactly as in the HSPICE flow. The `noise check:` line printed after each device is the units check: it should read roughly 0.5 to 3.

**Cost.** One run per device and L, each with (VGS points × VDS points) noise analyses of the noise grid. The examples (20 mV × 100 mV) take a few seconds per run. The [main README's](../README.md#noise-characterization) 10 mV × 10 mV grid over 0 to 1.8 V gives 181 × 181 ≈ 33 000 analyses per run, a few minutes each; a coarser `vds_step` cuts it the most.

**Do not read the noise check as γ.** It is SID/(4kT·gm) at `fmax`. For short SKY130 nfets, flicker noise is still present at 1 GHz (its slope is flatter than 1/f there), and the SKY130 nfet model gives about 2 even for long channels with a flat spectrum, against the textbook 2/3. Both come from the model: a standalone `.noise` of a hand-built device gives the same numbers (see [Verification](#verification)).

## Troubleshooting

| Symptom | What to check |
|---|---|
| `ngspice failed for …` | Open `<tag>.log` in `workdir`; its error lines are also printed. Usually a model path, corner name or netlist error, or a missing `.spiceinit` (OSDI models: *unknown model type*). |
| `no vector '@m.xm1…[gm]'` | The message lists the vectors ngspice wrote. Usually `[device] instance` is not the inner device of the wrapper, or the probe is not a parameter of that model ([Probe names](#probe-names)). |
| Warning: `no voltage source uses [netlist] param_vgs` | No top-level `V…` source has `vgs` in its value, so nothing is swept. Drive the gate from a voltage source with value `{vgs}` (or `vdd-vgs` for PMOS). |
| Warning: `'…' uses ['vgs'] …` | That line is not a top-level independent voltage source, so ngspice does not sweep it. |
| Warning: `param_vdd … is not used` | The supply is hard-coded. It must equal `[sweep] vdd`, or PMOS VSG and VSD in the LUT are wrong. |
| `noise check` many orders of magnitude off | The noise output is not A/√Hz. Check the sense source and the CCVS in the generated `tbn_*.cir`. |
| Very slow runs | Raise `n_jobs` (one run per L in parallel). Each run uses `[simulator] threads` OpenMP threads (default 1, written as `set num_threads`); for a one-transistor testbench more threads only add overhead. |

## Verification

Run in the IIC-OSIC-TOOLS container (2026.11, ngspice-47) on the two examples; nmos and pmos each.

**Round trip.** Size a device with `gmid_plot.size_device` (L = 0.5, 0.13/0.15 and 1 µm; gm/Id = 8 to 15), then simulate a separately written netlist of the device at the returned W and VGS, with plain sources and no rewriting. At W = the reference W, ID, gm/Id and gds agree to 0.00 %, Cgg agrees with the AC measurement as above, and SID agrees with a standalone `.noise` within 0.6 % at 1 Hz to 1 GHz (the rest is interpolation from the coarser noise grid). For IHP the noise also matches PSP's own op-point noise densities, `sid + sfl/f`, to 0.00 % at low frequency.

**Other checks.** `gmid_check.py` passes both IHP LUTs. The gm/Id peak is 24 to 32 S/A (n = 1.2 to 1.6) on all four LUTs.

### What the PDKs need from you

These are properties of the models, not of the script, and the HSPICE flow would show them too:

- **Width does not scale linearly.** The LUT scales everything from the reference W. Current density at a fixed VGS (L = 0.5 µm, moderate inversion), relative to W = 1 µm:

  | Device | W = 0.5 µm | 2 µm | 5 µm | 10 µm |
  |---|---|---|---|---|
  | SKY130 nfet_01v8 | 1.21 | 1.10 | 1.34 | 1.40 |
  | SKY130 pfet_01v8 | 3.0 | 0.46 | 0.19 | 0.14 |
  | IHP sg13_lv_nmos | 0.98 | 1.07 | 1.25 | 1.46 |
  | IHP sg13_lv_pmos | 1.04 | 0.95 | 0.90 | 0.88 |

  Sizing a 5 µm device from a 1 µm LUT missed ID by +27 % (SKY130 nfet), −52 % (pfet), +29 % (IHP nmos) and −10 % (IHP pmos). **Set the testbench W to about the width you will use**, or make one LUT per width range. SKY130's models are binned in W and L, and its wrapper shifts the threshold with W; PSP models the STI edge devices separately.
- **SKY130 devices as xschem netlists them have series resistance.** xschem's SKY130 symbols write `nrd = nrs = 0.29/W` (the model wrapper's own default is 0.14/W). With the model's sheet resistance (nfet 89.1/W + 443.5 Ω/sq, about 530 Ω/sq at W = 1 µm; pfet 361/W + 1489, about 1850 Ω/sq) that is about 150 Ω (nfet) and 540 Ω (pfet) at W = 1 µm in series with the source and the drain, on internal nodes. The resistance falls as 1/W while gm grows with W, so wider devices are degenerated about as much. The probes read the inner device, while ID and the noise are terminal quantities. At L = 0.15 µm and VDS = 0.9 V:
  - GM and GDS are 0.4 / 4.5 / 8 % above the terminal values at gm/Id = 20 / 10 / 5 (up to 40 % at VDS = 0.1 V);
  - CGG is 0.2 to 4 % above the terminal AC value in moderate inversion and up to about 6 % in strong inversion;
  - the input-referred noise √SID/GM therefore comes out 4.5 % (gm/Id = 10) to 10 % (gm/Id = 5) low.

  `gmid_check.py` reports the resulting VGS offsets (up to about 30 mV at gm/Id = 5 at L = 0.15 µm, under 2 mV at L = 4 µm). The gap shrinks with L, as gm·R<sub>S</sub> falls. IHP's wrapper has no series resistance, and its probes equal the terminal values.

  The LUTs keep this convention on purpose. ID, VGS and the noise are what the circuit sees at its pins; GM, GDS and CGG are those of the device inside the resistors. A testbench with `nrd = nrs = 0` would instead describe a device that neither the schematic nor the layout has. For short-L devices in strong inversion (gm/Id below about 10), allow 5 to 8 % on gm and confirm the sizing in simulation. A layout extracted with Magic has no `nrd`/`nrs` on its devices, so post-layout simulations use the wrapper's default of 0.14/W, about half the schematic's series resistance: at short L in strong inversion, extracted devices show slightly more gm than in the schematic (before the wiring parasitics).
- **SKY130 pfet_01v8 at L ≤ 0.18 µm has a subthreshold hump.** gm/Id falls from 24 to 14 S/A, rises back to about 15, then falls again (an edge device that turns on first). gm/Id of about 14 to 15.5 then maps to more than one VSG, which `gmid_check.py` flags. From L = 0.25 µm on the curve is clean.

## Foundry data

SKY130 and IHP SG13G2 are open PDKs, so their example netlists and configs are committed. With a foundry PDK, treat netlists, configs and LUTs as NDA data: the [`.gitignore`](.gitignore) in this folder keeps out `config.txt`, `luts/`, `gmid_runs/` and the ngspice outputs.
