# GameEcho POC

Version 0.2 adds the [human hardware/game context workflow](human-context.md). It supplies architecture, memory hierarchy, engine/render settings, and evidence without silently altering workload parameters. The recorder and replay mechanisms below remain the same.

## Scope and priorities

Assumptions: a **rooted recording phone with ARM PMU**, and a **replay phone with the same SoC**. Replay needs no root. This is a bounded experiment, not a general game-cloning tool.

The initial priorities are engineering choices, not a measured ranking for every game:

| Factor | Implemented observation/control | Limit |
| --- | --- | --- |
| CPU work and concurrency | Per-thread user-space PMU instructions; persistent replay workers with interval release times. | Integer instruction mix is synthetic; kernel work, dependencies, and sub-interval bursts are not reconstructed. |
| CPU placement and frequency | Last-observed CPU and available per-core frequencies; optional explicit affinity. | A sampled CPU is not a residency trace. Governors and thermal policies remain enabled. |
| GPU activity | Optional KGSL busy/total readings; recorded-duty or configurable synthetic fragment workload. | Draw budgets include CPU submission and waits. No captured game commands, textures, or frame pacing. |
| Memory pressure/locality | Explicit memory-loop instruction fraction and per-worker working set. | Generic PMU cache misses do not establish access patterns or DRAM throughput. |
| Thermal and energy conditions | Available raw battery current, voltage, temperature, status, and frequency diagnostics. | No inferred joules, rail attribution, or power-equivalence claim. Charging and display output are confounders. |

Cycles and generic cache misses are recorded for later evaluation, not forced to a target. Root and the existence of a PMU do not guarantee each generic event is exposed by the vendor kernel; errors remain visible.

## Mechanism

```mermaid
flowchart LR
    A[Rooted phone: target process] --> B[Native PMU interval recorder]
    B --> C[PC: validate and compile JSON]
    C --> D[Same-SoC Android replay app]
    D --> E[Runtime completion report]
    A --> F[Separate validation capture]
    D --> F
    F --> G[PC comparison]
```

The recorder observes one main PID and discovers up to 128 threads by polling. Threads created and destroyed between polls can be missed. Instruction coverage means coverage of **observed** instructions. A TID plus start ticks distinguishes thread-ID reuse. Readout skew is reported per interval.

PMU events follow each thread across CPUs using `perf_event_open(pid=tid, cpu=-1)`. Counts exclude kernel and hypervisor instructions. Each event reports raw interval count, enabled time, and running time. The compiler scales interval deltas and rejects instruction observations with a running/enabled ratio below 0.8. It never substitutes CPU-time guesses when PMU instructions are missing. The rooted capture path still needs validation on a physical rooted phone.

The compiler selects up to 16 workers and requires at least 95% of captured instructions to be represented. It preserves zero-work intervals and reports omitted coverage. Incomplete captures, invalid counters, discontinuous intervals, and missing required GPU measurements are rejected.

Both ARM64 hot loops execute 34 architectural instructions per iteration. The integer loop uses adds and XORs. The memory loop uses eight 64-bit load/store pairs with a 64-byte stride and a persistent wraparound cursor. Requested counts are rounded down to multiples of 34. Entry/exit, JNI, scheduling, and rendering add instructions. Runtime nominal counts are calculated work accounting, **not independent PMU measurements**.

GPU rendering uses a 512 x 512 surface and a bounded fragment shader. Each requested frame performs draws and `glFinish` waits until a wall-time budget is consumed, capped at 128 draws. The callback requests a frame approximately every 17 ms. This does not reproduce actual game FPS or measure pure GPU time. GPU mode `off` still has the visible app and surface, so it does not remove all system graphics work.

## Build

Requirements: JDK 17, Gradle 8.11.1, Android SDK platform 35/build tools 35.0.0, NDK 27.2.12479018, CMake 3.22.1, and Python 3.7+. The app requires ARM64, Android 10/API 29+, and OpenGL ES 3.0. There are no Python packages or Android UI-library dependencies.

On Windows, pass installed tool paths explicitly:

```powershell
./tools/build-poc.ps1 `
  -SdkPath 'C:/Android/Sdk' `
  -NdkPath 'C:/Android/Sdk/ndk/27.2.12479018' `
  -CMakePath 'C:/Android/Sdk/cmake/3.22.1/bin/cmake.exe' `
  -GradlePath 'C:/Tools/gradle-8.11.1/bin/gradle.bat'
```

Add `-Offline` only when dependencies are cached. The script writes ignored `local.properties`, builds/lints the app, builds the recorder, and prints SHA-256 hashes. Paths above are examples. Outputs are `app/build/outputs/apk/debug/app-debug.apk` and `build/recorder/gameecho-record`.

On another host OS, use the same Gradle project and configure the recorder with the NDK CMake toolchain, `ANDROID_ABI=arm64-v8a`, `ANDROID_PLATFORM=android-29`, and `ANDROID_STL=c++_static`. No dependency binaries are vendored in Git.

## Record

Launch the game at a repeatable scene. Root must already work through ADB or `su`; GameEcho does not enable root, alter SELinux/perf security, or change frequencies.

```sh
python host/gameecho.py record --serial RECORDING_SERIAL --package com.example.game --recorder build/recorder/gameecho-record --seconds 10 --interval-ms 200 --output artifacts/original.jsonl
```

