# gm/Id Characterization with Cadence Spectre

This folder is the Spectre port of [`gmid_char.py`](../gmid_char.py). It runs DC sweeps (and, optionally, noise analyses) on a testbench netlisted from Cadence ADE and writes the **same LUT format** as the HSPICE flow. So the sizing and plotting tools in the repository root work on its output unchanged:

| Tool | Use |
|---|---|
| `cadence/gmid_char.py` | Characterize with Spectre and write `luts/<device>_<corner>_<temp>C.npz` |
| [`../gmid_plot.py`](../README.md#command-line-sizing) | Command-line sizing and Python API |
| [`../gmid_gui.py`](../README.md#the-gui), [`../gui_qt/`](../gui_qt/README.md) | Interactive explorer and circuit designer |
| [`../gmid_check.py`](../README.md#troubleshooting) | LUT sanity checks |

For the LUT format, the lookup method and the GUI, see the [main README](../README.md). This page only covers what differs for Spectre.

## Requirements

Python 3.8+ with numpy, and `spectre` on `$PATH` (or a full path in the config). scipy is optional: with it the script also writes `.mat` files.

## Quick start

1. **Netlist the testbench** in ADE (*Simulation → Netlist → Create*) and copy the resulting `input.scs` here as `netlist.scs`. It must follow [the contract below](#the-testbench-netlist).
2. **Create your config** from the example and edit it:
   ```bash
   cp config.example.txt config.txt
   ```
3. **Characterize:**
   ```bash
   python3 gmid_char.py config.txt
   ```
4. **Explore and size**, from the repository root:
   ```bash
   python3 gmid_gui.py cadence/luts
   python3 gmid_plot.py cadence/luts/nch_TT_27C.npz --L 0.1 --gmid 14 --id 20e-6 --vds 0.4
   ```

## The testbench netlist

The contract is the same as for HSPICE:

| Device | Gate | Drain | Source = bulk |
|---|---|---|---|
| NMOS | `vgs` | `vds` | `0` |
| PMOS | `vdd - vgs` | `vdd - vds` | `vdd` |

- `l = L` on every device under test. W and nf are fixed in the schematic.
- `vgs`, `vds`, `vdd` and the length parameter(s) are design variables (Spectre `parameters`). Their names are set in `[netlist]`.
- **Spectre is case-sensitive.** Parameter and instance names in the config must match the netlist exactly (`N0`, not `n0`).
- `vdd` is held fixed, so for PMOS the swept values are VSG and VSD. All voltages in the LUTs are magnitudes.

**Hard-coded supply.** If the netlist writes the PMOS supply as a number (for example `V4 (VDD 0) vsource dc=900m` and `dc=900m-vvgs`) instead of using the `vdd` parameter, the script warns that `param_vdd` is unused. That is fine as long as `[sweep] vdd` equals that number. Otherwise the PMOS VSG and VSD in the LUT are wrong.

### What the script changes

The script writes a new netlist for each run into `workdir`. Your file is never modified.

**Removed:**
- Your analyses (`dc`, `ac`, `tran`, `noise`, `info`, `sweep { … }`, `montecarlo`, `alter`, …) and `save` statements.
- Definitions of the swept parameters from `parameters` lines, including declarations without a value (`parameters vvdd`).
- `include` statements for files listed in `[netlist] skip_include` (default `ade_e.scs`, ADE's encrypted copy of netlist content). An encrypted file can't be edited, so if it re-declares `vvdd` Spectre stops with *No value has been assigned to parameter `vvdd`*.
- `temp`, `save`, `rawfmt` and `rawfile` from `options` statements (for example `saveOptions options save=allpub`).

**Kept:** everything else, including `include … section=…`, `simulatorOptions` and `simulator lang=spice` sections. Analyses and `.param` definitions inside SPICE sections are removed too.

**Added at the top:**
```
gmid_opts options temp=<temp> save=selected
include "<lib>" section=<corner>          // only if [process] lib is set
parameters len_n=<L>u len_p=<L>u vvgs=0 vvds=0 vvdd=<vdd>
```

**Added at the end:** one `save <instance>:<probe> …` statement, then one `alter` of the VDS parameter and one `dc param=<vgs>` sweep for each VDS point:
```
save N0:id N0:gm N0:gds … P0:cgs
gmid_a000 alter param=vvds value=0
gmid_dc000 dc param=vvgs start=0 stop=0.9 lin=900
gmid_a001 alter param=vvds value=0.01
…
```

Spectre runs as:
```bash
spectre <args> -format psfascii -raw <tag>.raw =log <tag>.log -I<netlist dir> <tag>.scs
```
Spectre writes one PSF ASCII file per analysis (`<tag>.raw/gmid_dc000.dc`, …), and the script reads them back. `-I` points at the netlist's folder, so relative `include` paths keep working. Environment variables in include paths (such as `$SPECTRE_MODEL_PATH`) are expanded by Spectre as usual.

## Configuration

`config.txt` has the same layout as the [HSPICE config](../README.md#configuration). The differences:

| Section / key | Spectre version |
|---|---|
| `[simulator] command` | Default `spectre` |
| `[simulator] args` | Extra Spectre arguments, e.g. `+aps` or `+aps +mt=4` |
| `[netlist] file` | Default `netlist.scs` |
| `[netlist] skip_include` | Include files to drop, by file name. Default `ade_e.scs`. Set it empty to keep every include. |
| `[process] lib` | Adds `include "<lib>" section=<corner>`. Leave it empty when the netlist already includes the models, which ADE netlists normally do. `corner` then only labels the output files. |
| `[process] temp` | Replaces `temp=` in the netlist's options |
| `[device] instance` | Spectre instance name. For a PDK device that is a subcircuit wrapper, use the inner device (for example `N0.main`) if `N0:gm` is not saved. |
| `[probes]` | Spectre operating-point names, saved as `<instance>:<name>`: `id`, `gm`, `gds`, `cgg`, `cgs`, `cgd`. Check the names in ADE's *Results → Print → DC Operating Points* if one is missing. |

## Noise characterization

This works like the [HSPICE noise flow](../README.md#noise-characterization), with Spectre syntax:

1. The device's drain is rerouted through a 0 V sense source, `vgmid_sense`. A CCVS, `hgmid_sense … ccvs probe=vgmid_sense rm=1`, copies that current to node `gmid_nout`.
2. Each noise analysis reads `(gmid_nout 0)`, so its output `out` is the device's total drain noise current in A/√Hz.
3. For each VDS point of the noise grid there is one `alter`, then one noise analysis per frequency that sweeps the VGS parameter at that frequency (`noise param=vvgs … freq=<f>`). The DC operating point is recomputed at every VGS.

The result is stored as `SID` (A²/Hz) and `NOISE_F`, exactly as in the HSPICE flow. The `noise check:` line printed after each device is the units check: it should read roughly 0.5 to 3.

**Cost.** One run per device and L, each with (VDS points × frequencies) noise analyses. The defaults (10 mV grid, 1 Hz to 1 GHz at 1 point per decade) give 91 × 10 analyses per run.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `Spectre failed for …` | Open `<tag>.log` in `workdir`. The last lines of Spectre's output are also printed. Usually a model path, section name or netlist error. |
| `SFE-1997: No value has been assigned to parameter 'vvdd'` | Something re-declares the parameter after the script defines it, often an encrypted include. Add that file to `[netlist] skip_include`, or search the netlist and its includes for the name. |
| `Spectre wrote no gmid_dc000.dc` | Spectre ran but skipped the analysis. Look in the log for errors about the `alter` or `dc` statements, or about a parameter name. |
| `no trace 'N0:gm'` | The message lists the traces Spectre wrote. Usually the instance is a subcircuit wrapper (use the inner device, e.g. `N0.main`), or the probe name is not an operating-point parameter of your model. |
| Warning: `param_vdd … is not used` | The supply is hard-coded. See [Hard-coded supply](#the-testbench-netlist). |
| Warning: `instance '…' is not a statement in the netlist` | The instance name does not match. Spectre names are case-sensitive. |
| `noise check` many orders of magnitude off | The noise output units are not A/√Hz. Check that `out` in the `.noise` files is V/√Hz. |

## Foundry data and NDA

As in the HSPICE flow, do not commit anything derived from the PDK. The [`.gitignore`](.gitignore) in this folder keeps out `config.txt`, `*.scs` netlists, `luts/`, `gmid_runs/` and the Spectre outputs. Check what git will include before you push:

```bash
git status --ignored
```
