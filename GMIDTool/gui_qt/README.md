# gm/Id Explorer: Qt GUI

A faster, VS Code–styled version of `gmid_gui.py`. It reads the same LUTs from `gmid_char.py` and shows the same inputs, plots and operating-point table. The original GUI and scripts in the repository root are unchanged.

```bash
python3 gui_qt/gmid_gui_qt.py                      # every .npz in ./luts
python3 gui_qt/gmid_gui_qt.py luts/nch_TT_27C.npz  # specific files or folders
```

![Device explorer: bias controls and operating point in the side bar, six live plots on the right](../docs/screenshots/explorer.png)

*Screenshots use synthetic demo LUTs from a textbook EKV model, not foundry data.*

## What is different from `gmid_gui.py`

| | `gmid_gui.py` (Tk + matplotlib) | `gui_qt/` (Qt + pyqtgraph) |
|---|---|---|
| Lookups per redraw | ~30 ms (one `lookup()` per VDS point and quantity) | ~3–8 ms (vectorized, one gm/Id → VGS solve shared by all quantities) |
| Plot redraw | matplotlib Agg, full figure | pyqtgraph, only the changed items |
| Y axes during a drag | jump to the new range | ease smoothly toward the new range |
| Sliders | ttk.Scale | 4000-step sliders that jump to the click and drag |
| Theme | default Tk | VS Code Dark+ |

The lookups in `fastlut.py` follow the same rules as `gmid_plot.lookup()`: bilinear in L and VDS, the leakage floor, the branch past the gm/Id peak, and strictly decreasing gm/Id. They agree with `gmid_plot.size_device()` to about 1e-14.

## Install on AlmaLinux 8 / 9

1. **Python 3.8 or newer.** AlmaLinux 9's `python3` (3.9) works. On AlmaLinux 8, the default `python3` is 3.6, so install a newer one:
   ```bash
   sudo dnf install python3.11 python3.11-pip
   ```
2. **X11 libraries Qt needs.** A desktop install usually has these already:
   ```bash
   sudo dnf install libxkbcommon-x11 xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil
   ```
3. **Python packages** (no root needed):
   ```bash
   python3 -m pip install --user -r gui_qt/requirements.txt
   ```
   Use `python3.11 -m pip …` and `python3.11 gui_qt/gmid_gui_qt.py` if you installed 3.11.

PyQt5 is recommended. The GUI also runs on PyQt6 or PySide6 (pyqtgraph picks whichever is installed; set `PYQTGRAPH_QT_LIB=PyQt5` to choose), but Qt 6 also needs `mesa-libEGL`, and it was about 2× slower in testing.

## Using it

