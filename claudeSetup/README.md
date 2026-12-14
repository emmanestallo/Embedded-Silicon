# Claude Code Setup for Embedded Silicon Engineers

A ready-made Claude Code project configuration for company work: an orchestrator and worker arrangement with the engineer in the middle, a guard hook that keeps the AI away from EDA tools and NDA-protected files, and eight engineering skills.

## Summary

- **Purpose:** the AI writes scripts, RTL, testbenches, budgets, checklists and documents; the engineer runs every tool and makes every decision.
- **Installation:** copy this folder into a repository as `.claude`, set three personal values, run the guard test.
- **Status:** the guard files are identical to the tested source setup. The three skills `digital-design`, `design-verification` and `emir-analysis` are new and have not yet been used on a project.

## Contents

| Path | Purpose |
|---|---|
| `CLAUDE.md` | Project instructions: engineer-in-the-middle rules, confidentiality, guardrail, skills, orchestrator workflow, git rules |
| `settings.json` | Model (`fable`), effort (`high`) and the two hooks that start the guard |
| `agents/opus-worker.md` | Implementation worker (Opus, effort high) |
| `agents/opus-reviewer.md`, `agents/fable-reviewer.md` | Independent reviewers; they do not modify the repository |
| `hooks/guard.py` | Guard hook, run before every tool call and on every prompt |
| `hooks/guard_config.json` | The guard's lists: protected extensions and folders, EDA commands, pasted-output patterns |
| `hooks/test_guard.py` | Self-test of the guard |
| `skills/<name>/SKILL.md` | The skills listed below |

## Skills

| Skill | Use |
|---|---|
| `digital-design` | Micro-architecture and RTL: clocks, resets, crossings, FIFOs, fixed-point arithmetic, register maps, lint and CDC setup |
| `design-verification` | Functional verification: plan, testbench, reference model, assertions, formal, coverage, regressions, gate-level and mixed-signal simulation setup |
| `emir-analysis` | Electromigration and IR drop: budgets, static and dynamic drop, power and signal EM, run and report-checking scripts, digital and full-custom |
| `physical-design-engineering` | Constraints, synthesis, place and route, timing closure and sign-off in the Synopsys flow |
| `layout-engineering` | Full-custom layout support and review in the Cadence flow |
| `eda-tool-development` | Flow scripts, parsers, report post-processing, graph algorithms |
| `software-development` | General software and tooling |
| `docu-design` | Documents and slide decks in the house style |

## Requirements

- **Claude Code** with access to the Fable and Opus models.
- **Python 3** on the path as `python3`: the guard runs on every tool call, and a call is blocked when the guard cannot start.
- **Google Slides connector** (`claude.ai Google Slides`), signed in once with `/mcp`, for slide decks only.

## Installation

Run from the folder that holds `claudeSetup`; `<repository>` is the root of the target git repository.

```sh
cp -r claudeSetup <repository>/.claude
rm <repository>/.claude/README.md
echo ".claude/settings.local.json" >> <repository>/.gitignore
python3 <repository>/.claude/hooks/test_guard.py
```

- **Pass criterion:** the last command prints `OK`.
- **Existing `.claude` folder:** do not overwrite it; merge `CLAUDE.md`, `settings.json`, `agents`, `hooks` and `skills` by hand.
- **Start:** open Claude Code in `<repository>`. The hooks take effect at the start of the session.

## Personal Settings

| Setting | Where | What to set |
|---|---|---|
| Drive folder for slide decks | `CLAUDE.md` (one place), `skills/docu-design/SKILL.md` (two places) | Replace `<your initials>` in `progress reports (<your initials>)` with the name of the personal folder |
| Template deck | `skills/docu-design/SKILL.md`, section 8 | Confirm read access to the linked template presentation |
| Tools | Stated to the AI at the start of a task | Installed simulator, lint, CDC, formal, coverage and EM/IR products with versions; the skills name products only as examples |
| Protected locations | `hooks/guard_config.json`: `protected_paths`, `protected_dir_names`, `protected_env_roots` | Paths and environment variables of the local PDK and tool installations |

After any change to `hooks/guard_config.json`, run `python3 .claude/hooks/test_guard.py` again.

## Rules in Brief

- **The engineer runs everything:** the AI starts no EDA tool and looks for none.
- **Protected files stay closed:** PDK data, vendor documents, tool reports and logs, simulation results, coverage databases and waveforms are seen by the engineer only.
- **Own source is open:** RTL, testbenches, constraints and scripts in the repository may be read and written by the AI.
- **Results are reported, not claimed:** a statement about a tool run is the engineer's report or a labelled expectation.
- **Pasted tool output is stopped:** resend the message with the prefix `#allow ` when the text is not protected.
- **A refusal by the guard is final:** only the engineer changes the guard's lists.

## Differences from the Source Setup

- **Removed:** the skills `analog-circuit-analysis`, `pll-system-analysis` and `rf-system-analysis`, and every reference to them.
- **Added:** the skills `digital-design`, `design-verification` and `emir-analysis`.
- **`CLAUDE.md` and agents:** RTL, testbenches and assertions named as work products; lint, CDC, formal, coverage and EM/IR tools and their reports added to the lists of tools not run and files not read; a line stating that the company's own source is not protected; review priorities rewritten for digital design, verification and EM/IR.
- **`docu-design`:** personal Drive folder replaced by a placeholder; examples reworded.
- **Not included:** `settings.local.json` (machine-local permissions).
- **Unchanged:** `settings.json`, `hooks/guard.py`, `hooks/guard_config.json`, `hooks/test_guard.py`.

## Proposed Guard Additions (Not Applied)

The guard's lists predate the three new skills. The entries below cover the tools and files of digital design, verification and EM/IR. They are not in `hooks/guard_config.json`: the lists are changed by the engineer, who checks the command names against the installed tools and then runs the guard test. All names are from public knowledge and are unverified.

| List | Proposed entries |
|---|---|
| `eda_commands.synopsys` | `vcf`, `vc_static_shell`, `urg`, `vlogan`, `vhdlan`, `redhawk`, `redhawk_sc`, `totem`, `pr_shell` |
| `eda_commands.cadence` | `imc`, `vmanager`, `jg`, `xmvlog`, `xmvhdl`, `xmelab`, `xmsim`, `hal` |
| `eda_commands.siemens` | `vopt`, `vcover`, `qverify` |
| `eda_commands.open_source` | `sby`, `ghdl`, `nvc`, `gtkwave`, `svlint`, `verible-verilog-lint`, `slang` |
| `protected_extensions` | `.ucdb`, `.ucd`, `.vdb` (coverage databases), `.evcd` (waveform), `.twf` (timing windows), `.ircx`, `.ictem` (foundry EM and interconnect technology) |
| `prompt_patterns` | a UVM report line, regex `UVM_(INFO\|WARNING\|ERROR\|FATAL)\b.*@\s*\d+`; a tool banner for the simulation, formal and EM/IR products in use |

Short command names (`jg`, `hal`, `imc`, `sby`, `urg`) match only as the command word of a shell call; confirm that none collides with a local script name.
