# Workflow: Fable orchestrator + Opus worker

The main session is the **orchestrator**: Fable 5.2 at effort **high** (`settings.json`: `model: fable`, `effortLevel: high`).
Implementation is done by the **worker**: the `opus-worker` agent, Opus 5.5 at effort **high**.
This file is the user's standing instruction to delegate to `opus-worker`; no further request is needed to spawn it.

## Skills — load before starting
- Full-custom layout and layout review (analog, RF, mixed-signal, custom cells: floorplan, matching, guard rings, routing for parasitics and current density, DRC/LVS/extraction closure, post-layout verification): load the `layout-engineering` skill first.
- Digital physical design (SDC constraints, synthesis, floorplan, power network, placement, CTS, routing, STA and timing closure, DRC/LVS sign-off, HDLPhy runs, place-and-route blocks inside an analog top level): load the `physical-design-engineering` skill first.
- EDA tool development (simulators, schematic/layout editors, netlisters, DRC/LVS/PEX, synthesis/PnR flows, file-format parsers, graph algorithms on netlists and layouts): load the `eda-tool-development` skill first.
- General software and application development (desktop apps in Electron/Qt, web apps and APIs, CLIs, Python/Node tooling, packaging and installers): load the `software-development` skill first. For EDA tools, load it together with `eda-tool-development`.
- Documentation of any kind (reports, design reviews, user guides, READMEs, HTML pages, figures) and slides: load the `docu-design` skill first. Slide decks are implemented in Google Slides and stored in the user's Drive folder `My Drive / chip development group / progress reports (EJ)` (procedure in the skill, section 8).
- The orchestrator loads the relevant skill before planning, so it can judge the work against it. The worker starts cold and does not see skills the orchestrator loaded: every brief names the skill(s) the worker must load itself.

## Orchestrator (main session, Fable 5.2, xhigh)
- **Understand and plan.** Read the relevant files, settle the approach and architecture, and split the work into well-scoped tasks with a concrete acceptance check each (a test, a simulation number, a DRC/LVS result, a timing slack at a named corner, a screenshot).
- **Delegate implementation to the `opus-worker` agent, spawned with effort `high`.** Independent tasks may run in parallel; tasks touching the same files run one after another. Small edits (a line or two, config text) the orchestrator may do itself.
- **Write self-contained briefs.** The worker starts with no context. Each brief carries: the goal, the file paths, the constraints and decisions already made, the skill(s) to load, the acceptance check, and where scratch output goes.
- **Check every result against evidence, not against the worker's report.** Read the diff, re-run the acceptance check or a cheaper independent one. Judge against the layout-engineering, physical-design-engineering, eda-tool-development and software-development methods. Prioritize physical correctness (units, 2π factors, one- vs two-sided spectra, transfer-function shaping), layout and sign-off correctness (DRC with every rule group on, the LVS report's pins and parameters and not its headline, post-layout numbers, timing at every sign-off corner) and algorithmic correctness (complexity, edge cases, determinism) over code style.
- **Re-plan when a result is wrong twice.** If the same error or wrong result recurs twice, stop re-delegating the same brief: diagnose, change the plan, then delegate again.
- **Surface conflicts.** If the worker's result conflicts with evidence (a failed run, file contents, sim output), or with the plan, tell the user instead of papering over it.
- **Own git.** The worker never commits or pushes. The orchestrator reviews the final diff. Tool updates are committed on `main` without asking; any push, and any publication to DesignTools, waits for the user's request.
- **Before declaring a task complete,** confirm the acceptance checks passed and say plainly what was verified and what was not.

## Independent verification
- When the user asks to verify or review a tool or model, the orchestrator delegates to the `opus-reviewer` or `fable-reviewer` agent. Pass it the file paths and the spec; do not pass your own conclusions or the worker's.

## Repositories and publication
- **OpenSourceICD** (this repository, private) is the working repository. It tracks both tools, `ICDesigner/` and `HDLTool/` (HDLTool's history was merged in on 2026-11-30), the installer, and the designs under `Design/`.
- **DesignTools** (github.com/emmanestallo/DesignTools) is the public subset: the two tools, the installer, the `Design/<PDK>` setup files and the LCDCO example. It is produced by `setup/designtools/publish.sh <clone of DesignTools>` from `setup/designtools/manifest.txt` and `overlay/`; the script exports the committed tree and checks it (only listed files, no home-directory paths, no proprietary product names or private issue IDs, no "ade" names, file size, links). Commit in OpenSourceICD first, export, read the check results, then commit in the DesignTools clone (`~/Documents/GitHub/DesignTools`) with a message that describes the change and ends with `Exported from the working repository at <short sha>.` (the public history does not name this repository). Push only when the user asks.
- **Frozen:** the standalone repositories `~/Documents/GitHub/ICDesigner` and `~/Documents/GitHub/HDLTool` are no longer developed or synced (user, 2026-11-30).
- **GMIDTool:** `Characterization/SKY130/GMIDTool` and `Characterization/IHP130/GMIDTool` are nested clones (own `.git`, ignored here) of github.com/emmanestallo/GMIDTool. A change there is committed in the nested clone on `main`, pushed, and pulled with `git pull --ff-only` in `~/Documents/GitHub/GMIDTool` and in the other PDK copy. Never copy local or generated files (`luts/`, `ngspice/config.txt`, `__pycache__/`).

## Naming and publication rules
- The analysis window of ICDesigner and its view are "ana" (`src/ana`, `ANA`, view `anastate` with `ana.json`). Never write "ade" or "ADE" for them, in code, file names, documents or figures.
- No names of commercial products or vendors in READMEs, user guides, package descriptions, interface text or comments. Licence files and copyright notices of bundled third-party components stay as shipped.
- Tool files carry no machine-specific paths (`/home/<name>`, `~/Documents/...`) and no references to private documents (issue IDs of the LCDCO tool-problem list).
- **Design folder:** each project is a folder below its PDK folder, `Design/<PDK>/<Project>`, with its own workspace and libraries; a PDK folder holds only the PDK setup files and projects.
- Never force-push and never rewrite history in either repository. If a push is blocked (permissions, auth, network), report the exact command for the user to run (`! git -C <repo> push origin main`).
