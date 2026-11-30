# Parameterized game model and agent calibration

GameEcho models a game as timed CPU tasks, memory operations and graphics passes.
An agent changes bounded model parameters, runs the Android replay, measures it
independently, and compares it with repeated real-game runs. The objective is a
declared level of agreement for named metrics on a named device and scene.
Power is a measured consequence of work, scheduling and operating conditions.
There is no independent "power knob."

**Implemented now:** a host model compiler and stateful `ask/tell` calibration
tools for the existing Android POC. They generate usable version 1 profiles and
evaluate supplied measurement bundles. **Designed next:** richer native kernels,
task graphs, render passes and synchronized sensor adapters. The tool does not
yet collect the complete metric set or autonomously establish game equivalence.
Use the [agent tool guide](agent-calibration.md) for executable commands.

The [installed Genshin analysis](apk-workload-analysis.md) supplies measured
starting priors for CPU roles and core placement. It also found a 60 Hz game /
120 Hz replay display mismatch and different surface geometry. Verify these
conditions before tuning more work. Static APK markers cannot supply dynamic
instruction counts, task dependencies, DRAM traffic or energy; unknown fields
remain unknown. The findings do not alter the existing runtime or passed/failed
calibration decisions.

## Model ownership and causal inputs

Separate four objects:

1. **Context H:** CPU architecture/core topology, cache and DRAM hierarchy, GPU,
   driver, game/engine/API versions and settings from the human context guide.
   Unknowns stay unknown; assumptions are not hardware facts.
2. **Scenario S:** fixed route/input sequence, phase boundaries, random seed,
   worker roles, frame target and task dependencies extracted or supplied with
   provenance. Keep loading, steady play and transitions separate.
3. **Work parameters theta:** instruction mix and volume, locality, parallelism,
   GPU passes and synchronization. These are the agent's bounded controls.
4. **Experiment contract C:** independent instruments, measurement scope, units,
   analysis windows, tolerances, repetitions, conditions and trial budget. Freeze
   these before tuning. Evaluation does not modify the replay during a run.

The runtime receives H/S/theta and a seed. It must not receive measured holdout
results or change work to force a requested outcome during evaluation. The agent
can use development measurements between trials. Final holdout measurements are
collected after the selected model is frozen, and never tune that study again.

```mermaid
flowchart LR
    H[Human context and hardware discovery] --> M[Parameterized model]
    G[Real game: repeated scene] --> R[Reference measurements]
    M --> P[Compiled Android profile]
    P --> A[Android replay]
    A --> I[Independent measurement]
    R --> E[Per-window gap evaluator]
    I --> E
    E --> T[Agent: one hypothesis and bounded change]
    T --> M
    E --> F[Freeze model]
    F --> V[Fresh real-game and replay validation]
```

The calibration path is explicitly **calibrated load**. Scaling captured
instruction counts can improve selected measurements while moving away from the
original instruction stream. Preserve the base profile and label this tradeoff;
do not replace the original capture with a fitted profile.

## Hierarchical work model

The full target representation is a scenario made of phases and frame graphs.
Each task has a role, eligible CPU group, release time, dependency IDs, work
descriptor and deadline. Work descriptors identify versioned deterministic
kernels; their units are operations or bytes, not requested milliseconds of CPU
time. The scheduler releases tasks when their dependencies and release times are
satisfied. Late completion propagates to dependent tasks and frame submission.
Keep work outstanding instead of silently dropping it to reach a frame target.