Use `--adb /path/to/adb` if needed. A temporary device recorder is removed afterward. Metadata and line-delimited JSON are saved on the PC; raw data can include app/thread names and is ignored by Git.

For a compatible Adreno/KGSL device, `--kgsl` opts into `/sys/class/kgsl/kgsl-3d0/gpubusy` and `gpuclk`. The adapter treats the busy/total pair as an interval ratio. Verify this on the target kernel before claiming GPU-load fidelity. Reads are device-wide, may interact with other readers, and are not universal. Default GPU capture is off.

The native `gameecho-record --pid PID --probe` command tests access. Its footer is intentionally incomplete and cannot compile as a session. Missing PMU events return `raw: null` plus an error, not zero.

## Compile

Begin with CPU-only synthesis, then change one assumption at a time:

```sh
python host/gameecho.py compile artifacts/original.jsonl --output artifacts/profile.json
python host/gameecho.py compile artifacts/original.jsonl --memory-percent 20 --working-set-mib 8 --output artifacts/profile-memory.json
python host/gameecho.py compile artifacts/original.jsonl --gpu-mode kgsl --output artifacts/profile-gpu.json
```

Memory percentage divides the nominal instruction budget between the two kernels; it is not an observed instruction mix. Working set is 1, 2, 4, 8, or 16 MiB per worker. Default memory fraction is zero so no memory assumption is hidden.

If GPU counters are unavailable, `--gpu-mode fixed --gpu-duty 0.2` explicitly requests a synthetic 20% draw budget. Missing recorded GPU data is never silently replaced with zero in `kgsl` mode. Duty is capped at 0.9. Optional `--pin-recorded-cpu` reports affinity errors and does not reproduce the original migration history.

## Replay

```sh
python host/gameecho.py replay --serial REPLAY_SERIAL --apk app/build/outputs/apk/debug/app-debug.apk --profile artifacts/profile.json --output artifacts/replay-result.json
```

The helper installs the optional debug APK, transfers exact profile bytes using `run-as`, launches replay, and retrieves the result. Profiles and reports remain in app-private storage. For manual operation, select **Import profile**, **Start replay**, and **Export latest result** in the app.

Recorded-profile SoC mismatches are rejected. The visibly labeled synthetic demo bypasses that check only for execution tests:

```sh
python host/gameecho.py demo --output artifacts/demo.json
```

Limits: 2 MiB profile, 16 workers, 1200 intervals, approximately 120 seconds, and 16 MiB per worker. Fixed work is released at each interval. Late work is reported and carried forward rather than discarded to force FPS. A deadline five seconds after the planned session end bounds overrun. Backgrounding or Stop cancels work and marks the result incomplete. Keep the phone unlocked and the app visible.

## Independent validation

Runtime nominal counts and requested duty are inputs/work accounting and cannot prove fidelity. Collect separate, aligned original/replay PMU captures. The replay process includes UI, coordinator, JNI, and rendering overhead. If only the recording phone is rooted, validate original and replay on that phone first.

```sh
python host/gameecho.py compare artifacts/original-validation.jsonl artifacts/replay-validation.jsonl --output artifacts/comparison.json
```

Comparison reports whole-process instructions/s, cycles/s, generic cache misses/s, CPU seconds/s, and available GPU busy fraction. Missing counters and energy stay null. There is no automatic equivalence verdict. Align warm-up, active windows, and idle tails manually. `/proc` CPU time and user-only PMU counts have different boundaries.

For performance/power assessment, repeat runs with controlled temperature, charging, battery, brightness, refresh rate, and background activity. Use independent frame traces and verified rail counters or external power equipment. Measure capture overhead and keep calibration data separate from holdouts.

```sh
python -m unittest discover -s tests -v
python tools/smoke-device.py --serial REPLAY_SERIAL --apk app/build/outputs/apk/debug/app-debug.apk
```

The device test covers exact-byte import including Windows CRLF, normal replay, background cancellation, and SoC rejection. Results stay in ignored `artifacts/device-smoke/`. It leaves a demo loaded without starting further work.

Next experiment: capture a repeatable 10-second scene on the rooted PMU phone, replay on that same phone, and independently measure replay. Compare instructions and cycles first, then vary memory and GPU settings separately. Matching instructions with different cycles/energy is evidence that the synthetic model remains insufficient.

## Primary sources

- [Linux perf_event_open](https://man7.org/linux/man-pages/man2/perf_event_open.2.html): per-thread counting and multiplexing-time metadata. No vendor-specific raw events are assumed.
- [Android NDK CMake](https://developer.android.com/ndk/guides/cmake) and [AGP 8.10 compatibility](https://developer.android.com/build/releases/agp-8-10-0-release-notes): build-tool baseline.
- [Perfetto GPU sources](https://perfetto.dev/docs/data-sources/gpu): future richer GPU capture path.
- [KGSL implementation](https://android.googlesource.com/kernel/msm/+/a31dc311c827d6b522e0f219c6213d4399bcaa06/drivers/gpu/msm/kgsl_pwrctrl.c): provenance for the optional busy/total adapter; target-kernel validation remains required.

Earlier GFXReconstruct and rt-app comparisons remain in the project specification. Their code is not copied into this POC.
