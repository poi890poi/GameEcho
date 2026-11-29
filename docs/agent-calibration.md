# Agent calibration tools

Use `python host/gameecho_lab.py --help`. All successful commands print JSON;
invalid input returns a nonzero exit status. Python 3.7+ and the standard library
are sufficient. The tool runs on the PC. It does not require an AI service or API
key; any agent that can execute commands and read JSON can operate it.

Read the [model design](parameterized-model.md) before starting a physical study.
The implemented loop generates profiles and evaluates supplied observations.
An agent must still use the existing replay runner and independent, device-specific
collectors. Automated synchronized PMU/GPU/DRAM/presentation/power collection is
not implemented by this command. Do not fill templates with guessed metrics.

## Prepare an immutable study

Keep all generated files under ignored `artifacts/`. Start with a compiled real
capture profile from the [POC workflow](poc.md), retaining human context, or an
explicit `calibrated-load` synthetic seed when PMU access is unavailable. Never
label estimated work units as measured instructions. The [controlled Genshin
study](controlled-calibration.md) provides a physical non-root example.

```sh
python host/gameecho_lab.py catalog
python host/gameecho_lab.py model --profile artifacts/profile.json --output artifacts/lab/game.model.json
python host/gameecho_lab.py contract --output artifacts/lab/contract.json
```

Complete `contract.json`: scene identity, conditions, measurement windows and
metrics. The template includes CPU time, instructions, GPU busy, DRAM bandwidth,
presented-frame p95 and power. Every metric is required once the study starts.
Choose only independently measurable metrics before initialization. Keep a
separate list of excluded goals in the experiment findings. The stock thresholds
are initial engineering choices; validate them for the intended use.

Conditions include the actual build(s), display settings, thermal/cooldown rules,
power boundary and charging path, network, and collector versions/event mappings.
Include the Git revision and APK/recorder/collector binary hashes in these
conditions so a runtime rebuild starts a new study instead of silently changing
the experiment. The collector must verify the installed binaries against them.
For different same-SoC phones, document both devices in this same conditions
object and accept the resulting portability limits. Use host-synchronized UTC
for run timestamps and aligned monotonic windows for measurements.

```sh
python host/gameecho_lab.py observation --contract artifacts/lab/contract.json --soc SM8250 --role reference --output artifacts/lab/reference.observation.json
```

Collect at least three independent real-game runs and have a trusted measurement
adapter fill the reference bundle. The generated template deliberately has null
measurements and false completion flags, so it cannot pass by accident.

Each bundle identifies `role`, `soc`, `scenario`, `conditions_sha256`, exact
analysis `windows`, and `profile_sha256` (null for the real-game reference).
Each run supplies:

| Field | Meaning |
| --- | --- |
| `run_id` | Unique measurement-session ID, never reused for another trial |
| `evidence_sha256` | SHA256 of the local raw measurement bundle or manifest; include hashes of each source artifact |
| `collected_utc` | Actual collection-start UTC timestamp with timezone |
| `complete` | True only after capture and requested analysis windows complete |
| `conditions_ok` | Collector/operator checked actual conditions against the contract |
| `metrics.NAME` | Exact contract unit, scope, instrument and one numeric value per window |

Keep artifacts and source paths locally. Hashes are provenance references, not
proof of sensor truth. Collectors must reject invalid counter coverage, missing
samples, unaligned windows and unsupported frame/power data. Runtime JSON from
`gameecho.py replay` is useful for completion and troubleshooting but is **not**
an independent observation bundle. Preserve it as supplemental evidence.

```sh
python host/gameecho_lab.py init --model artifacts/lab/game.model.json --contract artifacts/lab/contract.json --reference artifacts/lab/reference.observation.json --session artifacts/lab/game.study.json
python host/gameecho_lab.py ask --session artifacts/lab/game.study.json
```

The first `ask` emits the unchanged parameter baseline. Its JSON contains `id`,
`profile`, exact `profile_sha256`, `parameters`, `hypothesis` and `repeats`.
The profile is written beside the session in `game.study-trials/trial-0000.json`.
Do not reformat or edit it before running: measurements must bind to those bytes.

## Run, measure, tell

For each repeat, have the collector start before the synchronized replay window,
run the profile and stop the collector after the window. The existing command
can execute the profile and fetch runtime completion data:

```sh
python host/gameecho.py replay --serial PHONE --profile artifacts/lab/game.study-trials/trial-0000.json --output artifacts/lab/runtime-0000-repeat1.json
python host/gameecho_lab.py observation --contract artifacts/lab/contract.json --soc SM8250 --role replay --profile artifacts/lab/game.study-trials/trial-0000.json --output artifacts/lab/trial-0000.observation.json
```

Supply `--adb` or `--apk` to the replay command if needed. This example is one
repeat; the observation bundle must include the contract's number of separate
runs. Rooted PMU capture of the replay requires the same measurement setup as the
game, including scope and overhead. The current recorder and replay commands
are separate processes; their synchronization is the collector's responsibility.

Once independent observations are present:

```sh
python host/gameecho_lab.py tell --session artifacts/lab/game.study.json --observation artifacts/lab/trial-0000.observation.json
python host/gameecho_lab.py report --session artifacts/lab/game.study.json
python host/gameecho_lab.py ask --session artifacts/lab/game.study.json --set cpu_scale 0.9 --hypothesis "CPU time and measured instructions are high; reduce nominal work by 10 percent"
```

`tell` returns `accepted`, `rejected`, or `inconclusive`, with signed gaps, per-window
errors, repeat spread and worst-gap score. `report` lists trial history, remaining
budget information, largest gaps and candidate controls for sensitivity probes.
Suggestions are hypotheses, not automatic causal findings. Accepted baseline
means usable for comparison; it does not mean within tolerance.

