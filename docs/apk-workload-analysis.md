# Genshin APK and live workload analysis

The installed game provides useful structural evidence for GameEcho. The most
actionable finding is a display mismatch: the game used **60 Hz**, while the
selected replay profile used **120 Hz**. Their surface sizes and CPU scheduling
also differ. These are measured differences, not yet proven causes of the frame
tail gap or measured energy savings.

Analysis date: 2026-11-30. Device: Galaxy S20 FE SM-G781B, SM8250, Android 13,
unrooted. Game: `com.miHoYo.GenshinImpact`, version
`7.2.0_48751704_49008628` (1258). The scene was the Character Attributes preview
used in the [controlled calibration](controlled-calibration.md).

## What the installed package establishes

Five APK splits were inspected locally. ZIP/header scans, Android SDK `aapt2`
manifest inspection and NDK `llvm-readelf` supplied independent evidence.

| Observation | Evidence | Consequence for the model |
| --- | --- | --- |
| Unity-derived engine | `2017.4.30f1` markers in `globalgamemanagers` and native code; Unity activity metadata and live thread names | Use Unity-style main/render/worker roles as initial hypotheses. The marker does not establish the exact customized engine revision |
| Consolidated ARM64 native build | 25 native libraries; `libyuanshen.so` is 359,775,816 uncompressed bytes; no separate `libunity.so` or `libil2cpp.so` in the splits | Code size is not executed instruction count, resident memory or a cache working set |
| Both graphics paths exist in code | GLES/EGL dependencies and imports; Vulkan submission/presentation strings | Static presence cannot select the active API; use runtime evidence below |
| Thermal feedback capability | `libmiHoYoAndroidADPF.so` imports thermal-manager, status and headroom functions | A future adaptive model needs measured thermal state; imports do not prove calls, thresholds or adaptation during this scene |
| OS game classification | Manifest sets `isGame=true` and game application category | Record classification and vendor game policy as experiment conditions. GameEcho currently lacks this classification; its effect is unmeasured |
| Limited app-level instrumentation | Non-debuggable package, no manifest `profileable` element, stripped main native library | System scheduling traces work here, but exact source tasks, app profiler access and hardware counters are separate capabilities |