- **Tabs** hold the loaded LUTs. Open more with **+** or Ctrl+O, or drop `.npz` files on the window. Ctrl+W closes the current one.
- **Side bar** (Ctrl+B to hide): device info, the L / gm/Id / ID / VDS controls, and the operating-point table. **Copy results** (Ctrl+Shift+C) puts the table on the clipboard.
- **Text boxes** take SPICE notation, then Enter: `20u`, `1.5m`, `440mV`, `100n`. `M` is milli and `meg` is 10⁶. For L, a bare number is in µm and a number with a prefix is in metres (`100n` = 0.1 µm).
- **Plots:** the title and the operating-point value sit under each plot; hovering shows the curve value under the cursor at the top of that plot. Wheel or drag to zoom and pan. Double-click to follow the data again. Right-click → Export for PNG, SVG or CSV.
- The **status bar** turns red while the requested gm/Id cannot be reached at the chosen L and VDS.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Could not load the Qt platform plugin "xcb"` | Install the X11 libraries in step 2. Run with `QT_DEBUG_PLUGINS=1` to see which library is missing. |
| Blank or black window over `ssh -X` | `export QT_X11_NO_MITSHM=1` before starting. |
| `No module named PyQt5` / `pyqtgraph` | Install with the same Python you run the GUI with (`python3.11 -m pip …`). |
| `ImportError: libEGL.so.1` | You are on PyQt6/PySide6: `sudo dnf install mesa-libEGL`, or use PyQt5. |

## Circuit designer

The second button in the activity bar (or Ctrl+2) opens the circuit designer: gm/Id sizing for whole circuits instead of one device. Ctrl+1 goes back to the device explorer.

It is a second view in the same window, not a separate program: both views share the loaded LUTs and the status bar.

![Circuit designer: two-stage Miller OTA with a PMOS input pair, its device table and Bode plots](../docs/screenshots/designer_two_stage.png)

| Folded-cascode OTA | Wide-swing cascode mirror |
|---|---|
| ![Folded-cascode OTA in the circuit designer](../docs/screenshots/designer_folded_cascode.png) | ![Wide-swing cascode mirror in the circuit designer](../docs/screenshots/designer_wide_swing_mirror.png) |

**Topologies** (one tab each): simple (1T) current mirror, wide-swing cascode mirror, cascode mirror, folded-cascode OTA, rail-to-rail folded-cascode OTA, telescopic OTA and two-stage Miller OTA.
- **Mirror type** (mirrors): NMOS (sink) or PMOS (source).
- **Input pair** (OTAs): NMOS or PMOS. The schematic flips so VDD stays on top. The rail-to-rail OTA always has both.
- **Output** (folded cascode and telescopic):
  - *Fully differential*: the CMFB loop that sets the output CM is not modelled.
  - *Single-ended, wide-swing mirror*: a wide-swing cascode current mirror converts the two branches to one output. On the folded cascode it ends the folding branches (M9,10 gates on node X, the drain of M7; M7,8 on the bias Vbn2). On the telescopic it is the load (M7,8 gates on node X, the drain of M5; M5,6 on Vbp2). Node X and the mirror-side cascode sources carry the mirrored half of the signal, and the left one sits inside the mirror's own feedback loop. The output DC sits at node X.
- The two-stage OTA is single-ended.
- **Rail-to-rail folded cascode** (complementary inputs): an NMOS pair M1n,2n (tail M0n) folds into the top nodes (drains of the PMOS sources M3,4) and a PMOS pair M1p,2p (tail M0p) folds into the bottom nodes (drains of the NMOS sinks M9,10). M1n and M1p share Vin+, so their signal currents add: Gm = gm1n + gm1p where both pairs conduct. Branch currents: I1n and I1p (pairs) and I2 (cascode branch at the op point), so M3,4 carry I1n + I2 and M9,10 carry I1p + I2. The same two output builds as the folded cascode are offered.
  - **Op point.** VDS0n sets the input CM, Vicm = VDS0n + VGS1n, and with the constraints on, M0p gets VSD0p = VDD − Vicm − VSG1p. Choose VDS0n so that both pairs conduct. All the table and gain numbers are at that point, where Gm is largest, so it gives the highest GBW and the lowest phase margin across the CM range. *Near the rails* lists Gm, GBW and slew rate when only one pair conducts.
  - **Gm vs Vicm plot.** Each pair is solved from the LUT at every input CM, with its tail at the op-point gate bias and its drains at the op-point folding-node voltages, so tails dropping into triode show up as they really happen. The plot shows Gm and, dashed, gm1n and gm1p. Without a Gm-control circuit (not modelled), Gm in the overlap is about twice the value near either rail.
  - **Input CM range.** The union of the NMOS range [Vov0n + VGS1n, VDD − VSD3 − Vov1n + VGS1n] and the PMOS range [VDS9 + Vov1p − VSG1p, VDD − Vov0p − VSG1p], plus the region where both pairs conduct. Below **VDD,min = VGS1n + VSG1p + Vov0n + Vov0p** a gap opens between the two ranges where neither tail is saturated, and it is shown in red (or explained in the error line when the PMOS tail cannot be sized). Gm dips in the gap but need not reach zero, because Vdsat = 2/(gm/Id) is a conservative edge. The Gm vs Vicm plot shows the actual dip.
  - **Small signal.** The two pairs reach the output through different folding nodes, so the response is a sum, not a product of poles: roughly Vod/Vid ≈ (kt·gm1n·Ht + kb·gm1p·Hb)·Zout, with Ht and Hb the top and bottom folding-node poles. The Bode plot itself comes from the nodal solve described under *Performance*.
  - **Slew rate** is computed from KCL with a cascode cut off when it would need negative current. Single-ended, the full (2·I1n + 2·I1p)/Cout needs I2 ≥ I1n + 2·I1p. Fully differential, it needs I2 ≥ max(I1n, I1p).
  - **What moves with Vicm.** The cascode branch current is not constant: once the NMOS pair turns off, M5–M8 carry I1n + I2 and the bottom sinks carry I1n + I2 + I1p. The mirror follows that in the single-ended build. In the fully differential build, the CMFB is assumed to trim the bottom sinks.
  - **Body effect** is not modelled. In mid-CM the pairs' sources sit away from their bulks, so the LUT underestimates VGS1n and VSG1p.
- **Bias** (wide-swing mirror): how the cascode gate voltage Vb is made.
  - *Single diode (M5)*: Vb = VGS5. Pick M5's gm/Id and L so that Vb sits in the window shown under Performance.
  - *Sooch (M5 triode + M6)*: a diode-connected M6 stacked on M5, with both gates on Vb. M5's drain is one VGS6 below its gate, so M5 always runs in triode, and Vb = VGS6 + VDS5. With M6 matched to M3 and M4 (same gm/Id, L and current density), M1 and M2 get exactly the VDS that M5 drops (VDS1 = VDS2 = VDS5). So you set **VDS5** to the VDS you want on M1/M2 (Vdsat plus some margin). M5's gm/Id, and with it W5, is then derived from VGS5 = Vb. Performance lists VGS6 − VGS3 (the VDS1 − VDS5 mismatch), the M1 margin, and (W/L)6/(W/L)5. That ratio is 3 for the square law at zero margin and grows with margin (about 4 to 5 is typical).
  - *Resistor in reference (R)*: self-biased, with no bias branch. Iref enters at Vb (the M3/M4 gates) and flows through R into M3's drain, which is the M1/M2 gate node. So Vb = VGS1 + Iref·R and VDS1 = VGS1 + Iref·R − VGS3. You set **VDS1** to the VDS you want on M1/M2, and R = (VDS1 + VGS3 − VGS1)/Iref is derived. Performance lists R, Iref·R, the R window that keeps M1, M2 and M3 saturated, and how far R can move (−/+ %) before a device leaves saturation. Below the window M1/M2 drop out; above it M3 does, because VDS3 = VGS3 − Iref·R. The scheme saves the bias branch's current, but nothing tracks R's absolute tolerance (unless Iref is made with a matched resistor) or M3's body effect (which the LUT does not model and which lowers VDS1). Keep margin on both sides. The input node is Vb, so the Iref source has Iref·R less headroom than with the other two biases.

**Technology:** pick the NMOS and PMOS LUT from the files open in the explorer. LUTs whose `TYPE` says `nmos`/`pmos` are picked automatically.

**Per-transistor bias points.** Every transistor, or matched pair such as `M1,2`, has its own gm/Id, L, ID and VDS:
- double-click a cell in the device table and type a value (`20u`, `1.5m`, `100n`), or
- select a row (or click the device in the schematic) and use the sliders under **Selected device**.

The table shows what follows for each device: VGS, Vdsat (the LUT's VDSAT if it has one, else 2/(gm/Id) but at least 4·UT, since weak inversion needs a few UT to saturate), the saturation margin VDS − Vdsat (yellow below 50 mV, red below 0), W, W/L, gm, ro, gm·ro, fT and Cgg. The schematic shows W/L in µm next to each device.

**Apply topology constraints** (on by default):
- **Currents follow KCL.** Each ID is a sum of branch currents (`I1`, `I2`, `Iref` …), editable under *Branch currents*. Editing any ID moves the branch current it belongs to, and every device tied to it follows. For example, the tail of an OTA is `2·I1`, and the folding sources of the folded cascode are `I1 + I2`.
- **VDS set by the circuit** is computed and shown in italics: diode-connected devices (VDS = VGS), devices under a cascode gate (VDS = Vgate − VGS), and the device that closes a supply stack (VDD minus the rest). Hover a cell to see the rule.
- **gm/Id set by the circuit**, for a device whose VGS is fixed by its connections (the Sooch triode M5, VGS5 = Vb), is solved from the LUT and shown in italics too. A device biased in triode on purpose shows its negative margin in grey instead of red.

Turn it off to set every value by hand; the constraints you break are then listed as warnings under **Performance**.

**Performance** (side bar, Ctrl+Shift+C copies it with the device table):
- Mirrors: Iout at the mirrored gate voltages and the mirror error (M2 is sized as designed, then driven by M1's VGS at its own VDS; cascodes solve the stack), Rout, Vout,min, input and bias voltages (for the wide-swing mirror, the Vb window that keeps M1 and M3 saturated). Plots: Iout and Rout vs Vout from the LUT.
- OTAs: DC gain, GBW, poles (and the Miller zero), unity-gain frequency, phase margin, slew rate, stack headroom, the bias voltages each gate needs, power and, if the LUTs have noise data, input-referred noise. Plots: Bode magnitude and phase. The rail-to-rail OTA adds a third plot, Gm vs input CM.
  - The Bode plot, DC gain, unity-gain frequency and phase margin come from a node-by-node small-signal solve of the whole transistor network at each frequency. The frequency grid starts below the network's slowest exact pole, and the phase is referred to the sign of the DC gain. Every device contributes gm, ro, Cgs and Cgd from its op point (input Cgd feedforward included). The listed poles are hand estimates of the same network, (gm + 1/ro + 1/r_node)/2πC_node for a cascode source and gm/2πCx for the mirror node, to show which node limits. Folded cascode, rail-to-rail and telescopic: **Gm,eff = A0/Rout** is the part of the input pair's signal current that reaches the output. Some is lost at the folding node (or M3's source in the telescopic), k ≈ g′/(g′ + 1/r) with g′ = gm + 1/ro of the cascode. It matters most when the folding current I2 is small. GBW = Gm,eff/2πCout.
  - Two-stage: the solve has Cc from node 1 to the output, in series with Rz through an internal node when Rz is used. Cgd6 sits straight across, as part of M6's model. The rows for p2, the Miller zero, p2/GBW, Rz, the Rz·C1 pole, the mirror pole and the stage gains A1·A2 are hand estimates (Cgd6 lumped into Cc), so A0 can differ slightly from A1·A2.
- OTA common mode, with the overdrive taken as Vov = Vdsat (hover a row for its formula):
  - **Input CM range** and its width. For example, the telescopic range is Vov0 + VGS1 to VDS0 + VDS1 − Vov1 + VGS1.
  - **Vicm (op. point)**, the input CM your VDS values imply; red if it is outside the range.
  - **Output CM range** (differential) or **Output range** (single-ended), the swing, and the output CM/DC operating point; red if it is outside its range.
- Two-stage OTA: Cc and an optional nulling resistor (none, 1/gm6, or the value that puts the zero on the hand-estimate p2). The hand rows count Cgd6 as part of Cc; the nodal solve keeps it straight across node 1 and the output. With Rz, an **Rz·C1 pole** row shows the pole it adds, flagged below 3·GBW. With Rz = 1/gm6 the zero moves to infinity only in the hand model: Cgd6 leaves a ± zero pair near gm6/2π√(Cc·Cgd6), which the row shows. In the full network Rz also moves p2, so "cancel" is approximate (typically 0.6–1× of the true p2); the Bode plot shows the actual result. With Cc = 0 the Rz modes do nothing. Slew rate is min(I5/Cc, I7/(C2 + Cc)), the second term being the edge where M7 alone drives the output. Plus the systematic offset (VGS6 vs VDS3) and the VGS match of M5 and M7, which share a bias line.

Pole estimates and the nodal solve use the LUT's Cgs/Cgd. If only Cgg is stored, Cgs ≈ 0.8·Cgg and Cgd ≈ 0.1·Cgg (if one of the two is stored, the other is Cgg minus it). With no capacitance data at all, only the external capacitors (CL, and Cc in the two-stage) are counted, and the unity-gain frequency and phase margin are flagged as optimistic. Junction capacitances and body effect are not in the LUTs, so expect real poles to be somewhat lower; treat the numbers as hand-analysis estimates to check in simulation. The engine is `circuits.py` (numpy only) and the view is `design_view.py`.
