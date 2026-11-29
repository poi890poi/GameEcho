# GameEcho project specification

Date: 29 November 2026

Status: broader design reference. A narrower [initial POC](poc.md) is now implemented; see [validation scope](poc-validation.md). Most fidelity goals below remain unvalidated.

## 1. Problem

Game performance depends on interacting CPU threads, graphics submissions, memory access, synchronization, operating-system scheduling, and device power management. Repeating manual gameplay does not reliably repeat the same work. Live services, random events, user input, and temperature introduce additional variation.

GameEcho aims to capture enough information from a gameplay session to construct a repeatable workload. A PC controls capture and builds a workload package. An Android app executes that package so engineers can study performance, thermal behavior, and energy use without manually repeating the session.

The desired measurements are CPU load, GPU load, memory throughput, frame rate and frame-time distribution, and power consumption. These are related outcomes, not independent controls. Matching their averages does not prove that the underlying workload is equivalent.

For example, a cache-resident loop and a pointer chase through a large allocation may execute similar numbers of load instructions but produce different latency, memory traffic, and energy. Likewise, graphics API replay preserves rendering operations while omitting the game logic that originally generated them.

### Intended users

- Device engineers comparing CPU, GPU, memory, scheduler, and thermal behavior.
- Game engineers creating repeatable performance investigations.
- Test engineers reproducing selected load patterns for long-running tests.

### Assumptions and unresolved choices

Capture runs on an Android phone; the PC is the controller and analyzer. An emulator recording is not treated as a hardware-equivalent phone recording.

The broader target is ARM64 and Vulkan. The initial POC uses synthetic OpenGL ES rendering to reduce scope. The user has specified a rooted recording phone with ARM PMU and a replay phone with the same SoC. Game source access, the rooted target phone, and acceptable capture overhead remain open. Source access enables richer instrumentation and an in-engine replay baseline; retail third-party apps may expose only a subset of the required observations.

## 2. Goals and boundaries

### Two distinct replay modes

| Mode | Preserved input | Measured outcome | Appropriate use |
| --- | --- | --- | --- |
| Work-preserving replay | Work units, resource characteristics, dependencies, and declared pacing policy | CPU/GPU utilization, frame times, memory traffic, and energy | Comparing devices or software changes |
| Calibrated-load replay | A declared target measurement profile on a specified device | Accuracy of matching that profile and the work adjustments required | Controlled stress and thermal experiments |

Work-preserving replay must not adapt the amount of work to force a target FPS or utilization. Calibrated-load replay must be clearly labeled and must disclose every workload adjustment. Its results cannot establish portable game equivalence.

### Goals

1. Build a repeatable approximation of a captured session, with explicit fidelity limits.
2. Preserve important thread dependencies, work bursts, memory behavior, and CPU/GPU overlap.
3. Attribute mismatches to observable causes where possible.
4. Quantify repeatability, capture overhead, and replay accuracy using independent runs.
5. Make unsupported counters and permissions visible before capture starts.

### Non-goals for the first version

- Exact instruction-by-instruction and address-by-address replay of arbitrary games.
- Identical scheduler decisions, physical memory placement, or power on every run.
- Recording protected third-party applications without supported access.
- Automatic equivalence across graphics vendors, driver versions, or Android releases.
- Full network, audio, storage, and display-energy reproduction.
- An implemented Android app or measured benchmark result in this documentation milestone.

## 3. Requirements

### Functional requirements

| ID | Requirement | Acceptance evidence |
| --- | --- | --- |
| F1 | Discover the device, Android build, CPU/GPU capabilities, graphics API, profiling access, and available counters. | A capability report distinguishing available, unavailable, and untested features. |
| F2 | Record a bounded session with synchronized timestamps, thread activity, frame boundaries, CPU frequency, and available GPU/power signals. | Trace metadata, clock mapping, capture configuration, and loss indicators. |
| F3 | Collect CPU samples and supported hardware events; report the observation method and its limits. | Event definitions, sampling/counting configuration, multiplexing information where available, and permissions. |
| F4 | Model task dependencies, waits, work classes, and memory characteristics. Mark inferred information separately from observed information. | A versioned workload model with provenance and confidence/unknown fields. |
| F5 | Execute native CPU/memory tasks and graphics work with explicit synchronization. | Replay traces showing task completion, waits, submissions, and presentation. |
| F6 | Support work-preserving and calibrated-load modes without mixing their claims. | Mode and pacing policy recorded in every package and result. |
| F7 | Compare original and replay runs using independent measurements. | Per-metric deviations, run-to-run variation, and failed/unsupported gates. |
| F8 | Detect interruption, trace loss, incompatible graphics features, malformed packages, and resource limits. | Explicit incomplete/invalid results; no silent fallback presented as equivalent replay. |
| F9 | Preserve reproducibility metadata. | Package hashes, software versions, device configuration, seeds, scene settings, and run conditions. |

