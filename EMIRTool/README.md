# EMIRTool

EMIRTool is the tool around the PrimeSim XA EM/IR flow. It has five parts:

- **Preprocessing:** CDL netlist, GDS stream, parasitic extraction, instance file, signal file and vector file, up to six steps in one chain.
- **XA run:** the simulation deck, the time windows in the RA Tcl file, the start of `xa` and the check of what it leaves.
- **Waves:** a plot of the supply currents of the initial run, to choose the time windows.
- **Results:** a map of the EM and IR-drop violations of a run, with the metal layers to highlight.
- **Files:** an editor for the text files of the blocks, such as stimulus, SPICE deck and `ra.ratcl`.

By default the parasitic extraction is a plain one, without a config file. The EM/IR flow needs the power SPF file: [switch the config file on](#switch-of-the-config-file). The config file `emir.cfg` is made by the engineer and is expected at the top of the work area; EMIRTool [never writes it](#the-config-file).

The window has one tab for each part. The command line runs the steps of the first two from the same setup file and checks the files that **Waves** and **Results** read; it has nothing for **Files**. Every step is judged from the files it leaves.

**Workflow in the window**

1. Start `python3 emir.py` in the work area and select library and cell; the EMIR folder [follows the cell](#directories). For the EM/IR flow, check the box **Give the config file (power SPF file)** in the step **Parasitic extraction**.
2. On the tab **Preprocessing**, check the steps to run, fill in their forms and press **Run steps**. The verdict is `PREP PASS`, `PREP FAIL` or `PREP UNVERIFIED`.
3. On the tab **Run**, fill in the form, check **Text waveform file** and start the **Initial run**.
4. On the tab **Waves**, press **Load**, drag across the peak of the supply current and press **Add window to Time windows**.
5. On the tab **Run**, uncheck **Text waveform file**, select **EM/IR run** and press **Run XA**. The verdict is `RUN PASS`, `RUN FAIL` or `RUN UNVERIFIED`.
6. On the tab **Results**, select a result table of the run and press **Load**. Click a layer to highlight it.

To look at result tables only, without a setup and from any folder, start [the results viewer on its own](#the-results-viewer-on-its-own): `python3 <path>/EMIRTool/emirview.py`.

The tab **Files** is for the input files of the blocks at any time in between: select a file, edit it, press **Save**. **New file…** and **Rename…** are there too.

![Preprocessing tab, step Parasitic extraction, after a passing chain with the stubs](docs/screenshots/prep_extraction.png)

**Status:** tested on synthetic data with stubs in place of `xcalibre`, `vcd2vec` and `xa`. The engineer has tested an earlier version on the server (2026-12-23); version 0.17.0 has not run there yet, the tab **Waves** has never read a waveform file of `xa` and its layout is [not confirmed](#the-waveforms), the tab **Results** and the viewer on its own have never read a file of a real run, and the tab **Files** has edited, created and renamed synthetic files only. The switches of `xcalibre`, the switches and parameters of `vcd2vec`, and part of the XA commands, come from the engineer's description of the flow (2026-12-22) and are unchecked. The engineer has confirmed the output switches of the CDL and GDS steps, the corners, folder and name of the SPF files, when the extraction gets the config file, and that `xcalibre` does not rewrite an existing file (2026-12-23); `python3 emir.py --unchecked` lists what is left. See [First run on the server](#first-run-on-the-server).

## Contents

- [Directories](#directories)
- [Requirements and installation](#requirements-and-installation)
- [Quick start](#quick-start)
- [The window](#the-window)
- [The preprocessing steps](#the-preprocessing-steps)
- [The config file](#the-config-file)
- [The XA run](#the-xa-run)
- [The waveforms](#the-waveforms)
- [The results](#the-results)
- [The results viewer on its own](#the-results-viewer-on-its-own)
- [The files of the blocks](#the-files-of-the-blocks)
- [Checks and step statuses](#checks-and-step-statuses)
- [Command line](#command-line)
- [Files written by the tool](#files-written-by-the-tool)
- [Verification status and limitations](#verification-status-and-limitations)
- [First run on the server](#first-run-on-the-server)
- [Troubleshooting](#troubleshooting)
- [Files and development](#files-and-development)

## Directories

EMIRTool works with the work area and three folders, by default all in the work area: the verification folder, the libraries folder and the EMIR folder. The EMIR folder of a new setup is the block folder of the cell, `emir_runs/<cell>`; the tab **Files** shows all block folders. The assumptions below are the [open questions](#verification-status-and-limitations) 12 to 16.

```text
<work area>/                         .../workareas/<user>
  verification/                      made by xcalibre -config, run outside EMIRTool
    CDLOUT/<cell>.cdl                step CDL netlist
    STREAMOUT/<cell>.gds             step GDS stream
    LPE_RUNS/<cell>_<yyyymmdd>/      step Parasitic extraction, made by xcalibre, one per run date
      <cell>_<corner>_<temp>C.spf        SPF file, by default
      <cell>_<corner>_<temp>C.pwr.spf    power SPF file, with the config file
  versic_libs/                       design libraries; only folder names are read
    <library>/<cell>/<view>/         schematic, layout, ...
  emir_runs/                         block folders; shown by the tab Files
    <cell>/                          one per block, named after its cell: the EMIR folder of a new setup
      xa.cfg   ra.ratcl              files of the engineer
      stimulus, models file, <cell>.vcd, <cell>.pins.sig
      I0.subckt   <cell>.sig   <cell>.vec
      <cell>_<mode>.sp               deck
      <mode>/<cell>/run001/          results of xa
  emir.cfg                           config file of the extraction, made by the engineer; EMIRTool never writes it
  <rule file>                        sourced by ra.ratcl, made by the engineer
  emirtool.json   emirtool_runs/     setup and records of EMIRTool
```

| Command | Starts in | Basis |
|---|---|---|
| `xcalibre -cdl`, `-gds`, `-lpe` | verification folder | typed in `verification`, and `LPE_RUNS` lies in it (engineer's statements of 2026-12-23) |
| `vcd2vec` | EMIR folder | assumption; the instance, raw pin, signal and vector files are kept there |
| `xa` | EMIR folder | a folder of its own beside `verification`, with the block folders `emir_runs/<block>`: reported by the engineer (2026-12-23) |

**Settings for the work area of the engineer.** `emir.cfg` and the rule file are at the top of the work area, the inputs of a run in its block folder. The table gives the settings for this layout. A new setup has the values of the first two rows already. The statements are the engineer's of 2026-12-23. The settings were tried with the stubs only, not on the server.

| Setting | Value | Reason |
|---|---|---|
| Field **Config file** (`cfg_file`), form **Parasitic extraction** | `emir.cfg`, the default | "xcalibre is typed in verification. the emir.cfg is still at the top of the workarea", and after `-cfg` the engineer types "-cfg emir.cfg, that's all". The text of the field goes to `-cfg` as typed, and EMIRTool expects the file at the top of the work area. It does not write the file: see [The config file](#the-config-file) |
| Field **EMIR folder**, above the tabs | `emir_runs/{cell}` | "xa is started in emir_runs/<block>", and the block has the name of the cell. It is the value of a new setup. A saved setup keeps its own value: type the new one once |
| Line `source` in `ra.ratcl` of the block | `source ../../<file>` | the rule file is two levels above the block folder |

- **Files of the extraction:** EMIRTool is started in the work area, `xcalibre` in the verification folder. The step `cdl` writes with `-s` into `verification/CDLOUT`, the step `gds` with `-l` into `verification/STREAMOUT` (engineer's statement of 2026-12-23).
- **SPF file and power SPF file:** `xcalibre -lpe` makes the folder `LPE_RUNS/<cell>_<yyyymmdd>` in the verification folder and chooses the file name. EMIRTool never names these files, it finds them: see [Power SPF file](#power-spf-file).
- **Libraries folder:** EMIRTool lists the names of the folders in it for **Library** and **Cell**. It opens no file there and writes nothing. The field is optional; without the folder, both names are typed.
- **Another layout:** the fields **Verification folder**, **Libraries folder** and **EMIR folder** take any path, relative to the work area or absolute. `.` stands for the work area itself. Every file field takes an absolute path as well.
- **Paths in the deck and in the `xa` command** are relative to the EMIR folder, for example `../../verification/CDLOUT/mycell.cdl` from `emir_runs/mycell`. A file outside the work area is named by its absolute path. So is every file outside the EMIR folder when the verification folder is the work area itself.
- **Verification folder:** it must exist with the folders in it. The engineer runs the technology config (`xcalibre -config`) by hand, once per work area, outside EMIRTool (engineer's decision of 2026-12-23). EMIRTool creates neither this folder nor a folder in it.
- **Block folders:** each block to run has a folder `emir_runs/<block>/` with the stimulus, the SPICE deck, `ra.ratcl` and every other input of that block or run. "yes, each block folder is named after its cell": `<block>` is the name of the cell (engineer's statements of 2026-12-23). The tab [Files](#the-files-of-the-blocks) shows and edits these files. The name `emir_runs` is fixed.
- **Placeholders of the EMIR folder:** `{cell}` and `{lib}` are replaced by the names above the tabs; the field and the setup file keep the text as typed. The run folder, all paths seen from it, **Last run** in the tabs **Waves** and **Results** and the block selected in the tab **Files** then follow the cell. One setup file serves every block. Selecting a block in the tab **Files** does not change the cell.
- **Empty cell:** with `{cell}` in the field there is no EMIR folder until a cell is selected. This is a problem of the XA run and of the last three steps; `emir_runs` itself is never used. The same holds for `{lib}` and the library. A name that is `.`, `..` or holds a `/` is a problem too.
- **Rule file not found:** the field **RA Tcl file** gets, in the mode EM/IR run, the warning "run.ratcl: the sourced file … is not found from the EMIR folder". The warning does not block the run. A name with `$` or `[` is not checked.
- **Missing EMIR folder:** the last three preprocessing steps create it with the first file they write, so a wrong cell name makes a folder `emir_runs/<that name>`. The XA run needs the folder to exist and makes none.
- **Setup files of the versions before 0.13.0** keep their EMIR folder, also an empty one; for 0.1.0 and 0.2.0 see the last item. Type `emir_runs/{cell}` into the field once.
- **Setup files with the step `config`** (0.2.0 to 0.3.4) load as before. The section `config` is dropped, and one note says so when the step was selected.
- **Setup files with the former default `{cell}.pwr.spf`** of the power SPF file (up to 0.5.0) get the new default, and one note says so. Any other value is kept.
- **Setup files of the versions before 0.14.0** held the table of the config file, which is gone. The state of the switch is carried over, and the old file is kept as a copy: see [Change in 0.14.0](#change-in-0140-for-users-of-older-versions).
- **Setup files of version 0.1.0 and 0.2.0** keep their single work directory: the verification folder becomes `.`, and so does an EMIR folder that was empty. Apart from the default of the power SPF file, files and decks stay the same. With a run directory of its own, two things change: `vcd2vec` is started there, with the same files, and a deck written by 0.2.0 is asked about once, because the hashes are now kept in the work area.

## Requirements and installation

| Component | Requirement |
|---|---|
| System | Linux, with `bash` for the setup script |
| Python | 3.8 or newer, with its standard modules `venv`, `zlib` and `ssl` (`ssl` not for an offline installation). Use 3.9 to 3.12 for the tabs **Waves** and **Results**: `numpy` 2.0.2 has wheels for these versions only. With 3.8 the installation of the packages fails, above 3.12 pip has to compile numpy |
| Packages for the window | `PyQt5==5.15.11` and `PyQt5-Qt5==5.15.19` (`requirements.txt`). The versions are exact because PyQt5 5.15.12 does not find its own Qt plugins and must not be installed |
| Package for waveforms and results | `numpy==2.0.2`: the last version for Python 3.9, with a wheel for Python 3.10 on Linux too. Only the tabs **Waves** and **Results**, `--waves`, `--results` and `emirview.py` use it; without it everything else works |
| Packages for the other modes of the command line | none |
| Tools | `xcalibre`, `vcd2vec` and `xa`, each as an executable file or script; PrimeSim XA W-2024.09 is assumed |

Plotting tools that are added to this environment later will need `pyqtgraph`, and with it a Python that has the standard module `ctypes`.

**Home folder.** Install EMIRTool in the home folder: clone the repository, then run the setup script.

```bash
cd ~
git clone https://github.com/emmanestallo/Embedded-Silicon.git
cd Embedded-Silicon/EMIRTool
./setup_emirpy.sh
```

The last line begins with `SETUP PASS`. `<path>` in the rest of this README is then `~/Embedded-Silicon`.

**Aliases.** Add three lines to the start file of the shell, `~/.cshrc` or `~/.bashrc`:

```csh
# ~/.cshrc (csh, tcsh)
alias emirpy 'source ~/Embedded-Silicon/EMIRTool/emirpy/bin/activate.csh'
alias emir 'python3 ~/Embedded-Silicon/EMIRTool/emir.py'
alias emirview 'python3 ~/Embedded-Silicon/EMIRTool/emirview.py'
```

```bash
# ~/.bashrc (bash)
alias emirpy='source ~/Embedded-Silicon/EMIRTool/emirpy/bin/activate'
alias emir='python3 ~/Embedded-Silicon/EMIRTool/emir.py'
alias emirview='python3 ~/Embedded-Silicon/EMIRTool/emirview.py'
```

In a new shell, `emirpy` enables the environment; type it first, once per shell. Then type `emir` in the work area, or `emirview` in any folder with result tables. The aliases were tried under `tcsh` and `bash` on macOS, not on the server.

**Setup script.** `setup_emirpy.sh` creates the Python environment `emirpy` beside the script, installs the packages of `requirements.txt` into it and checks the result. It needs no root and installs nothing outside the environment directory; pip keeps its usual download cache.

**Interpreter.** The script takes the first of `python3`, `python3.13` to `python3.8` on `PATH`, then of the same names in `/usr/bin`, that is 3.8 or newer and has the modules above; `--python EXE` names another one.

```bash
source setup_emirpy.sh        # bash or zsh: install, check, enable the environment in this shell
./setup_emirpy.sh             # any shell, also csh and tcsh: install, check, print how to enable it
```

In a new shell, enable the environment again before starting EMIRTool:

```bash
source <path>/EMIRTool/emirpy/bin/activate          # bash, zsh
source <path>/EMIRTool/emirpy/bin/activate.csh      # csh, tcsh
```

| Option | Meaning |
|---|---|
| `--dir DIR` | environment directory; default `$EMIRPY_DIR`, otherwise `emirpy` beside the script |
| `--python EXE` | interpreter for a new environment; default `$PYTHON`, otherwise the choice described above. A named interpreter is never replaced by another one |
| `--wheels DIR` | install from the wheel files in `DIR`, without network access |
| `--recreate` | remove the environment and build it again; only a directory with a `pyvenv.cfg` is removed |
| `--test` | run the unit tests with the environment as the last check |
| `--qt-report` | only the [Qt report](#qt-report), with the existing environment; nothing is installed |
| `-h`, `--help` | usage text |

Each check prints one line, `PASS|FAIL|SKIP <check> got <...> expected <...>`. The last line is `SETUP PASS` or `SETUP FAIL` with the first failed check. The exit code is 0 for pass, 1 for fail and 2 for a usage error.

| Check | Passes when |
|---|---|
| `python.version` | the interpreter is 3.8 or newer |
| `python.modules` | the interpreter can import `zlib` and, without `--wheels`, `ssl`. A missing `ctypes` gives a note only |
| `venv.python` | the interpreter of the environment runs |
| `venv.activate` | enabling the environment selects its own `python` (fails after the directory was moved) |
| `pip.install` | all packages of `requirements.txt` are installed |
| `pip.check` | `pip check` reports no broken requirement |
| `import.PyQt5` | the package can be imported, and its version, shown in the line, is the one of `requirements.txt` |
| `package.PyQt5-Qt5` | the installed version is the one of `requirements.txt`. The package holds the Qt libraries and has no module to import |
| `import.numpy` | the same for numpy, which reads the waveform and result files |
| `qt.plugins` | Qt looks for its plugins inside the PyQt5 package, and the folder `platforms` there holds a file; the line shows the path |
| `qt.offscreen` | a Qt application starts without a display |
| `qt.display` | a Qt application starts on the display of the shell; `SKIP` when `DISPLAY` is not set |
| `emirtool.tests` | the unit tests pass (only with `--test`) |

The `qt` checks start Qt the way the window does. The text `library path corrected` in the line of `qt.offscreen` or `qt.display` means that the shell leads to another Qt and that EMIRTool corrects this for its window, see [Environment of the window](#environment-of-the-window). When one of these two fails, the script prints the [Qt report](#qt-report) below it.

`SETUP PASS` names the versions of Python, PyQt5, PyQt5-Qt5, numpy and PyQt5-sip. PyQt5-sip is not in `requirements.txt`: pip selects a version that fits PyQt5 and the Python in use.

**After a change of `requirements.txt`,** run the script again. It updates the existing environment in place.

**Offline installation.** Download the wheel files on a machine with network access that has the same platform and the same Python version, then copy the directory to the server:

```bash
python3 -m pip download pip -r requirements.txt -d wheels     # with network access; pip itself is included
./setup_emirpy.sh --wheels wheels                         # on the server
```

**Installation without the script,** into an environment made by hand. Nothing is installed outside its folder:

```bash
python3 -m venv emirpy
emirpy/bin/python -m pip install -r requirements.txt
```

**X11 libraries.** A desktop installation usually has the libraries Qt needs. On AlmaLinux 8/9 they are:

```bash
sudo dnf install libxkbcommon-x11 xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil
```

**Environment.** The commands inherit the environment of the shell that starts EMIRTool. Load the tool setup that `xcalibre`, `vcd2vec` and `xa` need before starting it. Variables for `xa` alone can be set on the tab **Run**.

### Environment of the window

A tool setup often sets `LD_LIBRARY_PATH` to a directory with another Qt 5. PyQt5 then loads libraries of two Qt versions, and the window does not open. On Linux, EMIRTool corrects this for its own window and leaves the shell and the tools as they are.

| Process | Environment |
|---|---|
| Window | the Qt directory of PyQt5 is first in `LD_LIBRARY_PATH`, the rest of the variable follows; every other variable stays |
| `xcalibre`, `vcd2vec`, `xa`, the steps inside EMIRTool, the file manager | the original environment of the shell |
| Command line (`--prep`, `--run` and the other modes) | the original environment; nothing is changed |

- **When:** only if `LD_LIBRARY_PATH` is set and does not begin with the Qt directory of PyQt5 already. A PyQt5 of the Linux distribution, which uses the Qt of the system, is left alone.
- **How:** `LD_LIBRARY_PATH` is read at the start of a process. EMIRTool therefore starts itself once more, in the same process and with the same command line, before it loads Qt. The first line of the console log of the window says what was changed.
- **Run tab:** `$LD_LIBRARY_PATH` in the field **Environment** stands for the original value.

The variable `EMIRTOOL_QT_ENV` in the shell selects another variant:

| Value | Effect |
|---|---|
| `libs` | the correction above (default) |
| `keep` | nothing is changed |
| `clean` | as `libs`, and `QT_PLUGIN_PATH` and `QT_QPA_PLATFORM_PLUGIN_PATH` are removed for the window |

Any other value gives a message, and `libs` is used.

### Qt report

When the window does not open, the report shows what Qt finds on the machine. It opens no window, needs no display and changes nothing. Run it in the shell in which the window failed:

```bash
python3 <path>/EMIRTool/emir.py --qt-report          # with the environment emirpy enabled
<path>/EMIRTool/setup_emirpy.sh --qt-report          # the same without enabling it
```

- **First part:** versions, a line when this release of PyQt5 is known to be unusable, the directories of PyQt5, and the variables that lead to another Qt.
- **Second part:** for each variant `keep`, `libs` and `clean`, where Qt looks for its plugins, which Qt libraries are loaded, and whether Qt starts. After a failure, up to 12 lines name the directories searched and the files refused.
- **Last line:** the variants that start Qt, and the one the window uses. The exit code is 0 when that one starts, otherwise 1.
- **What to do:** when another variant starts, set `EMIRTOOL_QT_ENV` to its name before starting EMIRTool. When none starts, send the complete text to the developer.
- **Content:** the environment directory is written as `<env>`, the home directory as `~`, the display as `<display>`. Entries of `LD_LIBRARY_PATH` without a Qt are only counted. Other paths appear as they are: read the text before sending it.

## Quick start

1. **Start:** in the work area (`.../workareas/<user>`), run one of the two commands below. EMIRTool stays in its own folder and is not copied into the work area; `<path>` is the directory that holds `EMIRTool`.

   ```bash
   python3 <path>/EMIRTool/emir.py                                      # with the environment emirpy enabled
   <path>/EMIRTool/emirpy/bin/python <path>/EMIRTool/emir.py            # without enabling it
   ```

   With the [aliases](#requirements-and-installation): `emirpy`, then `emir`.

2. **Design:** select **Library** and **Cell** from their lists, or type them. **EMIR folder** shows `emir_runs/{cell}` and follows the cell; type this text once when a saved setup holds another one. The folder `verification` must exist in the work area; when it is missing, run `xcalibre -config` there first.
3. **Config file:** the default run is a plain extraction without it. For the EM/IR flow, check the box **Give the config file (power SPF file)** in the step **Parasitic extraction**. The line below the field **Config file** must read `exists`: the file is made by hand, at the top of the work area.
4. **Result file:** in the same form, keep the default of **SPF file** or **Power SPF file**, which finds the file of the cell, corner and temperature in the form. After a run, the line below the field shows the file and its time. With an empty field the step ends `unverified`.
5. **Run steps** (Ctrl+R) runs the checked steps; the three extraction steps are checked at first. The table shows one row per step; double-click a row for its checks and the end of its console log.
6. **Further steps:** check **Instance file**, **Signal file** and **Vector file** when their inputs are there, then go to the tab **Run** (Ctrl+2).

**Setup file.** All entries are stored in `emirtool.json` in the start directory, 500 ms after each edit. The file is loaded at the next start. A new file is written with the first edit, not before. `python3 emir.py <file>` opens another setup file.

## The window

**Design block.** The two rows above the tabs belong to all of them. The line under each folder shows whether it exists; its tool tip shows the full path. Under **EMIR folder** it is the state of the folder with the names filled in, or `not named` with the reason. The line under **Library** and **Cell** shows how many names were found, or why there is no list.

| Field | Switch | Default | Meaning |
|---|---|---|---|
| Work area | none | directory of the setup file | holds the three folders below and the config file |
| Verification folder | none | `verification` | must exist; the three extraction commands are started here; the CDL, GDS and SPF files are seen from here |
| Libraries folder | none | `versic_libs` | the lists of **Library** and **Cell** are read here; empty: no lists |
| EMIR folder | none | `emir_runs/{cell}` | `{cell}` and `{lib}` are replaced. `vcd2vec` and `xa` are started here; the instance, signal and vector files and all files of the tab **Run** are seen from here. Needed by the last three steps and the XA run |
| Library | `-lib` | empty | library name; list of the folders in the libraries folder |
| Cell | `-cell` | empty | cell name; list of the folders in the library |

- **Selecting a name:** typing shows the names that contain the text, in any case. The arrow or the key Down opens the whole list. Return or a click takes a name over, Esc closes the list.
- **Other names:** a name that is not in the list is accepted as typed. A new library does not change the cell.
- **Reading the folders:** the lists are read at the start, when their folder changes, and each time the whole list is opened.
- **Warnings:** a library or cell that is not in its folder, a cell without the **Schematic view** (step `cdl`) and a cell without the **Layout view** (step `gds`). They never block a run. There are none when the libraries folder is missing or empty.

**Tab Preprocessing.** The list on the left holds the six steps in the order they run. The check box selects a step, the column **Last run** shows its state in this session, and a click shows its form on the right. A form ends with the command of the step, or with the text of the file it writes.

**Tab Run.** The form is on the left. The right side shows the deck, the command and the notes of the run as it would start now.

**Tab Waves.** The files and their signals are on the left, the plot with two cursors and the values are on the right: see [The waveforms](#the-waveforms). The run bar and the log below the tabs are hidden here and on the next two tabs to give the pictures their room; a run that is active goes on, and Ctrl+. stops it.

**Tab Results.** The tables of a folder are on the left, the map with a list of rows is in the middle, the layers and the colours are on the right: see [The results](#the-results).

**Tab Files.** The blocks and their files are on the left, the text is on the right: see [The files of the blocks](#the-files-of-the-blocks).

**Problems.** The badge in the top right corner counts the problems and warnings of the current tab (the tabs **Waves**, **Results** and **Files** have none), and **Run steps** or **Run XA** is enabled when that tab has no problem. An unfinished tab **Run** never blocks the preprocessing. Click the badge for the list; double-click a line to go to its field.

| Control | Tab Preprocessing | Tab Run |
|---|---|---|
| **Run steps**, **Run XA** (Ctrl+R) | save the setup, run the checked steps in order | write the deck, set the time windows, start `xa` |
| **Stop** (Ctrl+.) | stop the running step and drop the waiting ones | stop the run |
| **Commands…**, **Deck…** | commands of the checked steps and texts of the files | command, notes and deck |
| **Run folder**, **Output folder** | directory with `run.json` and the console logs of the cell | output directory of the last run |
| Table | steps of the last chain | runs of this session, newest first |

- **One chain at a time:** while one runs, the first two tabs are blocked for a new run. The status bar names the one that is running.
- **Stop** sends SIGTERM to the process group, and SIGKILL after 5 s. Closing the window during a run asks first, then stops in the same way.
- **Log:** commands, console output with the step as prefix, check lines and verdicts of all tabs, and every file saved, created or renamed in the tab **Files**; the last 5000 lines. It is shown on the first two tabs.
- **Questions before a run:** a file that EMIRTool did not write and other cases listed in [Confirmations](#confirmations) are shown in one question. Result files of the extraction that exist already are shown in [a second one](#existing-result-files). An unsaved text in the tab **Files** is [asked about](#questions-about-unsaved-text) before both. **Cancel** starts nothing.
- **File states:** the lines under the file fields are updated 150 ms after an edit, when a tab is shown, when the window is activated and after a run.
- **Further keys:** Ctrl+1 to Ctrl+5 select the tab, Ctrl+S saves the setup now (on the tab **Files** the [open file](#editing) too), Ctrl+Q closes. Only on the tab **Files**: Ctrl+N makes a [new file](#new-files-and-new-names), F2 renames the selected one. The theme button switches between dark and light.

### Confirmations

| Tab | Case |
|---|---|
| Preprocessing | the instance file or the signal file exists and was not written by EMIRTool |
| Run | the deck file exists and was not written by EMIRTool |
| Run | the output directory already holds files |
| Run | the pins of the instance file differ from the first `.SUBCKT` line of the power SPF file: back-annotation will fail |
| Run | the pins of the instance file differ from the definition of the cell in the netlist: the instance connects the wrong nets, because the simulator binds pins by position |

On the command line, `--force` confirms all of them; without it the run is not started and every item is listed.

#### Existing result files

`xcalibre` does not rewrite an existing file. The engineer's statement of 2026-12-23: "Whenever we run, if there exists an exact spf filename, it will not rewrite it and thus we have to delete the generated files first. This is same even in CDLOUT, STREAMOUT for the .cdl and .gds." A run over an existing file is therefore useless, and EMIRTool asks before it starts one.

![Question before a run whose result files exist](docs/screenshots/prep_overwrite.png)

| Step | File that is looked for |
|---|---|
| `cdl` | the CDL file |
| `gds` | the GDS file |
| `lpe` | the SPF file, or with the config file the power SPF file, with `{date}` as the date of today. The other one of the two and files of other dates, corners and temperatures are not concerned |

- **Window:** the question lists each file of the checked steps with size and modification time. **Overwrite** deletes them and runs the steps; **Cancel** deletes nothing and starts nothing.
- **Command line:** without `--overwrite`, `--prep` lists each file as `needs --overwrite: …`, starts nothing and ends with exit code 1. `--force` and `--overwrite` do not imply each other.
- **Time of the deletion:** each file is deleted right before its own step starts. When an earlier step fails, the files of the later steps are still there. When the step itself fails or is stopped, its old file is gone.
- **Only confirmed files:** a file that appears or changes after the question is not deleted. Its step is `not started`, and the chain ends there.
- **Links and folders:** a link is deleted, not the file it leads to. A folder, or a link that leads nowhere, is never deleted: the run is not started until it is moved away.
- **Record:** every deletion is the first line of the console log of its step and an entry `deleted` in `run.json`, with path, size and modification time.
- **File not known:** with a wildcard in the field of the result file, or with `-cfg` among the extra arguments, it is not known which file `xcalibre` will write. A warning says so, nothing is deleted, and `lpe.fresh` fails when the file existed already.

## The preprocessing steps

The names in brackets are those of the option `--steps`. The settings are keys of `emirtool.json`; the tool tip of each field names its key.

**Rules of the forms**

- **xcalibre command:** the first three steps share one setting, the name, full path, or wrapper with arguments. The default is `xcalibre`.
- **Verification folder:** the three extraction steps need it. When it is missing, that is a problem and nothing is started.
- **Folders in the verification folder:** a missing folder of the CDL or GDS file is a warning, because it is not known whether `xcalibre` creates it; the checks of the step then decide. The run folder of the SPF files is made by `xcalibre` and gives no warning. A missing folder there is a problem when EMIRTool would write a file of its own into it, such as the instance file.
- **Step selection:** a step without the step before it uses the existing file. The extraction then shows its modification time as a warning. A missing file is a problem.
- **Placeholders:** the file fields and the field **EMIR folder** replace `{cell}` and `{lib}`. The fields **SPF file** and **Power SPF file** have [four more](#power-spf-file). Any other brace is a problem.
- **One path per file:** a path is entered in the step that writes the file and is shown in the step that reads it.
- **Values as typed:** numbers go to the command line unchanged (`10e-15` stays `10e-15`). In the extraction, a unit or suffix such as `10k` is a problem.
- **Empty optional fields:** `-res`, `-cap` and `-inc` are left out of the command when their field is empty.
- **No shell:** `~`, `$VAR` and aliases are not expanded. Quotes in the commands and the extra arguments work as in a shell.

### CDL netlist (`cdl`)

| Field | Switch | Default | Meaning |
|---|---|---|---|
| Schematic view | `-view` | `schematic` | view to netlist |
| CDL file | `-s` | `./CDLOUT/{cell}.cdl` | written by this step, read by the extraction |
| Extra arguments | none | empty | added at the end of the command |

A CDL file that exists already is not rewritten: see [Existing result files](#existing-result-files).

### GDS stream (`gds`)

| Field | Switch | Default | Meaning |
|---|---|---|---|
| Layout view | `-view` | `layout` | view to stream out |
| GDS file | `-l` | `./STREAMOUT/{cell}.gds` | written by this step, read by the extraction |
| Extra arguments | none | empty | added at the end of the command |

A GDS file that exists already is not rewritten: see [Existing result files](#existing-result-files).

### Parasitic extraction (`lpe`)

| Field | Switch | Default | Meaning |
|---|---|---|---|
| Mode | `-mode` | `ronly` | extraction mode; allowed values not known |
| Corner | `-corner` | `rcbest` | RC corner; list with `rcbest`, `rcworst` and `typical` (engineer's statement of 2026-12-23). Another value can be typed and gives a warning |
| Resistance | `-res` | `10` | meaning and unit not known; may be empty |
| Capacitance | `-cap` | `10e-15` | meaning and unit not known; may be empty |
| Temperature | `-temp` | `125` | temperature; the file name shows it with the letter `C` |
| Include | `-inc` | `lvs_vconn` | meaning not known; may be empty |
| Config file | `-cfg` | `emir.cfg` | file of the engineer at the top of the work area, see [The config file](#the-config-file). Passed only with the box beside the field, see below. The text goes to `-cfg` as typed; only `{cell}` and `{lib}` are replaced |
| Give the config file (power SPF file) | none | off | check box beside the field **Config file**: the [switch](#switch-of-the-config-file) of `-cfg` |
| SPF file | none | `LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.spf` | shown with the box off: path or pattern of the file this step writes, see below |
| Power SPF file | none | `LPE_RUNS/{cell}_{date}/{cell}_{corner}_{temp}C.pwr.spf` | shown with the box on: the same |
| CDL file, GDS file | `-s`, `-l` | from the two steps above | shown as full paths with their state |
| Extra arguments | none | empty | added at the end of the command |

#### Switch of the config file

The check box **Give the config file (power SPF file)** is the only switch. The engineer's statements of 2026-12-23 are the source:

- **When the config file is passed:** "For the LPE (parasitic extraction), it should not ask for a cfg by default unless stated as an additional argument or when power extract is set to yes (in which case it automatically adds emir.cfg as a cfg)."
- **Name of the switch:** "I think it is not power_extract that should be the enabling method for the emir.cfg but rather the target pwra option." The key in the setup file is `extraction.target_pwra`, the option `--target-pwra`.

| Check box | off (default) | on |
|---|---|---|
| Command | without `-cfg` | with `-cfg emir.cfg` |
| Config file | not used, not checked | must exist at the top of the work area |
| Line below the field **Config file** | `not used: the box is off` | the state of the file, for example `exists` |
| Result that is checked | field **SPF file** | field **Power SPF file** |
| Steps after the extraction | not possible with this result | instance file, deck and XA run read it |

- **Setting it:** click the box, or press the space bar on it. For one run on the command line: `--target-pwra yes` or `no`.
- **Field with the box off:** keeps its text.
- **Content of the file:** must hold `TARGET_PWRA: YES` for the power SPF file; EMIRTool does not look into it. Which further keys `xcalibre` needs is [not known](#verification-status-and-limitations) (question 17).

![Step Parasitic extraction without the config file](docs/screenshots/prep_extraction_plain.png)

**`-cfg` among the extra arguments** is passed as typed.

- **With the box off:** the run starts. Which of the two files `xcalibre` then writes is not known, so the step accepts either one when this run wrote it. An existing file is neither named before the run nor deleted. EMIRTool does not check the file that is named there.
- **With the box on:** a problem, because `-cfg` would be given twice. Remove it from the extra arguments, or switch the box off.

#### Power SPF file

This section holds for the fields **SPF file** and **Power SPF file** alike. The engineer's statements of 2026-12-23 are the source of folder and names:

- **Folder:** "When we run xcalibre for LPE, a folder named after the cell is created along with the date in format yyyymmdd (cell_yyyymmdd)." It lies in `LPE_RUNS` inside the verification folder.
- **Power SPF and SPF:** "The only difference with the SPF and the power SPF is the addition of the emir.cfg that produces the power SPF."
- **Name:** `<cell>_rcbest_125C.spf` for the SPF, `<cell>_rcbest_m40C.pwr.spf` for the power SPF at -40.

The placeholders of both fields:

| Placeholder | Stands for |
|---|---|
| `{cell}`, `{lib}` | the names above the tabs |
| `{date}` | any run date, eight digits |
| `{corner}`, `{mode}` | the fields **Corner** and **Mode** of this form |
| `{temp}` | the field **Temperature** as written in the file name: `125` stays `125`, `-40` becomes `m40`. For a value that is not a whole number the spelling is not known: a warning, and the value is used as typed |

- **Second run on one day:** it writes into the same run folder. A file of the same name is not rewritten: see [Existing result files](#existing-result-files).
- **Several run dates:** the pattern then matches one file per date. The file modified last is used; with equal times, the last path in sorted order. The line below the field shows this file, its modification time and the number of the others.
- **Several files in one run folder:** with the default pattern there is one file. A pattern with `*` or `?` may match more. The same rule applies, and a warning names the files.
- **One rule for all readers of the power SPF file:** the step **Instance file**, `--print`, `--print-run`, the deck and the XA run use the same file. The SPF file of a plain extraction is never used in its place. A run on a later day therefore replaces it everywhere. The deck holds the full name, so an XA run keeps the file it was started with.

### Instance file (`subckt`)

Writes the line that places the cell at the top level, for example `XI0 A B VDD VSS mycell`.

| Field | Default | Meaning |
|---|---|---|
| Instance name | `XI0` | name of the cell instance; starts with X |
| Instance file | `I0.subckt` | file this step writes; the deck includes it |
| CDL definition, SPF definition | none | number of pins, or the reason they cannot be read |
| Comparison | none | the first position where the two pin lists differ |

- **Pin order:** the line follows the `.SUBCKT` line of the CDL file, because the simulator binds pins by position. The step then compares name, pins and order with the first `.SUBCKT` line of the power SPF file.
- **Difference:** the step fails, names the first differing position and the missing pins, and writes no file. A difference in case only is named as such.

### Signal file (`sig`)

Turns the raw pin list from Virtuoso into the signal file for the vector conversion.

![Preprocessing tab, step Signal file](docs/screenshots/prep_signals.png)

1. Type the two lines under **Type in the CIW** in the command window of Virtuoso. EMIRTool does not start Virtuoso.
2. Enter the levels and the scope. **Pick…** lists the scopes of the VCD file.
3. Run the step. It writes the parameter lines, removes the supply pins (the supplies of the tab **Run**) and rewrites `<3:0>` as `[[3:0]]`. All other lines stay as they are.

| Field | Default | Meaning |
|---|---|---|
| SKILL file | `get_pins.il` | SKILL script of the engineer |
| Raw pin file, Signal file | `{cell}.pins.sig`, `{cell}.sig` | file from Virtuoso, finished file |
| Input high, Output high | empty, required | high levels in V |
| Input low, Output low | `0` | low levels in V |
| Rise time, Fall time, Slope | `1e-11` | edge times in s |
| Scope | empty, required | instance path of the cell in the VCD file |

A single index such as `<2>` is left as it is and counted in a note.

### Vector file (`vec`)

| Field | Switch | Default | Meaning |
|---|---|---|---|
| vcd2vec command | none | `vcd2vec` | name, full path, or wrapper with arguments |
| VCD file | `-nvcd` | empty | must exist |
| Signal file | `-nsig` | `{cell}.sig` | set in the step above |
| Vector file | `-nvec` | `{cell}.vec` | file this step writes |
| Extra arguments | none | empty | added at the end of the command |

## The config file

Make `emir.cfg` by hand and put it at the top of the work area. EMIRTool never writes, creates, changes or deletes it. The extraction gets it only with the box **Give the config file (power SPF file)**: see [Switch of the config file](#switch-of-the-config-file).

- **Place:** `<work area>/emir.cfg`. The text of the field **Config file** is seen from the work area; all other file fields of the extraction are seen from the verification folder.
- **Command:** `-cfg emir.cfg`, the text of the field as typed.
- **Content:** not checked. EMIRTool reads the file only for its SHA-256.
- **Not known:** how `xcalibre`, started in `verification`, finds the file one level above (question 12). EMIRTool only checks that the file is there.

Checks with the box on and the extraction among the checked steps:

| Case | Effect | What to do |
|---|---|---|
| File missing, a folder, or not readable | problem with the full path; the run is not started | put the file there, correct the field, or switch the box off |
| Second file of the same name in the verification folder, such as `verification/emir.cfg` | warning with both paths; the run is not blocked. Which one `xcalibre` reads is not known (question 6) | remove or rename the second file if it is not wanted; EMIRTool never deletes it |
| File gone or unreadable when the extraction is about to start | step `not started`; no result file is deleted | put the file back, run again |
| File changed while the extraction runs | `lpe.cfg` fails, step `failed` | run again |

**Record.** `run.json` holds the path and the SHA-256 of the config file, taken right before the extraction starts. An edit before that moment is accepted. Without the config file the entry is `null`.

### Change in 0.14.0 for users of older versions

- **Removed:** the table of keys, its buttons **Write file**, **Load file…** and **Text…**, and the option `--write-cfg`.
- **Config file:** EMIRTool no longer writes `emir.cfg`. Edit it with a text editor; the tab **Files** shows the block folders only.
- **Field Config file:** now seen from the work area, before from the verification folder. Replace `../emir.cfg` by `emir.cfg`.
- **Old file in `verification`:** an `emir.cfg` written by an older version may still lie there. EMIRTool reports it and leaves it there.
- **Copy of the old setup file:** the first save in the window keeps it, with its table, as `emirtool.json.before-0.14.0`. An existing copy is never replaced. When the copy cannot be made, nothing is saved.
- **Way back:** an older version does not read the new setup file. Rename the copy to `emirtool.json`.
- **Switch:** carried over as below; one note names the state.

| Setup file of version | State of the box |
|---|---|
| up to 0.7.0 | off; `YES` in the table was only the default. Check the box for the power SPF file |
| 0.8.0 | on with `POWER_EXTRACT: YES` in the table |
| 0.9.0 to 0.13.0 | on with `TARGET_PWRA: YES` in the table |

## The XA run

The deck is written by EMIRTool; the XA command file and the RA Tcl file are the engineer's. `xa` starts in the EMIR folder, and relative paths are seen from there.

![Run tab in EM/IR mode, before a run](docs/screenshots/run_setup.png)

| Mode | Key value | Purpose | Deck |
|---|---|---|---|
| Initial run | `initial` | transient for finding the time windows of the peak supply current | the four commands of the power-net analysis are commented out |
| EM/IR run | `emir` | EM/IR analysis in the time windows | complete |

| Group and field | Key in section `run` | Default | Meaning |
|---|---|---|---|
| Mode | `mode` | `initial` | see above |
| **Run:** xa command, Format switch, Extra arguments | `xa`, `format`, `extra_args` | `xa`, `-nspectre`, empty | command, netlist format switch, further arguments |
| Environment | `env` | empty | lines `NAME=VALUE`; `$NAME` and `${NAME}` are expanded |
| Deck file | `deck_file` | `{cell}_{mode}.sp` | generated deck |
| Output directory | `output` | `{mode}/{cell}/{run}` | `{run}` becomes the first unused `run001`, `run002`, ... |
| **Simulation:** Transient step, Transient stop | `tran_step`, `tran_stop` | empty, required | times as in SPICE, for example `10n` and `2.5u` |
| Temperature | `temp` | `125` | simulation temperature in °C |
| Models file, Models syntax | `models`, `model_syntax` | empty (required), `spectre` | model include file; `spice` writes a plain `.include` |
| Netlist | `netlist` | empty | netlist of the cell; empty means the CDL file of the extraction |
| Vector stimulus, Vector mode | `use_vec`, `vec_mode` | off, `hsim` | load the vector file of the preprocessing |
| Text waveform file (.out) for the tab Waves | `wave_text` | off | one line at the end of the deck: `xa` writes its waveforms as text, for [the tab Waves](#the-waveforms). For the initial run; in an EM/IR run it gives a warning |
| **Supplies** | `supplies` | `VDD` analysed, `VSS` at `0` | net, voltage, analysed or not |
| **Control files:** XA command file, RA Tcl file | `xa_cfg`, `ratcl` | `xa.cfg`, `ra.ratcl` | files of the engineer; what they have in force is shown |
| **Time windows** | `windows` | empty | start and stop of each window; **From file** loads the line of the RA Tcl file |
| **Result check:** Completion text | `done_text` | empty | text near the end of the log that marks a complete run |
| Result files | `expect_initial`, `expect_emir` | empty, `*.rasim*` | patterns of result files in the output directory, one per line |
| **Deck text:** Header lines, Probes, Additional lines | `header`, `probes`, `extra_lines` | lines of the engineer's deck | copied into the deck unchanged |

![Run tab after a passing run with the stub](docs/screenshots/run_result.png)

**Files of the engineer**

- **`ra.ratcl`:** in EM/IR mode with time windows, only the one active `swin` line is replaced. All other bytes and the file mode stay. The first change keeps a copy, `ra.ratcl.emirtool.bak`. Without windows the file is not touched.
- **Pin order:** the pins of the instance file are compared with the power SPF file and with the netlist before every run. The search for the `.SUBCKT` line of the SPF file ends after 4 MiB; a line further down gives a warning, and the pins are then not compared. The step **Instance file** reads without this limit.
- **`xa.cfg`:** read, never written. In EM/IR mode one of `-pwra`, `-sigra` and `-static_pwra` must be on.

**Ownership.** The rule holds for the deck, the instance file and the signal file: a file that EMIRTool did not write is replaced only after a [confirmation](#confirmations). The hashes are kept in `emirtool_runs/written.json`.

**Checks of the run**

| Check | Passes when |
|---|---|
| `xa.exit` | the exit code is 0 |
| `xa.log` | `<output directory>/xa.log` has content and was written by this run |
| `xa.done` | `done_text` is in the last 64 kB of the log; skipped without `done_text`, and the run ends `unverified` |
| `xa.result` | per pattern: at least one matching file was written by this run |

The last line is `RUN PASS`, `RUN FAIL` with the first failed check, or `RUN UNVERIFIED`. `RUN PASS` states that the run ended and left its files. It does not state that the results are correct or cover all nets.

## The waveforms

The tab **Waves** plots the signals of a transient, first of all the supply currents of the initial run. Two cursors mark the peak, and one button makes them a row of **Time windows**. The tab writes nothing else.

![Waves tab with a synthetic supply current, the cursors around its first peak](docs/screenshots/waves_tab.png)

**The text waveform file.** `xa` writes a binary `.fsdb` file by default, which Python cannot read here. The check box **Text waveform file (.out) for the tab Waves** on the tab **Run** adds one line at the end of the deck:

```text
.option xa_cmd="set_waveform_option -format out"
```

- **In place of the binary file:** expected from the manuals, not tried: the run then writes no `.fsdb`. Uncheck the box when you need one for another viewer.
- **Off by default.** Without it the deck is the same as before.
- **Which setting wins,** from high to low (Command Reference Y-2026.03, p. 273):

| Setting | What EMIRTool does with the box on |
|---|---|
| `-wavefmt` in **xa command** or **Extra arguments** | warning |
| `set_waveform_option -format` with another format than `out` in `xa.cfg` | warning |
| the last setting in the deck: `.options post=...` or `set_waveform_option -format` | writes its line behind the header lines with `.options POST=1`. `post`, or another format than `out`, in **Additional lines** comes later and would win: problem, the run is not started |
| `set_waveform_option` without `-format`, for example with `-size`, in `xa.cfg` or **Additional lines** | warning. The manual does not say whether the format of the deck line stays in force: look for the `.out` file after the run |

**The layout is not confirmed.** The manuals call `.out` "an ASCII waveform file" and do not describe it. EMIRTool reads the layout that is expected: comments with `;`, three resolutions, one `.index` line per signal, then times and changed values. An unknown keyword with one number is skipped and named below **Load**. Any other line ends the reading with file, line and reason, and nothing is drawn.

### Choosing a time window

1. Tab **Run**: select **Initial run**, check **Text waveform file**, press **Run XA**.
2. Tab **Waves** (Ctrl+3): the folder of the last run and its files are there, the newest first. **Last run** looks again.
3. Press **Load**. The currents of the supplies are plotted: `i(v<net>)` and `isub(<instance>.<net>)`.
4. Read the text below the buttons. It must say `Time in …, from the stop time of the run`.
5. Press **Peak**: cursor 1 goes to the largest absolute current in view.
6. Drag across the peak: both cursors are set.
7. Press **Add window to Time windows**. The status bar names the row, and the tab **Run** has it.
8. Next peak: zoom, repeat 5 to 7.
9. Tab **Run**: uncheck **Text waveform file**, select **EM/IR run**.

| Action in the plot | Effect |
|---|---|
| Click | move the nearer cursor; the first two clicks set cursor 1 and 2 |
| Drag | set both cursors, or move the one under the pointer |
| Mouse wheel, **+**, **−** | zoom in time |
| Shift+drag | zoom to the range |
| Ctrl+drag, drag with the middle button | move |
| **Fit**, F | whole transient |

- **Other signals:** type in **Signals** to filter (`*` and `?` are wildcards), check them, press **Plot**. Up to 8 at once. Voltages and currents have their own panels.
- **Value axis:** always fits what is in view.
- **Every pixel column** shows the lowest and the highest value in it. A peak of one point is visible at every zoom.
- **Table below the plot:** value at each cursor, then minimum, maximum, average and RMS between them. Average and RMS are weighted by time: integral of x, and of x², over the straight lines between the points, divided by t2 − t1.
- **Straight lines between the points** are an assumption (question 23).
- **Rounding:** the times of a window are rounded to 1/1000 of its length or finer.

### Units

The file gives numbers and resolutions; its units are not known. EMIRTool compares them with the run and never assumes one.

| Quantity | Compared with | When it does not fit exactly one unit |
|---|---|---|
| Time: s, ms, us, ns, ps, fs | the last time in the file with the stop time of the run, within 1 % | axis in "units of the file", **Add window** is refused with the reason |
| Voltage: V, mV, uV | `v(<supply net>)` with the voltage in **Supplies**, within 1 % | values as in the file × resolution |
| Current | nothing to compare with | always "unit not confirmed" |

The time unit also needs a complete file: a run that ended with exit code 0, and a last line with an end. Without a record of the run, the stop time of the setup is used, and the text says so. The position of a peak does not depend on the unit of the current.

### Check and description of the file

- **Check waveform file** reads the selected file and prints one line per check. The last line is `WAVES PASS` or `WAVES FAIL` with the first failed check. `python3 emir.py --waves` prints the same text.

| Check | Passes when |
|---|---|
| `waves.header`, `waves.signals` | the resolutions and at least one signal are there |
| `waves.times` | two or more times, each larger than the one before |
| `waves.index` | every entry has a declared index |
| `waves.complete` | the last line has an end, the file did not change while it was read, the run has ended with exit code 0 |
| `waves.stop` | the last time is the stop time of the run in exactly one unit |
| `waves.voltage` | the supply voltage fits in exactly one unit; skipped without such a signal |
| `waves.supply` | the currents of the supplies are there; skipped without them |

- **Describe file** shows what kinds of lines the first 2000 lines are, for example `3 x keyword .index + text + integer + letter`. It works on every file. `python3 emir.py --describe FILE` prints the same text.
  - **Shown in full:** keyword lines with one number (`.word 0.001`), such as the resolutions. Of other keyword lines the keyword.
  - **Nothing else of the text,** only kinds of words and counts.
  - **Read it before you pass it on:** a name that looks like a keyword, `.name 5`, is shown too.
- **To report a file that does not fit,** pass on the text of **Describe file** and the name of the failed check with its line number, for example `waves.read`, line 12. Not the `FAIL` line itself: it quotes the line of the file. The text of **Check waveform file** has paths, signal names and values; it is for your own screen.

### Limits of the waveforms

- **Text files only:** `.fsdb`, `.wdf`, `.tr0` and `.psf` are binary and are not read. A `.out` file packed with gzip is.
- **Split files:** `xa` can split a large file (`set_waveform_option -size`). The parts are listed and not put together. A part does not end at the stop time, or does not start with a header: no time window from it.
- **During a run** the file is not complete. Load it after the end.
- **Size of the file:** a text file can be much larger than the binary one. How large is not known; watch the first run.
- **Load time and memory,** measured on synthetic files on the development machine: 11 s and 1.5 GB for a file of 429 MB with 10 million times and 4 signals, all plotted. Memory is needed for the plotted signals only, up to about 40 bytes per entry.
- **Drawing:** about 25 ms for these 40 million points.

## The results

Phase II of an EM/IR run writes one text table per net and analysis into the output directory: `xa-<net>_<analysis>.ascii`. The tab **Results** reads these tables and draws each resistor in the colour of its violation level. A second table of the same net can add the shapes that the first one lacks: see [Shapes from a second table](#shapes-from-a-second-table). The tab writes no file and needs no other output of the run.

![Results tab with a synthetic power grid](docs/screenshots/results_map.png)

**Steps in the window**

1. Open the tab **Results** (Ctrl+4). **Folder** is filled with the output directory of the last run, and its tables are listed below. **Last run** does the same again later: after a change of the cell, the folder shown stays until it is pressed.
2. For other tables press **Browse…** (Ctrl+O), or type a path and press Return. The subfolders are searched too. **Rescan** (F5) repeats the search.
3. Select a table and press **Load**, or double-click it, or press Return in the list. The button then reads **Cancel**; Esc does the same. The window stays usable meanwhile.
4. Read the line above the map: name of the table, rows, nets, the largest value and the rows with I/Imax >= 1. The line below it has the first of the [notices](#notices); **Details…** shows all.
5. Click a layer in the list **Layers** to highlight it.
6. Click a shape in the map, or a row in the list below it. The list shows all fields of a row.

**Lists on the left**

- **Subfolder:** there only when more than one folder has tables. The folder with the newest table is selected first.
- **Search:** 4 levels of subfolders and at most 5,000 folders, the nearest first. Folders whose name begins with a dot and linked folders are left out. A line below **Subfolder** says when the search stopped early or a folder could not be read.
- **Net:** the net in the file name; `(all nets)` for a table of all nets.
- **Output prefix:** any, not only `xa`. The part of the name before the first `-` is the prefix, the part after it the net. When the tables of a folder have several prefixes, the list shows the prefix with the net.
- **A prefix that holds a `-`:** `my-run-NETA_vmax` is read as net `run-NETA` of prefix `my`. The table itself is read as before. To correct the names, start [the viewer on its own](#the-results-viewer-on-its-own) with `--prefix my-run`.
- **Files not recognised:** files `.ascii` with another name are counted below the list. **Details…** shows their names and the reasons.

| Analysis | Kind | Rows of the table |
|---|---|---|
| `imax`, `irms`, `iabs`, `iavg`, `acpc` | EM | one per resistor |
| `vmax` | IR drop | one per end of a resistor |

### Map

| Action | Effect |
|---|---|
| Mouse wheel | zoom around the cursor |
| Drag with the left button | move the map |
| **Fit**, F | show everything |
| **+**, **−** and the same keys | zoom around the centre |
| Click | list the rows at this point, within 3 pixels, the highest level first; the first one is marked |
| Select one of these rows | mark it, without moving the map |
| **Worst rows** | list the worst rows of the table again |
| Select one of the worst rows | centre the map on the row and mark it |

- **Pixels:** each pixel shows the worst level of the highlighted shapes that touch it. A violation is therefore visible at every zoom, however small its shape is.
- **List of rows:** at most 100. Its title gives the number of all, for example "100 worst rows of 10,164" or "3 rows at this point".
- **Mark:** a blue frame with four arms around the selected row. When the shape is larger than the map, the frame runs along the edge.
- **Position and length:** the cursor position stands above the map in um, the scale bar in its lower left corner.
- **Zoom range:** from 1 database unit (0.0001 um) per pixel to 4 times the area of the shapes.
- **Small window:** the map and the list of rows share the height; drag the line between them to divide it differently. The list **Violation level** scrolls when it does not fit, with the worst levels on top.

### Layers

![Results tab with one layer highlighted and the worst row selected](docs/screenshots/results_layer.png)

- **Highlight:** a click on a layer shows it in the level colours and the other visible layers in grey. Ctrl+click adds a layer or takes it off, Shift+click selects a range. A second click on the only selected layer, or Esc, ends the highlight.
- **Nothing selected:** all visible layers are in the level colours.
- **Visible:** the check box shows or hides a layer. **All** and **None** set all of them.
- **Click in the map:** the highlighted layers go first. A grey shape is selected only where no highlighted one lies.
- **Order:** by name, with the numbers in it compared by value.

### Colours

The list **Violation level** shows the colours with the number of rows of the highlighted layers. The order is that of the map of the tool (EMIR p. 210-211, 214-215; EMIR stands for the PrimeSim EMIR Reference Manual Y-2026.03).

| Level | Colour | Level | Colour |
|---|---|---|---|
| 1 | forest green | 6 | orange |
| 2 | green | 7 | brown |
| 3 | lime | 8 | maroon |
| 4 | yellow | 9 | red |
| 5 | gold | 10, at or above the limit | magenta, in place of the blinking red of the tool |

### Shapes from a second table

**Why a second table is needed.** No table alone has everything a wire needs: two ends, a width and a value.

| Table | Two ends | Width | IR drop |
|---|---|---|---|
| `vmax` | yes, one row per end | no | yes |
| EM, with `x2 y2` | yes | yes | no |
| EM, without `x2 y2` | no, one point | yes | no |

Alone, a `vmax` table gives points and an EM table without `x2 y2` gives squares. Both list the same resistors by name. The second table therefore gives the shape, the first one the colour. An EM table with `x2 y2` needs no second one.

![Results tab with an IR-drop map drawn with the shapes of an EM table, after a click](docs/screenshots/results_irdrop.png)

The choice is below the list of the tables. It is there only when the selected table needs a second one and the folder has one.

| Selected table | Choice | Effect |
|---|---|---|
| `vmax` | **Shapes from** an EM table: the first there is of `imax`, `irms`, `iavg`, `iabs`, `acpc` | each resistor is drawn with the shape of its EM row, in the colour of the largest level of its ends (EMIR p. 215) |
| EM without `x2 y2` | **Ends from** the `vmax` table | each resistor with two ends in that table is drawn as a wire between them |
| either | `none` | the table alone |

- **Join:** by the name of the resistor, over the whole table. The rows of a resistor may stand anywhere. Both tables need the column `resname`.
- **Same run, same net:** only tables with the same prefix and net in their file names are offered.
- **Tables of one net** are joined by the resistor name alone. The lines `Processing net:` in them may be missing or spell the net differently.
- **Tables of several nets** are joined by net and resistor name, so that equal names of two nets stay apart. The net comes from the lines `Processing net:`. This holds for `xa_<analysis>.ascii`, and for any pair in which one table names more than one net, whatever its file name says.
- **EM table without `x2 y2` under Shapes from:** the IR-drop map takes the width from the EM row and the ends from its own rows.
- **Click in an IR-drop map with shapes:** lists all rows of each resistor at the point, the largest drop first.
- **Grey resistors** are in the EM table and have no row in the IR-drop table. A click marks the shape, and the title of the list says so; there are no fields to show. The list **Violation level** counts them as "no IR-drop row". All other numbers there count rows, that is ends.

### Notices

The line above the map shows the first notice and their number; without a notice the line is not there. **Details…** opens the full text, which can be copied. An error in a table stands in the same line in red.

| Notice | Meaning and remedy |
|---|---|
| "No columns x2 and y2 in the file: each row is drawn as a square at one point, which is not the real shape" | an EM table without `x2 y2`, loaded alone. Load it with the `vmax` table under **Ends from**, or add `x2 y2` to the line `asciicols em` of the RA Tcl file and repeat phase II. Colours, layers, fields and worst rows are right without them; only the shapes are not |
| "IR-drop table: the ends of the resistors are drawn as points" | `vmax`, loaded alone: the table has one row per end and no width. Select an EM table under **Shapes from** |
| "Shapes from …: … resistors drawn with the shape of the EM row and the largest level of the ends" | the number of resistors found in both tables |
| "… resistors without an IR-drop row: drawn in grey" | the EM table has them, the IR-drop table does not |
| "… IR-drop rows without an EM row: drawn as points" | the IR-drop table has them, the EM table does not |
| "Ends from …: … EM rows without x2 and y2 drawn between the two ends of the resistor" | the ends are node positions of the IR-drop table, an approximation of the drawn shape. For the drawn shape add `x2 y2` to `asciicols em` |
| "… EM rows drawn as squares at one point: …" | the reasons with their numbers: both ends at one point (a via), one end in the IR-drop table, none, or more than two different positions |
| "The second table … was not used: no column resname …" | the join needs the names of the resistors. Add `resname` to the line the notice names |
| "Note: … with the name of an earlier row, kept" | the EM table lists a resistor more than once |
| "Note: … left out of the join, because different names have the same key" | these resistors are drawn as without a second table; not expected in practice |
| "… slanted: drawn as chains of squares, an approximation" | a wire that is neither horizontal nor vertical |
| "… without a width: drawn as thin as possible" | width 0, or no column `width` in the file |
| "Note: …" | what the reader found in the file, for example a title that is [not confirmed](#verification-status-and-limitations) or a unit that is not in the header |

### Check of the result files

**Check result files** reads every table of the folder on screen once and shows columns, rows, notes and a summary of each in a dialog; in the main window the same text goes to the log. The last line is `RESULTS PASS` when every file could be read and has known titles only, otherwise `RESULTS FAIL` with the first reason. It does not judge the violations. `python3 emir.py --results` prints the same text.

### Limits of the map

- **One table at a time.** Up to 5 million rows (about 400 MB) the loaded table stays until the next one is read, so that **Cancel** leaves its map. A larger one is freed first; after **Cancel** no table is loaded. The second table is in memory only until the shapes are made. **Check result files** keeps the map and needs memory for one more table while it runs.
- **Load time and memory,** measured on synthetic tables on the development machine: about 13 s to read 10 million rows, 15 s until the map is there, and 55 bytes per row for the table. The shapes take 16 bytes per row more.
- **With a second table,** measured in the same way with 10 million resistors and 20 million IR-drop rows: 36 s until the map is there, against 20 s without. About 4 s of it is the join. The memory reaches about 3 GB, against 1.5 GB without.
- **Progress bar:** it counts the bytes read and stands at its end during the join.
- **Tables of several nets need the lines `Processing net:`** in both tables, with the same spelling. Otherwise nothing is joined; the notices show it as 0 resistors drawn with the shape of the EM row.
- **Names are compared by a 64-bit key.** Two EM rows with different names and the same key are found and left out. An IR-drop row that has the key of another resistor is not noticed. With 10 million resistor names, the chance that any two have the same key is about 3 in 1,000,000 per pair of files.
- **Drawing:** 0.05 to 0.4 s for 10 million rows. Until the new picture is there, the last one is moved or scaled.
- **Text files only:** the tool reads neither `.ragds` nor compressed files.

## The results viewer on its own

The same viewer in a window of its own. It needs no setup file, no work area and no tool: only result tables.

```bash
cd <any folder with result tables>
python3 <path>/EMIRTool/emirview.py
```

With the [aliases](#requirements-and-installation): `emirpy`, then `emirview`.

![Window of the results viewer with an IR-drop map of a synthetic power grid](docs/screenshots/viewer.png)

- **What it lists:** all tables `<prefix>-<net>_<analysis>.ascii` in the folder and its subfolders. The first table of the newest folder is selected; Return loads it.
- **What it writes:** nothing, neither in the folder searched nor in the current one. Only the colour theme is remembered, in the user's settings, as for `emir.py`.
- **Controls:** those of [the tab Results](#the-results), without **Last run**. Ctrl+Q closes the window. The theme button is at the right end of the status bar.
- **Python:** the environment of EMIRTool, as for `emir.py`: see [Requirements and installation](#requirements-and-installation).

| Option | Meaning |
|---|---|
| `DIR` | folder to search; default: the current directory |
| `--depth N` | levels of subfolders, default 4; `0` for `DIR` alone |
| `--prefix NAME` | only the tables of this output prefix. Needed when the prefix holds a `-`: without it, the prefix ends at the first `-` of the file name |
| `--theme dark\|light` | colour theme of the window |
| `--version` | version |

| Exit code | Meaning |
|---|---|
| 0 | the window was closed |
| 1 | a release of PyQt5 that is known to be unusable |
| 2 | usage error, `DIR` is not a folder, or the Qt packages are missing |

## The files of the blocks

The tab **Files** shows the text files of the blocks, to edit, create and rename them without another program. It reads the folder `emir_runs` of the work area; the line at the top names the path. It has no setting and starts nothing.

![Files tab with a modified file](docs/screenshots/files_tab.png)

**Steps in the window**

1. Open the tab **Files** (Ctrl+5). The list on the left shows every folder in `emir_runs` as a block, with the number of its text files. The block with the name in the field **Cell** is open and selected, if there is one.
2. Click a file, or press Return on it. The arrow keys only move in the list.
3. Edit the text. **modified** appears above it.
4. Press **Save** (Ctrl+S). The status bar at the bottom of the window says `saved <block>/<file>, <n> bytes`.

- **Files in the list:** only files directly in the block folder. Sub-folders hold run output and are not looked into. Folders whose name begins with a dot are no blocks.
- **Grey files** are not opened: larger than 2 MiB, binary, or not readable. The tool tip gives the reason.
- **Links:** a link is marked with `(link)`. Saving writes the file it leads to.
- **Rescan** reads the folders again, for example after another program added a file. The open file and its unsaved text stay.

### Editing

- **Save** (Ctrl+S) replaces the file in one step and keeps its encoding, line endings and permissions. With the focus above the tabs, for example in the field **Cell**, Ctrl+S saves the open file and then the setup, and the status bar names both.
- **Revert** reads the file again and drops the changes, after a question.
- **Find** (Ctrl+F) searches from the cursor and continues at the other end. F3 and Shift+F3 go to the next and previous match, Esc closes the bar.
- **Wrap lines** shows long lines on several rows. The file is not changed.
- **Mixed line endings:** `␍` marks a line that ends with CR LF.
- **Read-only:** a file is shown with a notice and cannot be edited when it, or its folder, has no write permission.
- **Log:** every saved file gives the line `saved <path>, <n> bytes` in the log below the first two tabs. The log therefore shows which inputs were edited before a run.

### New files and new names

Both buttons are at the top of the tab, left of **Rescan**.

- **New file…** (Ctrl+N): select a block, or a file of it. Type the name, **Create**. The file is empty and open in the editor. The status bar says `created <block>/<file>`.
- **Rename…** (F2): select a file. Type the new name, **Rename**. The status bar says `renamed <block>/<old> to <new>`. The file stays in its folder.
- **Names:** no `/`, no control character, no blank at the start or end, at most 255 bytes. Blanks inside are allowed.
- **Nothing is replaced:** a name that a file, a folder or a link has already is refused. A refused name is asked again, with the reason. **Cancel** changes nothing.
- **Unsaved text:** **New file…** asks about it first. **Rename…** keeps it in the editor, and **Save** then writes the new name.
- **Links:** the link gets the new name, not the file it leads to.
- **During a run,** the files of the block the run works in cannot be renamed. The tool tip says so. New files are possible.
- **The setup does not follow.** When a field names the old file, for example **RA Tcl file**, correct the field too. Until then the tab **Run** shows the missing file as a problem.
- **Log:** `created <path>` and `renamed <path> to <path>`, as for saved files.

### Questions about unsaved text

| Case | Choices |
|---|---|
| Another file is opened, **New file…** is pressed, the window is closed, or **Rescan** is pressed after a change of the work area | **Save**, **Discard**, **Cancel**. Cancel changes nothing: an active run goes on and the window stays open |
| A run is started on the tab **Preprocessing** or **Run** | **Save and run**, **Run without saving**, **Cancel**. The run reads the file on disk. When saving fails, the run is not started |
| The file was changed on disk, and it is modified here | **Reload** or **Keep mine**. After **Keep mine**, Save asks before it overwrites the file |
| The file was changed on disk, and **Save** is pressed | **Overwrite**, **Reload** or **Keep mine, do not save** |
| The file was deleted on disk, and **Save** is pressed | **Create** or **Cancel**. The text stays in the editor until then |

- **Changes on disk:** a file that was changed by another program is read again without a question when nothing is modified here. An EM/IR run with time windows changes one line of `ra.ratcl`.
- **When the tab looks at the disk:** when it comes to the front, at a click on the open file, at **Rescan**, **Save** and **Rename…**, and at the end of a run while the tab is shown. It does not watch the file in between.
- **Work area:** the tab follows the field **Work area** only while it is shown. With unsaved text it keeps the old folder and says so in the status bar, without a question. It changes to the new folder by itself after the file was saved, or at once with **Rescan**, which asks about the text.

### Limits of the editor

- **New file on every save:** a hard link to the file is separated from it, and the group of the file may become that of the folder.
- **Long lines:** a file with one very long line without a line break is slow to show.
- **Size:** files over 2 MiB are not opened.
- **One file at a time,** and no way to delete a file or move it to another folder.
- **Rename while another program writes:** a version saved under the old name in the very moment of the rename can be lost. On a file system without hard links, a file that appears under the new name in that moment can be replaced.

## Checks and step statuses

A step is judged from its files and its exit code. Console messages are saved and shown, never interpreted, because their texts are not known.

| Check | Passes when |
|---|---|
| `cdl.exit`, `gds.exit`, `lpe.exit` | the exit code is 0 |
| `cdl.file`, `gds.file` | the output file exists and is not empty |
| `cdl.fresh`, `gds.fresh` | the step wrote the output file. For an unchanged file the line adds that `xcalibre` does not rewrite an existing file, and names **Overwrite** and `--overwrite`, or says to delete the file when its name was not known before the run |
| `cdl.subckt` | the CDL file holds a `.SUBCKT` line with the cell name (case ignored) |
| `gds.header` | the file starts with a GDSII HEADER record; skipped for a gzip file |
| `lpe.cfg` | the config file has the same SHA-256 at the end of the step as at its start; only with the config file |
| `lpe.output` | the step wrote at least one file that matches the field **SPF file**, or **Power SPF file** with the config file, and none that it wrote is empty. The line names the file, its size and its time; skipped when only files of earlier runs match |
| `lpe.fresh` | at least one matching file was written or rewritten by the step, and the file that later steps would use is one of them. Unchanged files of earlier runs are counted. When all are unchanged, the line adds the same text as `cdl.fresh` |
| `subckt.cdl` | the CDL file defines the cell exactly once |
| `subckt.spf` | the first `.SUBCKT` line of the power SPF file names the cell; the line shows the file and its time |
| `subckt.pins` | both have the same pins in the same order |
| `subckt.file`, `sig.file` | the file was written |
| `sig.raw`, `sig.pins` | the raw file has pin lines; at least one is left without the supplies |
| `vec.exit`, `vec.file`, `vec.fresh` | as for the steps `cdl` and `gds`, for the vector file |

**Fresh** compares modification time, size, inode and change time of the file before and after the step. The clock of the machine is not used.

| Status | Meaning |
|---|---|
| `ok` | every check passed |
| `failed` | at least one check failed; the first one is shown |
| `unverified` | no check failed, but the name of a result file or the completion text is not set |
| `not started` | the command could not be started, the config file was no longer readable or the deck was changed when the step was about to start, or a result file was in the way whose deletion was not confirmed or not possible |
| `cancelled` | stopped by the engineer |
| `skipped` | an earlier step did not end `ok` |

| Verdict | Condition |
|---|---|
| `PREP PASS` | every selected step is `ok` |
| `PREP UNVERIFIED` | the first step that is not `ok` is `unverified` |
| `PREP FAIL` | any other result; the line names the step, the reason and the file to look at |

`PREP PASS` states that the expected files were written by this run. It does not state that the parasitics are correct or complete.

## Command line

```text
python3 emir.py [SETUP]                        open the window
python3 emir.py [SETUP] --print                print the preprocessing commands and file texts; write nothing
python3 emir.py [SETUP] --prep [--force] [--overwrite]
                                               run the preprocessing
python3 emir.py [SETUP] --print-run            print the deck, the xa command and the values read; write nothing
python3 emir.py [SETUP] --run [--force]        start the XA run
python3 emir.py --scopes VCD                   list the scope paths of a VCD file
python3 emir.py [SETUP] --libs                 list the libraries of the libraries folder and their number
python3 emir.py [SETUP] --cells LIB            list the cells of a library with their views, and their number
python3 emir.py [SETUP] --results [DIR]        read the EM/IR result files of a folder and report on them
python3 emir.py [SETUP] --waves [PATH]         check a text waveform file, or the newest one of a folder
python3 emir.py --describe FILE                print the shape of a file; the first line says what is shown in full
python3 emir.py --unchecked                    list every switch, command, key, title and file layout that is not confirmed
python3 emir.py --qt-report                    why the window opens or does not open on this machine
python3 emir.py make-subckt --help             the steps subckt and sig (make-sig) by hand
```

| Option | Meaning |
|---|---|
| `SETUP` | setup file; default `emirtool.json` in the current directory |
| `--steps LIST` | steps for `--print` and `--prep`, for example `cdl,gds`; default: the selection in the setup |
| `--force` | with `--prep` and `--run`: confirm every item of the table in [Confirmations](#confirmations) |
| `--overwrite` | with `--prep`: delete the [existing result files](#existing-result-files) of the selected steps, each right before its step. `--print` names the steps that need it |
| `--workarea DIR` (or `--workdir`) | override the work area; seen from the current directory |
| `--verif-dir DIR` | override the verification folder; seen from the work area |
| `--rundir DIR` | override the EMIR folder; seen from the work area. `{cell}` and `{lib}` are replaced. Put the value in quotes, `'emir_runs/{cell}'`: `csh` and `tcsh` remove the braces otherwise |
| `--lib-dir DIR` | override the libraries folder; seen from the work area; `''` for no lists |
| `--lib NAME`, `--cell NAME` | override the setup |
| `--target-pwra yes\|no` | override the check box **Give the config file (power SPF file)**: with `yes` the extraction gets the config file, which must be at the top of the work area. See [Switch of the config file](#switch-of-the-config-file) |
| `--xcalibre "COMMAND"`, `--spf PATTERN` | override the setup; `PATTERN` is the field **Power SPF file** and takes [its placeholders](#power-spf-file) |
| `--mode initial\|emir` | override the setup of the XA run |
| `--results [DIR]` | the text of [Check of the result files](#check-of-the-result-files); without `DIR` the output directory of the last run, which `--mode` selects |
| `--waves [PATH]` | the text of [Check waveform file](#check-and-description-of-the-file); without `PATH` the output directory of the last run, in the mode of the setup first |
| `--describe FILE` | the text of **Describe file**; needs no setup and no numpy |
| `--theme dark\|light` | colour theme of the window |
| `--version` | version of EMIRTool |

The former names `--extract` for `--prep` and `--lpe-output` for `--spf` still work. Overrides are not written to the setup file by the command-line modes. In the window they fill the form and are saved with the next edit or run.

| Exit code | Meaning |
|---|---|
| 0 | success; with `--prep` and `--run`: every selected step is `ok`; with `--results`: `RESULTS PASS`; with `--waves`: `WAVES PASS` |
| 1 | problems in the setup, or a step that is not `ok` (also `unverified`); with `--libs` and `--cells`: the folder or the library is missing; with `--results`: `RESULTS FAIL`; with `--waves`: `WAVES FAIL`; with `--describe`: the file cannot be read; with `--qt-report`: Qt does not start; for the window: a release of PyQt5 that is known to be unusable |
| 2 | usage error; for the window: Qt packages missing or setup file not readable |

`--print` names the folder each command is started in, for example `cdl (in <work area>/verification): xcalibre -cdl …`. `--print` and `--print-run` show the SPF file in use with its modification time, or the pattern that matches no file; `--print` also has one line on the config file: whether it is passed, its text, its full path and its state.

`--prep` only reads the setup file. A setup file of an older version is converted with the first save in the window.

```bash
# libraries, and cells of one library
python3 emir.py --libs
python3 emir.py --cells mylib

# show what would run, without a setup file
python3 emir.py --print --lib mylib --cell mycell

# run the three extraction steps and check the result file
python3 emir.py --prep --lib mylib --cell mycell

# the power SPF file of one run date, for the deck
python3 emir.py --print-run --spf 'LPE_RUNS/{cell}_20261223/{cell}_{corner}_{temp}C.pwr.spf'

# the three steps with the config file, for the power SPF file of the EM/IR flow; emir.cfg must be there
python3 emir.py --prep --lib mylib --cell mycell --target-pwra yes

# repeat only the parasitic extraction of a saved setup; its result file of today is deleted first
python3 emir.py emirtool.json --prep --steps lpe --overwrite

# deck and command of the EM/IR run, then the run
python3 emir.py --print-run --mode emir
python3 emir.py --run --mode emir

# the waveform file of the last initial run
python3 emir.py --waves

# deck of another cell, in its own block folder
python3 emir.py --print-run --mode emir --cell blk_a --rundir 'emir_runs/{cell}'
```

Ctrl+C, SIGTERM and SIGHUP stop the running step and end `--prep` and `--run` with `cancelled`.

## Files written by the tool

| File | Content |
|---|---|
| `emirtool.json` | the setup, in the start directory or at the path given |
| `emirtool.json.before-0.14.0` | copy of a setup file with the table of the config file, made once by the first save: see [Change in 0.14.0](#change-in-0140-for-users-of-older-versions) |
| `<work area>/emirtool_runs/prep/<cell>/run.json` | record of the last run: commands, times, exit codes, checks, deleted result files, path and SHA-256 of the config file |
| `<work area>/emirtool_runs/prep/<cell>/<step>.console.log` | console output of each step of the last run |
| `<work area>/emirtool_runs/xa/<cell>/<mode>/` | record and console log of the last XA run: command, deck and its SHA-256, names of the variables set, `XA_SSL2`, change of the `swin` line, stop time, whether the text waveform file was asked for, checks |
| `<work area>/emirtool_runs/written.json` | hashes of the files EMIRTool wrote |
| instance file, signal file, deck, output directory | in the EMIR folder, paths from the setup |
| `<work area>/emir_runs/<block>/<file>` | the text files saved with **Save** in the tab **Files**; an empty file after **New file…** |

The config file `emir.cfg` is not among them: EMIRTool never writes it. Missing directories of these files are created, except the verification folder and folders in it. The records hold no values of environment variables except `XA_SSL2`. All other files come from the tools.

## Verification status and limitations

**Verified on synthetic data.** Unit tests cover the commands, the checks of the config file, every validation rule, the checks, stop and close, the command line and the window. Stubs in `tests/` take the place of `xcalibre`, `vcd2vec` and `xa`. The commands are compared with the engineer's description character by character; the path of the GDS file and the name of the power SPF file follow the engineer's statements of 2026-12-23. The libraries folder is tested on synthetic folder trees.

**Waves: synthetic files only.** The reader was tested on files written for the tests in the expected layout, against a second, slow reader and calculation. That proves the arithmetic, not the layout: no file of `xa` has been read.

| Statement | Basis |
|---|---|
| the line in the deck, its place, what wins over it | manuals, by page: Command Reference Y-2026.03 p. 271-273, User Guide X-2025.06-SP2 p. 44-45. Not tried with the installed version |
| layout of the `.out` file | expected, not confirmed; listed by `--unchecked` |
| name of the file, names of the parts of a split file | not known; the tab lists `*.out` and `*.out.*` |
| unit of the time and of the voltage | found by comparison with the run, see [Units](#units) |
| unit of the current | not known |

**Results: synthetic files only.** The reader of the result files and the map were tested on files written for the tests, and the map against a second, slow calculation of each pixel. The join of two tables was compared with a slow join, name by name, and the search of folders with a slow search. The viewer on its own ran as a program on such files only. No file of a real run has been read yet. The engineer's report of 2026-12-23 shows the header of one EM table and one IR-drop table:

| Column titles | EM table | IR-drop table |
|---|---|---|
| Confirmed by that report | Resistor, Layer, I,current, I/Imax, I,threshold, X, Y, Violation Level, EM Length, Width, Length, Wire Length1 and 2, Wire Width1 and 2 | Resistor, Layer, Voltage, Time, IRDrop in mV and in %, Vmax, X, Y, Level |
| Guessed from the names of the columns in the manual (EMIR p. 236-239) | X2, Y2, Area, Time, J,current, J/Jmax and the titles of all further columns | X2, Y2 and the titles of all further columns |

The header of the IR-drop table states no unit for X and Y; um is assumed. A guessed title that turns out to be different is not lost: the column is kept, **Details…** above the map names it as unknown, and **Check result files** ends with `RESULTS FAIL`. `python3 emir.py --unchecked` lists every guess.

**Files: synthetic folders only.** The tab **Files** was tested on macOS with Python 3.9 on folders written for the tests. It has not run on the server, on Linux or on a network file system.

**Not verified.** The engineer has tested an earlier version on the server; version 0.17.0 has not been run with the real tools. That `xcalibre` reads the `emir.cfg` at the top of the work area is the engineer's description. The stub models it: in the tests it reads the file from a folder they name. The development tests ran on macOS with Python 3.9; the functions to try on the server are listed in [First run on the server](#first-run-on-the-server).

**Open questions for the engineer**

1. **Command:** is `xcalibre` an executable file, or an alias or function of the shell?
2. **End of the command:** does the wrapper wait until the job has ended, or submit it and return? In the second case the files are checked too early.
3. **Helper processes:** does the wrapper leave processes running after it has ended?
4. **Thresholds:** what do `-res` and `-cap` mean, and in which units?
5. **Allowed values:** which values does `-mode` accept?
6. **Second config file:** when `verification` holds an `emir.cfg` too, which of the two does `xcalibre` read? EMIRTool warns and does not block the run.
7. **Complete run:** which text ends the log of a complete `xa` run (`run.done_text`)?
8. **Several supplies:** do several `set_powernet_option -supply_node` lines add up, or does the last one win?
9. **Single pins:** does the signal file need `<2>` rewritten in the way bus ranges are?
10. **Initial run:** does `xa.cfg` keep `set_ra_option -pwra 1` during the initial run? EMIRTool leaves the file as it is and shows a warning.
11. **Signal file layout:** EMIRTool writes the parameter lines before the pin lines. Does `vcd2vec` accept that order?
12. **Place of the config file:** `xcalibre` is typed in `verification` as `-cfg emir.cfg`, and `emir.cfg` is at the top of the work area (engineer's statements of 2026-12-23). How does the wrapper find the file there? EMIRTool only checks that it is there. Whether the wrapper has ever read the `verification/emir.cfg` of the versions before 0.14.0 is not known either.
13. **Instance, signal and vector files:** in which folder are they kept, and in which one is `vcd2vec` typed? Assumed: the EMIR folder for both.
14. **Libraries folder:** is every folder in `versic_libs` one library, every folder in a library one cell, and every folder in a cell one view? Assumed: yes.
15. **Other entries:** does the folder of a library hold folders that are not cells? Assumed: none, except names that begin with a dot; files are ignored.
16. **Special characters:** do names with characters such as `-` or `.` exist, and is the folder of a cell `my-cell` named `my#2dcell`? Assumed: `#` and two hexadecimal digits stand for one character. Which name does the block folder of such a cell have? `emir_runs/{cell}` takes the name in the field **Cell**, here `emir_runs/my-cell`.
17. **Keys for the power SPF file:** which keys of the config file make `xcalibre` write the `.pwr.spf` file, besides `TARGET_PWRA: YES`? EMIRTool expects the power SPF file whenever it passes the config file, and does not look into the file.
18. **Resistor names:** does a resistor have the same name in the EM files and in the `vmax` file of a run? The join of two tables depends on it. Assumed: yes.
19. **Net line:** does the `vmax` file of a real run have the line `Processing net:`, with the net spelled as in the EM files? Only tables of several nets depend on it.
20. **Titles of `x2 y2`:** which titles do these columns have in the header of a real file? `X2` and `Y2` are still a guess.
21. **Text waveform file:** does the installed `xa` write a `.out` file with the line of the check box? What is its name: `xa.out`?
22. **Layout and units:** does **Check waveform file** end with `WAVES PASS`? If not, what does **Describe file** show? Do `waves.stop` and `waves.voltage` pass?
23. **Peak:** is the peak at the same time, with the same value, as in your own waveform viewer? This answers the unit of the current too, and whether a value holds or runs in a straight line until the next one.
24. **Split and size:** how large is the `.out` file next to the `.fsdb`, and does `xa` split it?

**Limitations**

- **One run per cell and work area:** two EMIRTool sessions on the same cell write the same files. There is no lock.
- **Setup file open twice:** the window keeps its setup in memory and overwrites changes made to the file by another program.
- **Braces in the EMIR folder:** a folder whose name holds `{` or `}` cannot be entered, because braces mark the placeholders.
- **Processes outside the group:** **Stop** reaches the process group of the step. A process that starts a session of its own, or a job on another host, is not stopped.
- **Waves:** see [Limits of the waveforms](#limits-of-the-waveforms).
- **Results:** see [Limits of the map](#limits-of-the-map).
- **Files:** see [Limits of the editor](#limits-of-the-editor).
- **Process left behind:** a step ends with the process EMIRTool started. A helper process that outlives it is left running and is not waited for.

## First run on the server

A checklist of the functions, done in the window. Do the rows in this order: each one uses the results of the rows before it. Two programs are started by typing, with the [aliases](#requirements-and-installation) or in full:

| Alias | Full command | Typed in |
|---|---|---|
| `emirpy` | `source <path>/EMIRTool/emirpy/bin/activate.csh`, in `bash` without `.csh` | each new shell, first |
| `emir` | `python3 <path>/EMIRTool/emir.py` | the work area, `.../workareas/<user>` |
| `emirview` | `python3 <path>/EMIRTool/emirview.py` | `emir_runs` in the work area |

**Cell for the checklist:** one whose block folder `emir_runs/<cell>` holds `xa.cfg`, `ra.ratcl`, the models file, the raw pin file from Virtuoso and the VCD file.

**Before row 7,** copy files made by hand to another folder: `I0.subckt`, `<cell>.sig`, `<cell>.vec`, `<cell>_initial.sp` and `<cell>_emir.sp`. EMIRTool writes files with these names. The copies are for the comparison. When a question names one of them before a run, press **Run anyway**.

| Function | In the window | Works when |
|---|---|---|
| 1. Start | `emirpy`, then `emir` in the work area. Look at all five tabs, Ctrl+1 to Ctrl+5 | The window opens. No label is cut. **Waves** and **Results** show no message about `numpy` |
| 2. Folders | Read the lines under **Work area**, **Verification folder** and **Libraries folder** | Each reads `exists` |
| 3. Library and cell | Open the list **Library** and select the library. Open the list **Cell** and select the cell | The lines under the lists, `… libraries` and `… cells`, give the numbers of the Library Manager. **EMIR folder** shows `emir_runs/{cell}`; type it once if not. The line under it reads `exists`, and its tool tip shows the path `…/emir_runs/<cell>` |
| 4. Commands | Tab **Preprocessing**: check **CDL netlist**, **GDS stream** and **Parasitic extraction** only. Press **Commands…** | Three `xcalibre` commands, each equal to the one typed by hand. The line above each ends with `started in …/verification` |
| 5. Extraction | Step **Parasitic extraction**: uncheck **Give the config file (power SPF file)**. **Run steps** (Ctrl+R). When a question lists existing files: **Overwrite** if they may be deleted | The status bar reads `PREP PASS: 3 of 3 steps ok`. The column **Last run** reads `ok` for the three steps. The line below **SPF file** shows the file of today, `…C.spf`, and `exists` |
| 6. Power SPF file | Uncheck **CDL netlist** and **GDS stream**. Step **Parasitic extraction**: check **Give the config file (power SPF file)**. **Run steps** | Before the run: the line below **Config file** reads `exists`, and **Command** ends with `-cfg emir.cfg`. After it: `PREP PASS: 1 of 1 steps ok`, and the line below **Power SPF file** shows the file of today, `…C.pwr.spf` |
| 7. Stimulus files | Check **Instance file**, **Signal file** and **Vector file** only. Fill in their forms until the badge at the top right begins with `No problems`. **Run steps** | `PREP PASS: 3 of 3 steps ok`. In the step **Instance file**, **Comparison** reads `same pins in the same order`. The three files in `emir_runs/<cell>` equal the copies |
| 8. Files of a block | Tab **Files**: click the block of the cell. **New file…**, type `check.txt`, **Create**. Type a line, **Save** (Ctrl+S). **Rename…**, type `check2.txt`, **Rename** | The status bar reads, one after the other, `created <cell>/check.txt`, `saved <cell>/check.txt, … bytes` and `renamed <cell>/check.txt to check2.txt`. The list shows `check2.txt` and no `check.txt`; the line is still in the editor. Delete `check2.txt` by hand afterwards |
| 9. Deck | Tab **Run**: select **EM/IR run** and fill in the form. Read **Deck** on the right, or press **Deck…** | The badge begins with `No problems`; warnings may follow. The deck matches the one written by hand |
| 10. Initial run | Select **Initial run**, check **Text waveform file (.out) for the tab Waves**, **Run XA** (Ctrl+R) | The status bar begins with `RUN PASS`, or with `RUN UNVERIFIED: run.done_text is not set` as long as **Completion text** is empty |
| 11. Waveform file | Tab **Waves**: **Last run**, select the file, **Check waveform file** | The list shows the `.out` file. The last line of the dialog begins with `WAVES PASS` |
| 12. Time window | **Load**. Select the supply current in the list below the plot, **Peak**. Drag across the peak, **Add window to Time windows** | The text below **Load** has the line `Time in …, from the stop time of the run`. The peak is at the time your own waveform viewer shows. The status bar reads `Time windows on the tab Run: row … added` |
| 13. EM/IR run | Tab **Run**: select **EM/IR run**, uncheck **Text waveform file (.out) for the tab Waves**, **Run XA** | Before the run: the table **Time windows** has the row, and the line below it shows the new `swin` line. After it: `RUN PASS`, or `RUN UNVERIFIED` as in row 10 |
| 14. Result tables | Tab **Results**: **Last run**, **Check result files** | The list shows the tables of the run. The last line of the dialog begins with `RESULTS PASS` |
| 15. Map | Select an EM table, **Load** | The first of the **worst rows** below the map equals the first row XA lists for that net and analysis: resistor, layer and value. The map looks like the layout of the net, or the notice about `x2` and `y2` is there |
| 16. IR-drop map | Select the `vmax (IR drop)` table of a net. **Shapes from** names an EM table, such as `imax (EM)`. **Load**, then **Details…** above the map | The map shows wires, not dots. **Details…** gives three numbers: resistors drawn with the shape of the EM row, resistors without an IR-drop row, IR-drop rows without an EM row. The last two are small, or their lines are not there |
| 17. Layers and rows | Click a layer in **Layers**, and again to end. Click a wire in the map. **Worst rows** | The layer keeps its colours, the others turn grey. The list below the map reads `… rows at this point`. **Worst rows** brings back `100 worst rows of …` |
| 18. Change of the cell | Select a second **Cell** that has a block folder. Look at **Run** and **Files**. Tab **Results**: **Last run** | On **Run**, the paths of the deck, the output directory and the RA Tcl file lie in `emir_runs/<second cell>`. **Files** has that block open in the list; a file of the first block stays in the editor. **Results** shows the last run of that block, or a message begins with `No result folder: there is no run folder` and names it |
| 19. Viewer on its own | Close EMIRTool (Ctrl+Q). `emirview` in `emir_runs`. **Load** the table of row 16 | The newest run is selected under **Subfolder**; with one run only, this list is not there. The tables and the map are those of the last EM/IR run. `emir_runs` has no new file |

- **Row 2, `does not exist` under Verification folder:** run `xcalibre -config` as usual first.
- **Row 6, `does not exist: EMIRTool does not write it`:** the config file is not at the path shown. Correct **Work area**, or put the file there.
- **Row 6, warning "another file of this name exists":** an `emir.cfg` lies in `verification` too, possibly from an older version. Click the badge to read the warning. Report which of the two files `xcalibre` reads, if known. Remove or rename the second file if it is not wanted.
- **Row 10 writes no binary waveform file.** For the comparison of the peak in row 12, use the `.fsdb` of an earlier initial run with the same deck. Without one, start an initial run with the box unchecked before row 10.
- **Row 11, `WAVES FAIL`:** press **Describe file**. Report its text and the name of the failed check with its line number, never the `FAIL` line itself.
- **Row 14, `RESULTS FAIL`:** report the titles it names as unknown, or the line number it could not read, in own words.
- **Row 16, wires:** with `x2 y2` in the line `asciicols em` they have the drawn shape. Without, they run between the two ends in the `vmax` table, and a resistor with one end there is a square.
- **Row 16, first number 0:** the names of the resistors differ in the two tables (question 18).
- **A step or run that is not `ok`:** double-click its row in the table at the bottom of **Preprocessing** or **Run**. The dialog lists the checks by name.

**What to report back,** in own words and without files or logs: the verdict of each row without project names, the names of failed checks, the numbers of rows 3 and 16, and the answers to the [open questions](#verification-status-and-limitations).

**Optional, for whoever maintains the installation, not part of the checklist:** `./setup_emirpy.sh --test` also runs the unit tests of the tool.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Problem "`xcalibre` is not found on PATH" | the command is an alias, a function, or not set up in this shell. `which xcalibre` or `alias xcalibre` shows what it is; enter the path of the script behind it |
| A step is `not started` with "Exec format error" | the script has no interpreter line (`#!`). Enter the interpreter before the path, for example `/bin/sh /path/xcalibre` |
| Problem "the verification folder … does not exist" | run `xcalibre -config` in the work area, outside EMIRTool, or correct **Work area** or **Verification folder** |
| Warning "the folder … does not exist. EMIRTool does not create it" | the folder of the CDL or GDS file is missing, or the one of a power SPF file entered without a pattern. Create it when the step fails, or correct the path |
| Problem "EMIRTool makes no folder in the verification folder" | a file or folder of EMIRTool is entered in a missing folder there. Create the folder, or correct the path |
| Note "the step config was removed in version 0.4.0" | the setup file is from an older version. Nothing to do: its section `config` is dropped with the next save |
| The list of **Library** or **Cell** is empty | the line below the field says why. Check **Work area** and **Libraries folder**; `--libs` prints the folder that is read |
| A library or cell is missing from the list | it lies in another folder, for example a library that is only named in the library definitions. Type the name: it is accepted, and the warning does not block the run |
| Warning "there is no library …", "there is no cell …" or "has no view …" | the name is spelled differently on disk, or the layout of the folder differs from the assumptions (questions 14 to 16). The run is not blocked |
| Opening a list takes long | the folder is read over the network. Report the time that `--libs` or `--cells` prints; an empty **Libraries folder** switches the lists off |
| Problem "`run.rundir` is empty" | the field **EMIR folder** above the tabs is empty. Enter `emir_runs/{cell}`, or another folder |
| Problem "run.rundir: {cell} has no value: choose the cell" (or "{lib} … choose the library") | the EMIR folder is named after the cell, and none is selected. Select **Cell** (or **Library**), or use `--cell` (`--lib`) |
| Problem "run.rundir: the cell … is not the name of one folder" (or "the library …") | the name is `.` or `..`, or holds a `/`. Correct **Cell** or **Library** |
| Problem "run.rundir: unknown placeholder …" or "stray brace …" | **EMIR folder** takes only `{cell}` and `{lib}`. Correct the text |
| Problem "the EMIR folder … does not exist" | the XA run needs the folder with `xa.cfg` and `ra.ratcl`. The message shows the path with the names filled in. Correct **Cell** or **EMIR folder**, or make the folder |
| "needs --overwrite", or the question "Files to delete before the run" | result files of an earlier run exist, and `xcalibre` would leave them as they are. Confirm with `--overwrite` or **Overwrite**, or move the files away to keep them |
| An extraction step is `not started` because a file "exists" | the file appeared or changed after the question, or the date changed during the run. Start the run again: the question then names the file |
| An extraction step is `not started` because a file "cannot be deleted" | the folder of the file is not writable for this user. Correct the permissions, or delete the file by hand |
| `cdl.fresh` or `gds.fresh` fails with "unchanged" | the file existed and the step left it as it was. Run again with **Overwrite** or `--overwrite` |
| Problem "cfg_file: the config file … does not exist. EMIRTool does not write this file …" | the message shows the full path that was looked for. Put the `emir.cfg` in use there, correct **Work area** or **Config file**, or switch the box off for a plain extraction. A text that begins with `../` leads out of the work area: enter `emir.cfg` |
| Problem "cfg_file: the config file … is a folder" or "… cannot be read" | the field names a folder, or the file has no read permission for this user |
| Warning "another file of this name exists: …" | an `emir.cfg` lies in the verification folder too, for example one that EMIRTool up to 0.13.0 wrote. It is not known which one `xcalibre` reads. Remove or rename it if it is not wanted |
| `lpe.cfg` fails, or the extraction is `not started` because the config file "cannot be read" | the file was changed or removed during the run. Run the extraction again |
| "unrecognized arguments: --write-cfg" | the option no longer exists: EMIRTool does not write the config file since version 0.14.0. Make `emir.cfg` by hand at the top of the work area |
| "no file matches …pwr.spf", with a hint to check the box **Give the config file (power SPF file)**, in the step **Instance file** or the tab **Run** | there is no power SPF file: the extraction ran without the config file. Check the box and run the step **Parasitic extraction** again |
| "no file matches …pwr.spf", with the hint that the config file must hold `TARGET_PWRA: YES` | the extraction has not run yet with the config file, or the file does not hold that line. Correct the file by hand and run the step again |
| Problem "`-cfg` would be given twice" | the box is on and the extra arguments of the extraction hold `-cfg`. Remove it there, or switch the box off |
| Note "the config table was removed in version 0.14.0 …" | the setup file is from an older version. The note names the state of the box that was carried over; check it once. The note ends with the first save in the window |
| "cannot write setup …: its former content cannot be kept as …" | the copy of the old setup file could not be made, and nothing was saved. Correct the permissions or the free space of its folder |
| "setup …: version 5 is not supported" | an older EMIRTool reads a setup file of 0.14.0 or newer. Update it, or use the copy `emirtool.json.before-0.14.0` |
| "unrecognized arguments: --power-extract" | the option of version 0.8.0 is now `--target-pwra yes` or `no` |
| `lpe.output` fails with "no file matching", or "no file matches" in another place | the message shows the pattern that was searched, seen from the verification folder. Compare it with the folder and file in `LPE_RUNS`: cell, corner and temperature are those of the form. When the wrapper names the file in another way, change **SPF file** or **Power SPF file**, for example to `LPE_RUNS/{cell}_{date}/*.pwr.spf` |
| Warning "… files match in one folder, the newest is used" | the pattern of the SPF file has a wildcard and fits several files of one run folder. The placeholders `{corner}` and `{temp}` make it exact, as in the default |
| Warning "temp is no whole number" | the spelling of such a temperature in the file name is not known. When no file is found, write that part of the name into **SPF file** or **Power SPF file** in place of `{temp}` |
| Note "spf_file was the former default" | the setup file is from version 0.5.0 or older. Nothing to do: the new default finds the file in `LPE_RUNS` |
| `lpe.fresh` fails with "unchanged" | only files of earlier runs match: this run wrote none with the expected name. With a wildcard in the field, or with `-cfg` among the extra arguments, the file of this run may have existed already: delete it, or use the placeholders of the default. Otherwise the console log shows why; look for a new folder in `LPE_RUNS` |
| `lpe.fresh` fails with "is modified later and unchanged" | an older file has a later time than the new one, for example after a copy, and later steps would use it. Remove it from the run folder, or enter the date in place of `{date}` |
| "the pins of … differ from the power SPF file" | the instance file is older than the extraction or was made by hand. Run the step **Instance file** again |
| "the pins of … are not compared" | the file named in the message is missing, defines another cell, or has its first `.SUBCKT` line behind the first 4 MiB. Run the step **Instance file**, which reads the whole file |
| A step ends at once and its file is missing | the wrapper may submit a job and return (question 2) |
| `Could not load the Qt platform plugin "xcb"` | run the [Qt report](#qt-report) in the same shell; the next rows explain its lines |
| `Could not find the Qt platform plugin "…" in ""` without a list of available plugins, a segmentation fault at the start, `qt.plugins` fails, or "the window does not open: PyQt5 5.15.12 is not usable" | PyQt5 5.15.12 is installed. Run `setup_emirpy.sh` again: it installs the version of `requirements.txt` |
| The same message with another version of PyQt5 | Qt sees no plugin at all. The report shows where it looks (`PluginsPath`, `library path of Qt`) and which variant starts; set `EMIRTOOL_QT_ENV` to that one. Version 0.3.2 removed the Qt plugin variables: update EMIRTool |
| `… cannot open shared object file` | a system library is missing. Install the X11 libraries of [Requirements and installation](#requirements-and-installation) |
| `Cannot load library … symbol …, version Qt_5_PRIVATE_API not defined …` | a library of another Qt 5 is loaded; the text in parentheses begins with its file. Versions before 0.3.2 did not correct `LD_LIBRARY_PATH`: update EMIRTool. Otherwise check that `EMIRTOOL_QT_ENV` is not `keep` and that `LD_PRELOAD` names no Qt library |
| Blank window over `ssh -X` | `export QT_X11_NO_MITSHM=1` before starting |
| "the GUI cannot start" | the environment `emirpy` is not enabled in this shell, or PyQt5 is missing. Enable it, or run `setup_emirpy.sh` |
| `SETUP FAIL: python.version` | no Python 3.8 or newer was found. Name one with `--python EXE` |
| `SETUP FAIL: python.modules` | the Python was compiled without the development files of zlib or OpenSSL (`ssl`). Name a complete interpreter with `--python EXE`, and add `--recreate` when the environment exists already. When there is none, have Python installed from the system packages, or compiled again with these files present |
| `No module named '_ctypes'` | EMIRTool needs no `ctypes` since version 0.3.1. Update EMIRTool and run `setup_emirpy.sh` again; an existing environment stays valid |
| `SETUP FAIL: pip.install` | the lines above it are the end of the output of pip. Without network access, use `--wheels DIR` |
| `import.PyQt5` passes, `qt.offscreen` or `qt.display` fails | read the Qt report below the check; the rows above explain its lines |
| "The results need numpy, which cannot be imported" on the tab **Results** or in the viewer | numpy is missing or does not fit this Python. Run `setup_emirpy.sh` again and read the line `import.numpy`. The other tabs work without it |
| "the waveforms need numpy, which cannot be imported" on the tab **Waves** | as in the row above |
| "No text waveform file (…) in …" on the tab **Waves** | the run was made without the check box **Text waveform file**, or another setting won: `-wavefmt`, or `set_waveform_option` in `xa.cfg`. If neither, report the names of the new files in the output folder by their endings |
| "… line …: a line that is not known", or another error with a line after **Load** on the tab **Waves** | the layout differs from the expected one. Press **Describe file** and report its text and the line number, not the message: it quotes the line |
| "Time unit not confirmed: no time window can be added" | the line `FAIL waves.stop` or `FAIL waves.complete` above it says why: the run was stopped, the file is one part of several, or its unit is not known. Type the window on the tab **Run** by hand |
| The plot shows no supply current after **Load** | the names in the file differ from `i(v<net>)` and `isub(<instance>.<net>)`. Find them with the filter **Signals**, check them, press **Plot** |
| Problem "run.extra_lines: line … sets the waveform format …" | remove that line from **Additional lines**, or uncheck **Text waveform file** |
| Warning "… it wins over `set_waveform_option -format out` in the deck" | remove the setting it names, or the run writes no text file |
| "there is no run folder …" on the tabs **Waves** and **Results** | there is no run of this cell in the mode selected on the tab **Run**. Select the cell and the mode, or enter the folder |
| "No result table (.ascii) in …" | the run has not reached phase II, or `raformat` in the RA Tcl file does not name `ascii`. Or the tables lie deeper than the text says: choose a folder nearer to them, or give the viewer on its own a larger `--depth` |
| "Stopped after 5,000 folders: there may be more." | choose a folder nearer to the tables |
| A table is listed under a wrong net | the output prefix holds a `-`: start `emirview.py` with `--prefix` |
| "… line …: … fields, expected …" after **Load** | the row does not fit the titles. The run may still have been writing: load the file again after its end. Otherwise report the line in own words |
| "changed after it was read: load it again" | the file was written again since **Load**; the fields of a row are read from the file when it is selected |
| The map shows dots instead of wires | the table was loaded alone, or the second table has no matching rows: see [Shapes from a second table](#shapes-from-a-second-table) and [Notices](#notices) |
| "0 resistors drawn with the shape of the EM row" above the map | the resistor names of the two tables differ (question 18), or one of two tables of several nets has no lines `Processing net:`. Set **Shapes from** to `none` to see the table alone |
| "the second table cannot be used: …" | the text names the fault in that table. Choose another one under **Shapes from** or **Ends from**, or `none` |
| "The folder …/emir_runs does not exist yet" on the tab **Files** | **Work area** names another folder, or the block folders are kept elsewhere. Correct the field; the tab reads no other folder |
| A file or block is missing on the tab **Files** | press **Rescan**. Files in sub-folders of a block are not listed |
| "The name … is taken by …" after **New file…** or **Rename…** | the folder holds that name already, perhaps as a sub-folder, which the list does not show. Choose another name |
| **Rename…** is grey on the tab **Files** | the tool tip gives the reason: no file is selected, or a run works in this block |
| "Not created: … Permission denied" or "Not renamed: … Permission denied" | the block folder is not writable for you |
| "Read-only: no write permission in the folder …" on the tab **Files** | saving makes a new file in the block folder, so the folder must be writable too |
| "setup … is not valid JSON" | the file is left as it is. Correct it, or move it away to start with the defaults |

## Files and development

| Path | Content |
|---|---|
| `emir.py` | launcher |
| `emirview.py` | launcher of the results viewer on its own |
| `setup_emirpy.sh` | creates, updates and checks the Python environment `emirpy` |
| `requirements.txt` | packages of the environment |
| `emirtool/xcalibre.py`, `vcd2vec.py`, `xa.py` | one registry per tool: every switch and command; the only places where they are spelled |
| `emirtool/setup.py` | setup data model and JSON file |
| `emirtool/core.py` | shared parts: checks, paths, value rules, ownership of files, run record |
| `emirtool/extract.py` | the steps `cdl`, `gds` and `lpe`: commands, place and checks of the config file, validation, checks |
| `emirtool/subckt.py`, `signals.py`, `internal.py` | instance file, signal file and VCD scopes, both steps as commands |
| `emirtool/prep.py` | the preprocessing chain |
| `emirtool/libscan.py` | libraries, cells and views of the libraries folder; warnings of the selection |
| `emirtool/deck.py`, `xarun.py` | deck; checks, start and judge of the XA run |
| `emirtool/runner.py` | processes: chain, console log, stop |
| `emirtool/results.py`, `asciimap.py` | names of the result files, search of folders, check; reader of the tables with the list of the column titles (imports numpy) |
| `emirtool/mapgeom.py`, `mapdata.py`, `mapview.py` | shapes, picture and selection; data and notices of a loaded table; colours and view |
| `emirtool/mapjoin.py` | join of an EM and an IR-drop table by resistor name |
| `emirtool/wavefile.py` | reader of the text waveform file, arithmetic of the curves (imports numpy; no module besides this one and `asciimap.py` does) |
| `emirtool/waves.py`, `waveshape.py` | files, units, check and window row of the tab **Waves**; **Describe file** |
| `emirtool/background.py` | threads of the tabs **Waves** and **Results** |
| `emirtool/blockfiles.py` | text files of the block folders: list, reading, writing, new files, new names, the name `emir_runs` |
| `emirtool/cli.py` | command line |
| `emirtool/gui/` | window: `app.py`, `mainwindow.py`, the tabs `prep_tab.py`, `run_tab.py`, `waves_tab.py`, `results_tab.py` and `editor_tab.py` (tab **Files**), `results_view.py` with `results_parts.py` (the results viewer of both windows), `viewer.py` and `viewerwindow.py` (its window of its own), `plotwidget.py` (plot), `mapwidget.py` (map), `forms.py` (field texts, link between fields and setup), `runpanel.py`, `widgets.py`, `theme.py`, `qt.py` (the only import of PyQt5), `qtenv.py` (environment of the window and of the tools), `qtreport.py` (Qt report) |
| `tests/` | unit tests, the stubs `fake_*.py`, `window_driver.py` and `viewer_driver.py` (run the two windows as programs of their own), `mapfiles.py` and `wavefiles.py` (synthetic result and waveform files), `bench_results.py` (load and drawing time, started by hand), `golden/` with the expected decks |
| `docs/make_screenshots.py` | regenerates `docs/screenshots/*.png` from synthetic data |

**Tests** (846 tests, about 240 s):

```bash
PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests
```

**Screenshots:**

```bash
QT_QPA_PLATFORM=offscreen python3 docs/make_screenshots.py
```

**Confirming a switch or key.** Set `verified=True`, the source and the note of its entry in the registry of the tool. The form, the validation and `--unchecked` follow; the tables above are kept by hand and checked by `tests/test_registry.py`.

**Version control policy.** Netlists, layouts, extraction results, waveforms, setup files, config files and logs are design data or tool output and are never committed; `.gitignore` excludes them. The screenshots show synthetic data only.