| Layer | Parameters and units | Main observations | Runtime status |
| --- | --- | --- | --- |
| Phase | Start/duration ns, burst envelope, seed, route markers | Time-aligned resource and frame curves | Fixed capture intervals now; phase graphs planned |
| CPU amount | Operations per task and thread role; work multiplier | PMU instructions/cycles, task CPU time | Global nominal instruction multiplier now |
| CPU mix | Integer/FP/NEON/load-store/branch fractions, dependency depth, branch predictability | Event groups, IPC, stalls, branch misses | Arithmetic/memory split now; other kernels planned |
| CPU scheduling | Task DAG, worker pool, wake cadence, affinity policy, locks, barriers | Runqueue delay, utilization by core group, idle residency | Existing worker schedule and optional recorded-core pinning stay fixed during tuning |
| Memory | Working set bytes, stride, sequential/random fraction, reuse distance, read/write ratio, shared/private fraction, concurrency | L1/L2/LLC misses, TLB events, memory-controller read/write bandwidth | Private 1-16 MiB allocation and existing memory kernel now; other patterns planned |
| GPU | Pass DAG, geometry, shader ALU/texture mix, texture footprint, render-target dimensions, overdraw, blending, precision, queue depth | GPU time/busy/frequency, vendor counters, external energy | Existing GLES shader with wall-budget scale/bias now; pass model planned |
| Frame | Release cadence, CPU-to-GPU dependencies, present mode, in-flight limit | Presented FPS, interval p50/p95/p99, jank, latency | Optional vsync-based release period now; no true game frame graph |
| Environment | Display content/brightness/Hz, radios, charging, ambient and starting thermal state | Whole-device power and temperature | Fixed experiment conditions, never optimized to hide workload mismatch |

A future task descriptor could be:

```json
{
  "id": "frame42.physics",
  "role": "worker",
  "after": ["frame42.input"],
  "release_ns": 700000000,
  "cpu_group": "performance",
  "kernel": "mixed-cpu-v1",
  "work": {"operations": 800000, "fp_fraction": 0.25, "dependency_depth": 4},
  "memory": {"bytes": 4194304, "stride_bytes": 64, "read_fraction": 0.8},
  "deadline_ns": 716666667
}
```

This is a design example, not an accepted POC profile. Fractions, graph acyclicity,
resource bounds and kernel capabilities must be validated before execution.
Keep CPU operation count and memory traffic separately parameterized in the next
native ABI. The current memory percentage changes the kernel mix at a fixed
nominal iteration budget, so it does not isolate DRAM traffic.

## Parameters available to the agent today

| Tool parameter | Range | Compilation rule |
| --- | --- | --- |
| `cpu_scale` | 0.25-2.0 | Multiply every base worker/interval count, round to integer |
| `memory_percent` | Integer 0-100 | Select share of existing memory-loop iterations |
| `working_set_mib` | 1, 2, 4, 8, 16 | Private allocation per memory worker |
| `gpu_scale` | 0-2.0 | Multiply each base synthetic GPU duty |
| `gpu_bias` | 0-0.9 | Add duty to each interval, including a GPU-off base |
| `frame_period_ms` | 8-100, optional | Release synthetic frames through Choreographer; available only when the base profile opts in |

GPU duty is `base_duty * gpu_scale + gpu_bias`. Any result above 0.9 is rejected,
not clipped. Per-worker/interval CPU work must remain at most 10 billion nominal
instructions. The existing limits remain: 16 workers, 1200 intervals and 121 s
including jitter. At most 256 MiB is allocated across memory workers. Human
context, SoC, worker mapping, timing and recorded affinity settings are preserved.

Profiles without `frame_period_ms` retain the original 17 ms callback path.
The optional cadence controls presentation release only; CPU workers remain
independent, and this does not reproduce game frame dependencies.

The renderer uses `glFinish` and a synthetic 60 Hz wall budget, which couples GPU
submission and CPU waiting. Matching this duty does not reproduce a modern
asynchronous game renderer. The next GPU implementation should expose explicit
draw/pass work and separately measure submission, queueing and GPU execution.

## Measurement contract

Prioritize the mechanisms that are likely to dominate, then test this hypothesis
on the actual SoC/game. CPU cluster activity/frequency, GPU work/frequency, memory
traffic, frame pacing and display power are initial candidates; their ranking is
not universal. Same SoC is useful, but does not fix firmware, cooling, RAM, driver,
display, scheduler or battery differences.

| Metric family | Required independent evidence | Invalid substitute |
| --- | --- | --- |
| CPU load | Task CPU time, scheduler occupancy by CPU group | Requested loop count |
| CPU behavior | PMU instructions, cycles, supported cache/branch/stall events with running/enabled coverage | Nominal assembly instruction estimate |
| Memory throughput | Documented memory-controller/uncore byte counters | Cache misses times cache-line size |
| GPU load | Validated vendor busy/time/counter scope, frequency residency | GL draw count or requested duty |
| Frame timing | Actual surface presentation timestamps, dropped/missed frames, defined surface identity | Renderer callback count or FPS cap |
| Power/energy | Specified rails or calibrated external power, synchronized windows | Unqualified battery-current sample, CPU load prediction |