### Quality and operational requirements

- Measure capture and replay instrumentation overhead; do not assume it is negligible.
- Allow the replay app to run without a PC after a valid package is transferred.
- Bound package size, allocation sizes, worker count, and run duration. Cancellation must release resources.
- Treat workload packages as data, not arbitrary executable code. Initial CPU kernels are built into the app; validate parameters before use.
- Keep raw traces and captured resources outside Git. Record only concise conclusions and provenance.
- Make local operation the default. No automatic upload of gameplay, assets, or telemetry.
- For future remote review, use verified private Tailscale Serve URLs and keep public Funnel disabled unless explicitly requested.

## 4. Design

```mermaid
flowchart LR
    A[Game on recording phone] --> B[Capture adapters]
    B --> C[PC trace normalization]
    C --> D[Workload model and package]
    D --> E[Android replay runtime]
    A --> F[Independent measurements]
    E --> F
    F --> G[Validation report]
```

### PC controller

The controller checks device capabilities, manages bounded capture sessions through ADB, retrieves artifacts, and records configuration. It coordinates tracing tools instead of implementing new kernel tracing. The first interface should be a command-line workflow; a desktop UI can follow after the capture and replay methods are validated.

### Capture adapters

Use Perfetto for scheduling, frequency, and supported system/GPU/frame signals. Use Simpleperf for CPU profiles and supported counters. Use a Vulkan capture layer such as GFXReconstruct for graphics commands and resources when the target permits it.

With source access, add task IDs, queue operations, frame IDs, lock ownership, and explicit producer/consumer relationships. Without those markers, scheduler wakeups alone are insufficient to recover a complete task graph. Inferred dependencies remain labeled as hypotheses.

Deep instruction tracing through Arm ETM is an optional research path, gated by actual device support. It is not a prerequisite for the initial product and does not by itself provide a complete memory-access trace.

### Trace normalization and workload model

Align observations to a common monotonic timeline and retain clock mapping uncertainty. Separate startup, warm-up, steady gameplay, and scene transitions. Preserve both runnable and running intervals so scheduler delay is not mistaken for computation.

Represent the session as tasks and dependencies. Each task records a logical worker, work description, input/output resources, completion dependencies, and optional release time. CPU placement observed during capture is evidence, not a universally enforced mapping to another phone's core IDs.

Memory descriptions include allocation/working-set sizes, access stride or distribution, read/write ratio, reuse, dependent versus independent accesses, and inter-thread sharing. Do not equate bytes requested by an application with bytes transferred to DRAM. Counter definitions and CPU/GPU attribution vary by device.

### Replay package

The proposed package contains a manifest, task graph, CPU/memory kernel parameters, graphics stream or rendering parameters, resource descriptors, pacing policy, and provenance. The manifest records schema version, required features, capture conditions, known omissions, hashes, and fidelity classification. Unsupported required features cause a clear failure; an approximate substitute must produce a separately labeled result.

Large graphics streams and resource data remain local artifacts. Version control stores only small schemas, examples, and aggregate findings when those exist.

### Android runtime

Use Android NDK C++ for worker threads, memory kernels, synchronization, and Vulkan integration. A small Kotlin UI can select packages, show capability checks, start/cancel runs, and summarize validity. The runtime must not require root for ordinary supported replay, although deep capture and privileged experiments may require it.

Workers execute bounded quantities of work. Dependencies release subsequent tasks when work completes. Pacing may follow recorded external events or a declared frame-rate cap, but recorded task durations must not simply become busy-wait durations in work-preserving mode.