Use `ask` without `--set` for the default deterministic neighboring proposal.
Only one parameter changes relative to the incumbent. An agent can select a
different supported bounded value with `--set NAME JSON_VALUE` and a hypothesis.
The same parameter point cannot be retried within a study; each measurement
bundle already contains repeats. Fix a bad baseline or a changed measurement
plan by starting a new study and retain the earlier result.

If the device overheats, replay fails, or measurement coverage is unavailable:

```sh
python host/gameecho_lab.py fail --session artifacts/lab/game.study.json --reason "Thermal starting condition exceeded; no valid measurements"
```

Failed trials consume the budget and remain visible. A rejected `tell` input
leaves the trial pending so a correct bundle from the same real runs can be
submitted; do not invent or alter observations to pass validation.

## Freeze and independently validate

When the development targets are met, or further changes are unsupported:

```sh
python host/gameecho_lab.py freeze --session artifacts/lab/game.study.json
```

This selects the best stable measured trial and closes tuning. It can select the
baseline if no candidate helped. Collect **new** real-game and selected-profile
runs after freeze, using the same contract. Use separate IDs/artifact hashes and
two fresh observation templates. Then:

```sh
python host/gameecho_lab.py validate --session artifacts/lab/game.study.json --reference artifacts/lab/holdout-reference.observation.json --replay artifacts/lab/holdout-replay.observation.json
python host/gameecho_lab.py report --session artifacts/lab/game.study.json
```

The terminal verdict is `within-contract` or `not-validated`. It applies only to
those metrics, windows, scenario and conditions. Validation cannot reopen tuning
or be retried in that study. A new method needs a new development study and later
fresh validation. Cross-scene/device generalization needs additional independent
studies; this verdict does not establish it.

## Agent policy

An agent can use this sequence as its tool policy:

```text
Read model catalog, human context, measurement contract and prior findings.
If critical facts or independent instruments are absent: report the specific gap.
Initialize from independently measured, repeatable game reference.
ask baseline -> run repeated replay + independent collectors -> tell.
while budget remains and targets are unmet:
    report -> inspect largest signed gaps, noise and prior negative results.
    form one causal hypothesis; ask one bounded parameter change.
    execute repeated measurements under the fixed conditions.
    fail if execution/conditions fail; otherwise tell the actual observations.
    stop if no supported controls can address the remaining gaps.
freeze -> collect fresh game + replay holdout -> validate -> report.
Never edit contract/targets to pass, use runtime requested work as observation,
hide failures, tune the holdout, or change phone security/thermal policy.
```

The agent may run the existing approved recorder/replay tools. This host lab does
not execute command strings embedded in JSON, change device configuration, or
start an unbounded background service. No additional LLM dependency is needed.

## Recovery and local storage

State writes are atomic. Only one lab command can hold a session's `.lock` file.
Repeated `ask` returns the existing pending trial and regenerates its profile;
repeated `freeze` before validation re-exports the selected profile. If a process
crashes, verify the PID in the lock is no longer executing before manually
removing that one stale lock. Do not use simultaneous agents to edit a session.

The model, contract and reference are snapshotted and hashed at initialization;
external edits have no effect. Do not edit the session itself. These hashes guard
accidental input drift, not a malicious actor with write access. Session and
measurement outputs stay ignored. Commit only concise conclusions and small
aggregate comparisons; the repository artifact checker rejects common lab file
suffixes outside ignored directories too.

## Verification on 2026-11-29

- All 48 host tests passed (25 existing checks and 23 model/lab checks).
- A complete CLI exercise used an explicitly synthetic response `130 * cpu_scale`
  against a synthetic target of 100. Default proposals moved scale 1.0 -> 0.9 ->
  0.8, with scores 3.0 -> 1.7 -> 0.4, then froze and passed a fresh synthetic
  holdout. This tests workflow wiring and scoring, not a physical workload gain.
- A five-second model-generated profile with CPU scale 1.1 ran to completion on
  the Galaxy S20 FE (SM8250) using the existing 0.2 Android app. The runtime result
  matched the exact emitted profile SHA256. No independent PMU/power/FPS fidelity
  was measured in this smoke test.
- Tests cover unchanged schedules/context, bounds without clipping, per-window
  regression rejection, missing and noisy measurements, instrument/identity
  mismatch, reused evidence, immutable study inputs, budget accounting, pending
  trial recovery, lock behavior and terminal fresh holdout validation.

Raw software-test and phone output remains in ignored `artifacts/lab-cli-smoke/`
and `artifacts/lab-smoke/`. Only these small aggregate conclusions are committed.

## Device completion invariant

Every physical test batch must stop work, restore temporary settings, send
`KEYCODE_SLEEP`, and verify `mScreenState=OFF`. Use `gameecho_device.test_device`
around library calls; the standalone record/replay/capture CLIs and device tools
already use it. Cleanup errors are failures, including when measurement succeeded.

## Repair a measured rejected candidate

When a candidate fixes one metric but worsens another, an agent can branch from
that measured trial and change just one parameter:

```sh
python host/gameecho_lab.py ask --session artifacts/lab/session.json --parent-trial 1 --set cpu_scale 1.25 --hypothesis "Repair CPU deficit while retaining trial 1 cadence"
```

The proposal records `parent_trial`. Its other parameters stay identical to that
parent. The evaluator still compares the new observation against the accepted
incumbent and applies the original noise, improvement and regression limits.
The rejected parent's status and evidence remain unchanged. Unmeasured, failed,
out-of-range or pending parents cannot be used. This adds search routing, not a
weaker acceptance rule.