The observation schema supports arbitrary named scalar metrics per window. Encode
CPU groups, p95/p99 intervals, frequency residency or PMU events as separate named
metrics. Include energy and duration if energy matters; the initial template uses
mean power per window. Do not mix whole-device and process scope. Scope and units
must match between game and replay. Ratios such as IPC must be computed from
aligned sums, with zero-denominator behavior declared in the collector.

For PMU: discover supported events per core type, document raw event encodings and
privilege scope, handle migration and multiplexing, and invalidate low coverage.
The existing recorder accepts instruction-event running/enabled ratios >= 0.8;
that does not establish coverage for every other event or short-lived thread.
Validate overhead with an instrumented/uninstrumented comparison. Use separate
repeatable passes if the counter set cannot fit; do not compare different phases
as though simultaneously observed. ARM PMU availability alone does not imply
GPU counters, DRAM bytes or per-instruction classification are available.

Use scene markers and monotonic-clock alignment. Apply identical warm-up removal
and non-overlapping window boundaries; retain bursts instead of arbitrarily
warping time. Sensor sample periods must resolve the chosen windows. The current
tool validates supplied windows but does not align raw traces. Collector adapters
must do that, attach source hashes, and mark incomplete coverage as invalid.

Control starting temperature, ambient, cooldown, battery state, charging path,
brightness/Hz, resolution, radios, OS/game builds and background processes.
Record actual conditions on each run, not just intended settings. Fail or mark
inconclusive when conditions drift. Leave DVFS active for normal-game matching;
fixed-frequency microbenchmarks are separate characterization experiments.

## Objective and selection

For each metric k and window w, take the median across at least three independent
repeats for the reference `r` and replay `y`. Define:

```text
tolerance[k,w] = max(abs(r[k,w]) * relative_tolerance[k], absolute_tolerance[k])
gap[k,w]       = abs(y[k,w] - r[k,w]) / tolerance[k,w]
score         = max(gap over all contracted metrics and windows)
noise[k,w]    = max(reference repeat range, replay repeat range) / tolerance[k,w]
```

The absolute tolerance handles near-zero references. A score <= 1 means every
contracted median is within its declared tolerance. The default noise gate is
0.5 tolerance units for every metric/window; otherwise the trial is inconclusive.
This is a conservative repeat-range screen, not a confidence interval or proof
of statistical equivalence. Longer experiments should add uncertainty estimates
and multiple-comparison treatment before making formal claims.

Accept a stable candidate only if its worst gap improves by at least 0.05 and
no metric/window gap regresses by more than 0.25 tolerance units relative to the
incumbent. Both thresholds are fixed in the contract. Minimax scoring stops easy
metrics from compensating for a bad power, frame or bandwidth match. Preserve
signed gaps, all window gaps, noise and negative results for diagnosis.

The six-family template is a starting checklist, not validated tolerance advice.
Select a narrower metric contract before initialization if some instruments are
unavailable. Name that scope in the report; never remove a failed metric during
the study or treat its missing value as zero. There is no overall power/FPS/DRAM
claim from a CPU-only experiment.

## Agent iteration and stop rules

1. Review human context and instrument availability. Request only critical facts
   that cannot be discovered. Declare unknown core/cache/engine details.
2. Create the immutable contract, capture repeated real-game reference runs and
   reject unstable references. Measure the original replay baseline first.
3. Read signed gaps and phase patterns. Propose a causal hypothesis and change
   one supported parameter. The default tool searches deterministic neighboring
   parameter values; the AI can propose a different bounded value with a reason.
4. Run the candidate with the same measurement plan. Check environment and
   completion before scoring. Keep failed and rejected trials.
5. Adopt only supported improvements. Diagnose conflicting metrics and repeat
   a discriminating experiment rather than increasing many knobs together.
6. Stop on the trial budget, exhausted neighborhood, repeated noise or runtime
   limits. Also stop when all targets are met, then freeze and validate.
7. Freeze the selected profile; collect fresh game and replay repeats. Validation
   is terminal for this study. A failed holdout requires a new development study
   and a later fresh holdout, with the failed result retained.

Example diagnostic rules are hypotheses, not automatic truths:

- Instructions and CPU time are both low: test CPU scale, then inspect cluster
  occupancy and frequency. Instruction agreement with excess cycles instead
  suggests mix/dependency/cache effects; adding instructions can hide the cause.