The metadata file begins with a custom `MHY` header. No decryption, integrity
bypass, code injection or repackaging was attempted. An exported game-state
service and IL2CPP-related JNI names were found but not invoked; they do not
establish a supported external profiler API. `hardwareAccelerated=false` on an
Android activity concerns View rendering, not proof of software game rendering.
See the [Android manifest reference](https://developer.android.com/guide/topics/manifest/application-element)
and [profileable reference](https://developer.android.com/guide/topics/manifest/profileable-element).

## What ran on this phone

A 12-second Perfetto capture recorded scheduling, wakeups, CPU frequency/idle,
graphics slices and process identities. Trace bounds span 12.033159 seconds.
Manual brightness was 128 for both app diagnostics. The game scene passed the
fixed label gate before and after capture (0.992 and 0.993 coverage; minimum
0.8). This is a short structural diagnostic, not a repeated calibration result.

| Runtime observation | Genshin | Current GameEcho replay |
| --- | --- | --- |
| Active display refresh | 60 Hz | 120 Hz |
| Presented surface | 1378 x 620 crop, scaled to 2400 x 1080 in landscape | 512 x 512 buffer in portrait UI |
| Graphics submission | 360 `eglSwapBuffers` slices on the game's `UnityGfxDeviceW` thread | GLES renderer with repeated `glFinish` in a wall-time budget |
| CPU organization | Multiple main/render/worker/audio/network roles, different core distributions | Four unpinned nominal CPU workers, independent of graphics |
| Thermal capability | Native imports for Android thermal status/headroom | No matching adaptive thermal policy |

SurfaceFlinger identifies the surface geometry and active display mode. The
1378 x 620 crop does **not** establish the dimensions of every internal render
pass. The EGL slices establish an active EGL presentation path during this
window, consistent with GLES. They neither count GPU draw calls nor prove the
absence of all Vulkan work. Swap calls are not a replacement for measured
presented FPS.

Total game scheduled CPU time was **18.207822 CPU-seconds**, about **1.513 CPU
cores on average**. There were **45 scheduled thread identities**. The following
groups account for most of that work; names are observations, not recovered task
definitions.

| Thread-name group | Scheduled identities | CPU-seconds | Share of game CPU time |
| --- | ---: | ---: | ---: |
| UnityMain | 2 | 5.388604 | 29.59% |
| Worker Thread | 3 | 5.346434 | 29.36% |
| UnityGfxDeviceW | 1 | 2.360371 | 12.96% |
| NativeThread | 1 | 1.881038 | 10.33% |
| UnityMultiRende | 1 | 0.784205 | 4.31% |
| AAudio_4 | 1 | 0.650921 | 3.57% |
| MIHOYO_NETWORK | 1 | 0.444978 | 2.44% |

One UnityMain identity accounts for 5.386080 seconds; the other accounts for only
0.002524 seconds. Do not merge identities into a single task timeline merely
because their names match. Context switches delimit scheduled slices, not engine
tasks. Sleeping time does not identify a particular GPU fence or task dependency.

CPU time across frequency-policy groups was **40.73% on CPUs 0-3**, **58.58% on
4-6**, and **0.69% on 7**. Main and render groups ran almost entirely on 4-6;
79.90% of the three workers' CPU time ran on 0-3. This supports separate scheduling
roles. It does not prove explicit affinity in the original game. Policy maxima
were 1804.8, 2419.2 and 2841.6 MHz respectively; these groups alone do not identify
core microarchitecture or cache topology.

The trace health query found no nonzero loss, overrun or overwrite counters.
It reported `config_write_into_file_no_flush=1`, a trace-processor configuration
advisory. Capture overhead was not measured against a trace-free run, so this
CPU total must not replace the earlier calibration reference. The battery was
100%, USB powered; thermal service reported status 0 and AP 31.4 C after the
capture. These snapshots do not establish steady-state temperature or energy.
`dumpsys game` reported no intervention for the package; vendor policy remains
an unknown. Reading the game's process maps was denied.

## Model changes to test, in order

These are design priorities. This change adds inspection tooling and findings;
it does not alter the Android workload or claim a new calibration improvement.

| Priority | Parameter or condition | Small discriminating experiment | Evidence needed before adoption |
| --- | --- | --- | --- |
| 1 | Actual display Hz and frame release/presentation phase | Start a new study with a verified common 60 Hz mode. Hold work/profile constant; compare repeated presentation intervals with the prior mode | Per-run active mode, presented timestamps, completion, CPU and interval tails. Do not tune the already-used holdout |
| 2 | Surface dimensions, orientation and display content distribution | Separately match the observed landscape surface size, then synthetic luminance/color distribution | Read back surface geometry; distinguish GPU work, compositor cost and display energy. Same brightness setting alone is insufficient |
| 3 | CPU role budgets, wake cadence and eligible core groups | Split nominal work into main/render/worker roles with the observed CPU shares as initial priors; vary placement separately | Scheduler CPU time by identity/group, runnable delay and frequency residency; PMU work counts when access exists |
| 4 | Graphics passes, work units and queue depth | Replace budgeted `glFinish` loops with explicit draw/pass work and controlled outstanding frames. Test pacing separately | Submission/fence/presentation timing; independently measured GPU busy/time/counters when available |
| 5 | Memory working set, reuse, stride and sharing | Sweep one locality or footprint parameter at a time, with fixed CPU and graphics work | Cache/TLB evidence and real memory-controller bytes. APK sizes cannot supply these values |
| 6 | Game classification and thermal response | First compare classification alone; then use longer controlled runs to identify adaptation | Actual mode/frequency/thermal history and validated power measurement, with repeated starting conditions |

The display mismatch was measured in these new diagnostics. It was not verified
for every earlier calibration run, so it cannot be used to retroactively explain
all prior results. The previous fresh holdout still failed the frame p95 gate
(about 25% gap). CPU/FPS agreement does not validate GPU, DRAM or energy behavior.

For the human context, set engine family, package/build, observed EGL/GLES path,
scene and measured display conditions with provenance. Keep exact engine fork,
render pipeline, internal pass resolution, dynamic-resolution algorithm, core
designs, cache hierarchy and DRAM specification unknown until independently
established. In particular, do not put the surface crop into the existing
`render.resolution` field, which means internal render resolution.

## Lessons from comparable tools

Primary sources checked 2026-11-30. These are design references, not dependencies
added by this change.

| Tool or platform | Transferable lesson | Local decision and limitation |
| --- | --- | --- |
| [Android Frame Pacing / Swappy](https://developer.android.com/games/sdk/frame-pacing) | Presentation timestamps and fences address pacing and queue buildup beyond a Choreographer callback | Test presentation timing after matching Hz. Swappy is a candidate for GameEcho, not evidence that Genshin uses it or that it will fix the tail gap |
| [Unity thread configuration](https://docs.unity3d.com/Manual/android-thread-configuration.html) | Main, rendering and worker roles need distinct treatment | Use role names as priors, then measure. Current Unity documentation is not a specification of this customized older engine |
| [AGI requirements](https://developer.android.com/agi/start) and [frame tracing](https://developer.android.com/agi/frame-trace/frame-profiler) | Detailed GPU inspection requires a suitable app/driver setup; GLES tracing through ANGLE changes the graphics path | Defer invasive game capture. The installed package is not debuggable; this is not a drop-in capture path here |
| [GFXReconstruct on Android](https://github.com/LunarG/gfxreconstruct/blob/dev/USAGE_android.md) | Vulkan API capture/replay preserves graphics calls, not CPU gameplay semantics | The documented per-app layer workflow requires a debuggable target. No capture layer was injected, and graphics replay would not reproduce the CPU workload |
| [Android thermal API](https://developer.android.com/games/optimize/adpf/thermal) | Thermal status/headroom can inform adaptation | Collect status and headroom; query headroom no faster than once per ten seconds and handle NaN. These values are not watts |
| [Perfetto power counters](https://perfetto.dev/docs/data-sources/battery-counters) | Battery and rail measurements have different boundaries and device support | Prior rail probing yielded no usable rails. USB-powered battery current is not workload power; use validated counters or an external instrument |

Root access might enable more instrumentation, but it cannot recover a task DAG
from names or guarantee GPU/DRAM counter access. Even with an identical SoC,
several synthetic workloads can fit CPU time and FPS while using different
instruction mixes, memory traffic and energy. Keep such quantities unmeasured
until a valid instrument is available.

## Reusable inspection and provenance

The new host command inventories already-local APK splits. It streams bounded
native/DEX scans, reports truncated scans, hashes inputs and checks selected
asset headers. It does not execute, extract or modify APK contents. Its output
labels all markers as static evidence; absence of a string is not proof of an
absent feature. It does not parse binary manifests or ELF imports; the findings
above also used the separate SDK/NDK tools.

```sh
python host/gameecho_apk.py --directory artifacts/apk-analysis --output artifacts/apk-analysis/inventory.json
```

The local diagnostic used a 12,000 ms Perfetto config, 16 MiB + 4 MiB buffers,
file streaming every 500 ms, `sched_switch`, `sched_waking`, CPU frequency/idle,
the `gfx` atrace category, process stats and SurfaceFlinger FrameTimeline.
Configuration was passed on standard input because the service could not read
the config in `/data/local/tmp`. Perfetto trace processor v59.1 produced the
aggregates. Queries join `sched -> thread -> process`, filter the exact game
process name and positive durations, then group by thread identity/name or CPU.
Graphics attribution joins `slice -> thread_track -> thread -> process` for
`eglSwapBuffers`.

| Local input | SHA-256 |
| --- | --- |
| Base APK | `f0a0c3191cd77e2012425fe9fe83cf94b3f4b8f499273bf2375841970dac4cdb` |
| ARM64 split | `5ef892dbed0ea3f7a408e6f525425af3c1654bf12f513842c10adce03b2da3a8` |
| Asset split | `14215e4d47640f8d462186c671b1188280b9fc815cfca9f8ce828e609002911b` |
| Successful diagnostic trace | `6f5c5bd942988162e2560911cba8dadeb52f19664a94383c3c8c671a09bb946b` |
| Perfetto configuration | `1e07b956c348c4288e70211f79bea1faa43b092644c60d4d22f914f8291acfc3` |
| Replay profile in display probe | `adb01f461ee9bd14bbdef304da25e251b2403e1ac1ec1011ab4d406bea7b5940` |

An earlier wrong-scene attempt and a config-permission failure produced no usable
trace and were excluded. The six-second replay display probe was deliberately
stopped after diagnostics; it is not a completed calibration trial. Every device
batch used `finally` cleanup, restored brightness 255/manual mode, sent explicit
sleep, and verified **`mScreenState=OFF`**. No cleanup restoration errors were
reported. No bootloader or root changes were made.

APK copies, extracted libraries, screenshots and raw traces remain ignored and
local. Only concise findings and inspector source/tests are published. Inspector
tests cover marker boundaries, scan limits, truncated version strings and
non-extraction; host regression tests also pass. Static false positives and
custom/obfuscated formats remain explicit limitations. Existing recording,
profile schemas, Android code and calibration results are unchanged.