For graphics replay, account for the replay engine's own parsing, resource upload, and driver CPU costs. Adding synthetic CPU work on top of a full recorded CPU budget can double-count graphics-related work. Measure this overhead and model application-side work separately; overlapping costs cannot always be corrected by subtracting two averages.

Replaying the exact original CPU thread instruction streams is not an initial capability. A synthetic worker approximates selected characteristics and must be evaluated as such.

## 5. Methods and comparable projects

The following primary sources were reviewed on 29 November 2026. Their capabilities inform the design; none constitutes a measured GameEcho result.

| Source | Demonstrated mechanism | Lesson for GameEcho | Transfer limit |
| --- | --- | --- | --- |
| [Perfetto Android tracing](https://perfetto.dev/docs/quickstart/android-tracing) | Phone-side system traces including scheduling and CPU frequency. | Reuse capture and trace analysis rather than build a tracer. | Observed scheduling is not a complete task/dependency model. |
| [Simpleperf](https://android.googlesource.com/platform/system/extras/+/refs/heads/main/simpleperf/doc/README.md) and [app profiling requirements](https://android.googlesource.com/platform/system/extras/+/refs/heads/main/simpleperf/doc/android_application_profiling.md) | Native Android CPU profiling with host-side analysis and app access requirements. | Start with supported samples/counters and report access explicitly. | Profiling a release app depends on root or permitted profiling configuration; samples are not a full instruction stream. |
| [GFXReconstruct Android capture/replay](https://github.com/LunarG/gfxreconstruct/blob/dev/USAGE_android.md) | Vulkan call capture and Android replay. | Test graphics replay before developing a custom graphics recorder. | Documented per-app capture setup requires a debuggable target; replay does not restore game logic. Extensions and resource handling can constrain portability. |
| [rt-app](https://github.com/scheduler-tools/rt-app) | Configurable workloads for mobile and real-time system use cases. | Learn its separation of workload description and execution. | It is not a complete game recorder; direct code reuse would need review of its GPL-2.0 license and integration implications. |
| [Simpleperf ETM documentation](https://android.googlesource.com/platform/system/extras/+/0a7330d4f4dabcb941dca89632d3b0cce8aa8d89/simpleperf/doc/collect_etm_data_for_autofdo.md) | Hardware instruction-stream tracing on supported configurations. | Keep an optional deep-capture adapter. | Hardware, bootloader, kernel, and privilege support must be verified; it is not a universal retail-phone feature. |
| [Perfetto power sources](https://perfetto.dev/docs/data-sources/battery-counters) | Battery counters and supported hardware power-rail measurements. | State measurement boundary and resolution in each result. | Counter availability varies; USB charging affects battery-current interpretation. |

Review dependency licenses and pinned versions before incorporating code or distributing binaries. No dependency code, model, or game asset is included in this milestone.

### Method selection

1. Prefer deterministic replay inside the original engine when source access allows it; use this as the strongest reference for retained computation.
2. First test Vulkan replay plus explicitly instrumented CPU tasks on an accessible application.
3. Add synthetic CPU/memory models one characteristic at a time, validating each against independent observations.
4. Defer automatic reconstruction of arbitrary retail games until the simpler model has demonstrated useful fidelity.

## 6. Validation and experiments

### Experimental controls

Start with one repeatable 30-60 second scene. Hold game settings, render resolution, frame cap, display brightness/refresh rate, battery range, network state, and starting temperature within declared bounds. Record OS, driver, app, tool, and package versions. Alternate original and replay runs to reduce ordering effects. Cool or stabilize the phone between runs as required by the protocol.

Collect at least five original baseline runs and five independent replay runs for the initial screen. Separate calibration runs from final validation runs. If natural variation exceeds a proposed gate, classify the comparison as inconclusive and investigate the measurement conditions; do not silently loosen the threshold after seeing the replay result.

### Measurements

- Frame-time median, p95 and p99, deadline misses, and frame count; report pacing policy.
- CPU time by logical worker/cluster, wakeups, runnable delay, and supported instruction/cache events.
- GPU busy time, frequency, and supported vendor counters with definitions.
- Memory throughput only when a defensible counter exists; otherwise report it as unavailable. Working-set size is not a bandwidth measurement.
- Energy per session and per frame, average power, and supported rail breakdowns.
- Starting/ending temperature, frequency evolution, and throttling behavior for sustained tests.

Use device power rails where suitable or independent external power equipment with a defined measurement boundary. Whole-device energy includes display and radios. A different on-screen image can change display power, particularly on OLED; a blank synthetic scene cannot establish whole-game energy equivalence. Battery percentage alone is insufficient for a short run.

### Proposed initial gates

These are screening targets for the first experiment, not achieved accuracy or universal product guarantees. Freeze the protocol and metric definitions before collecting validation results.

| Gate | Initial target |
| --- | --- |
| Capture validity | No detected loss in required trace streams; all required signals present. |
| Capture disturbance | No more than 5% change in median frame time and session energy versus the lightly instrumented baseline, where energy is measurable. |
| Frame behavior | Median and p95 frame times within 10% of the original; deadline-miss rate within 2 percentage points. |
| CPU behavior | Session CPU time for each major worker within 10%; thread scheduling differences reported separately. |
| GPU behavior | GPU busy-time fraction within 5 percentage points when reliably measured. |
| Memory behavior | Measured session DRAM traffic within 15% where comparable counters exist. |
| Energy | Session energy within 10% under the same measurement boundary and controlled conditions. |

Report signed errors and run distributions, not a single combined accuracy score. Use an absolute error for near-zero metrics. A missing required metric makes the corresponding fidelity claim unvalidated; passing other gates does not compensate for it. Passing aggregate gates is necessary but insufficient: also inspect time windows and burst structure to detect averages that conceal different workloads.

### Smallest discriminating experiments

| Experiment | Baseline and one changed mechanism | Decision |
| --- | --- | --- |
| Capture overhead | Same original scene with and without the selected capture configuration. | If disturbance exceeds its gate, reduce capture scope or use separate structural captures; do not use distorted timings as ground truth. |
| Graphics replay | Original rendering versus captured Vulkan replay under declared pacing. | If frame/GPU behavior fails, resolve compatibility and replay overhead before adding CPU synthesis. |
| CPU and memory model | Graphics replay plus one CPU/memory model change at a time. | Retain changes only when independent metrics improve without material regressions. |
| Portability | Freeze the work package and replay on a second device; also run the original there. | Compare original-to-replay error on each phone, rather than forcing both phones to the first phone's measurements. |
| Sustained behavior | After short-scene validation, repeat a representative workload long enough to reach thermal constraints. | Reject short-run fidelity claims as evidence of sustained fidelity unless the longer test also passes. |

If synthetic replay matches utilization but fails frame-time or energy gates, label it a load generator at the demonstrated fidelity level. Preserve the negative finding and revise the model; do not relabel the test as successful game replay.

## 7. Delivery stages

| Stage | Deliverable | Exit condition |
| --- | --- | --- |
| 0: project definition | This specification and repository controls. | Documentation and artifact checks pass; no runtime claim. |
| 1: capability and baseline | Device probe, bounded capture command, and concise baseline report. | Target app/device selected; access and repeatability demonstrated. |
| 2: graphics prototype | One supported Vulkan recording replayed on the same phone. | Compatibility and graphics capture overhead quantified. |
| 3: combined workload | CPU/memory kernels, dependencies, package schema, and Android runtime. | Independent same-device validation reports all gates, including failures. |
| 4: portability | Second-device comparison with the work model frozen. | Portability limits measured against the original game on both devices. |
| 5: sustained operation | Longer sessions, cancellation/recovery, and usable reports. | Thermal behavior and interruption paths validated. |

## 8. Risks and open decisions

The primary risk is under-observation: several different workloads can fit the same counters. Other risks include capture disturbance, missing app permissions, graphics portability, double-counted replay CPU overhead, hidden CPU/GPU dependencies, and calibration that overfits one phone.

Before implementation, select the primary use case, an accessible game or sample, the first phone and its capture privileges, the power measurement method, and whether the first replay must reproduce visible graphics. Prioritize work-preserving replay by default; retain calibrated-load replay as a separately labeled future mode.

The original documentation milestone created this specification and repository checks. The later POC adds a recorder, host tools, and Android replay app; its concrete changes and device tests are described in the linked POC documents. No Google Play release or other application change is part of this work.