- DRAM bytes are low while cache misses are high: verify counter scope first,
  then test working-set or locality. Cache misses are not direct DRAM bytes.
- GPU busy agrees but power does not: inspect frequency, ALU/texture balance,
  memory traffic, CPU submission and display/charging boundary.
- Average CPU/GPU load agrees but frame tails differ: investigate task release,
  synchronization, queue depth and present pacing. The current POC cannot express
  these mechanisms; stop and record a model-capacity gap.
- Power alone improves while CPU/GPU/frame errors worsen: reject the tradeoff.

Several parameter combinations can produce the same metrics. Prefer the smallest
change consistent with known hardware and engine facts. First measure local
sensitivity: perturb one parameter in each direction and inspect the metric
response. If two controls are indistinguishable, freeze one or add a discriminating
counter. Do not describe inferred parameters as recovered original game code.
Bayesian or multi-objective search can follow after these causal checks; it is
not required for the initial small search space.

## Comparable systems and decisions

Primary sources checked 2026-11-29. No third-party code or runtime dependency is
copied into GameEcho.

| Source | Verified mechanism | Adopt here | Difference and limitation |
| --- | --- | --- | --- |
| [IBM Microprobe sequence tuning](https://ibm.github.io/microprobe/tools_mp_seqtune.html) and [trace generation](https://ibm.github.io/microprobe/tools_mp_mpt2trace.html) | Parameterized instruction-sequence variations, memory patterns and branch behavior; trace generation uses supplied patterns | Separate work descriptors from kernel/code generation; make pattern assumptions explicit | Stressmark/trace construction does not recover a game's behavior. Android ARM64 backend suitability and licensing for integration are not evaluated; adopt the design lesson only |
| [Arm Workload Automation](https://workload-automation.readthedocs.io/en/latest/user_information.html) | Agendas, repeated workload execution and separate instruments | Fixed run plan, repeated measurements, separate runner/collector responsibilities | General benchmark automation; not a synthetic workload fitter; documented host is Linux |
| [Optuna ask/tell](https://optuna.readthedocs.io/en/stable/tutorial/20_recipes/009_ask_and_tell.html) | Proposal and result submission can be separated from evaluation | Resumable `ask`/`tell` tool boundary | Optimizer does not validate measurement truth; use a standard-library coordinate search first |
| [Perfetto FrameTimeline](https://perfetto.dev/docs/data-sources/frametimeline) | Expected/actual frame timelines and presentation-related jank | Use presentation evidence and retain tail behavior | Android/version/surface coverage must be verified; the documentation lists SurfaceView limits, relevant to this GLSurfaceView POC |
| [Perfetto power sources](https://perfetto.dev/docs/data-sources/battery-counters) | Device-dependent battery and power counters | Declare energy boundary and charging state | Battery counters cover whole-device battery flow and can reflect charging; they are not guaranteed SoC power |

Small next validations: perturb CPU scale and confirm measured instructions move;
change memory footprint across a known cache boundary and check misses plus real
DRAM bytes; increase explicit GPU work and inspect busy/frequency/power; add a
dependency delay and check presented frame tails. Use fresh traces and keep each
experiment separate. No physical improvement from these methods is claimed yet.

## Implementation impact and validation boundary

This is a new host feature and design, not a performance fix. It adds optional
model/study files and leaves the recorder, Android ABI, kernels and existing CLI
behavior unchanged. New profiles carry calibration metadata and remain compatible
with the existing Android version 1 reader. Exact emitted profile bytes are
hashed for observation identity. Human context is preserved.

Failures include incompatible instruments, bad identities, concurrent edits,
interrupted output, non-identifiable parameters, overfit scenes and thermal drift.
The host uses input hashes, atomic state writes, exclusive command locks, trial
budgets, repeat/noise gates and a terminal holdout. It does not execute arbitrary
agent-supplied commands or change phone governors. Sensor adapters remain a trust
boundary: a JSON declaration cannot prove physical sensor authenticity.

Host tests verify model bounds, compatible profile structure, immutable inputs,
resumption, per-window regression rejection, noise, evidence reuse and holdout
separation. These are software checks with explicitly synthetic fixtures. Rooted
real-game calibration and complete power/DRAM/frame collection remain unvalidated.
