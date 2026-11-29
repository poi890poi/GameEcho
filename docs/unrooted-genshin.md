# Non-root Genshin test: 29 November 2026

**Useful measurements are possible without root, but the current PMU replay
capture cannot run against Genshin on this phone.** The new read-only host
collector measures process CPU time and, where supported, actual surface
presentation timing. It preserves missing metrics as unavailable.

## Observed setup

- Samsung Galaxy S20 FE SM-G781B, SM8250, Android 13/API 33.
- Genshin package `com.miHoYo.GenshinImpact`; package manager version
  `7.2.0_48751704_49008628`, versionCode 1258. These are observed installed values.
- Authorized ADB shell UID 2000, existing production installation, no root.
- Entered the existing game session and sampled a live scene without movement
  input. No game settings, device security, governors or power policy were changed.
- USB powered, battery 100%; reported battery temperature was 29.8 C across the
  three samples. This is battery temperature, not CPU/GPU junction temperature.

## Capability results

| Source | Actual result | Valid use and boundary |
| --- | --- | --- |
| Native ARM PMU attach to Genshin main thread | Instructions and CPU cycles both failed with errno 13 (`EACCES`) | PMU unavailable to this shell/application combination, despite `perf_event_paranoid=-1`; no attempt to bypass restrictions |
| Existing native recorder | Initial probe stopped at its 128-thread limit; Genshin had about 200-202 threads | Separate current POC capacity limit; even a rooted future run needs this addressed and its overhead tested |
| `/proc/PID/stat` | User+system CPU ticks readable; `CLK_TCK=100` | Main-process CPU time per elapsed second, aggregated over its threads; no instruction counts |
| Per-thread `/proc` snapshots | Thread names, IDs, start ticks and CPU ticks readable | Thread inventory and coarse CPU work distribution; no task DAG or instruction mix |
| Perfetto scheduler tracing | Scheduled CPU time and target thread names available in corrected capture | Useful CPU/core/thread timing without root; record instrumentation overhead separately |
| SurfaceFlinger layer latency | Advancing actual-present timestamps for the target BLAST SurfaceView | Surface presentation FPS and interval distribution; not render callback count or frame target |
| Perfetto FrameTimeline | Corrected trace contained compositor records but no usable Genshin layer records | Do not report compositor FPS as the game's FPS |
| KGSL `gpubusy` | Readable busy/total pairs | Whole-GPU diagnostic only; counter semantics, coverage and interference from other readers not independently validated |
| GPU frequency sysfs | Permission denied | Unavailable through the probed paths |
| Memory | Process memory statistics readable | RSS/PSS describe residency, not DRAM throughput |
| Power rails | Initial Perfetto power probe reported `power_rail_empty_packet` | No usable rail measurement obtained |
| Battery data | State/current readable while USB powered | Cannot infer whole-game/SoC power from battery flow in this setup |

## Repeated capture-path results

These three nominal 10-second samples test measurement plumbing. Actual CPU
windows were approximately 10.27-10.28 s because of polling/ADB overhead.
Frame windows run between observed presentations and differ slightly from CPU
windows. CPU units are CPU-seconds per wall-second: 1.14 means about 1.14 logical
cores' worth of execution, not 114% of the entire eight-core SoC.

| Sample | CPU s/s | Surface FPS | Present interval p95 | Threads first/last |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1.1536 | 14.7679 | 67.8643 ms | 202 / 201 |
| 2 | 1.1369 | 14.7681 | 67.8543 ms | 201 / 200 |
| 3 | 1.1398 | 14.7702 | 67.8313 ms | 200 / 202 |

The median CPU value was 1.1398 s/s. Maximum CPU-counter read duration was 94 ms;
the tool records this uncertainty rather than claiming tightly synchronized
sub-frame windows. GPU busy diagnostics were approximately 28.5-28.6%, but are
not promoted to validated calibration metrics.

A separate sample after one screen tap measured 1.3053 CPU s/s and 17.9038 mean
surface FPS over about 10.27 s. Its first two CPU intervals were about 1.87 and
1.97 s/s before returning close to the earlier range. This is a single probe,
not a repeated causal experiment or proof of a particular game/OS policy.

**Do not use these samples as a game-performance baseline.** The screen later
dimmed, and the live scene/character state changed between visual checks. Input
inactivity, background game activity and display/power policy were not isolated.
The observed 14.77 FPS is specific to this condition; it is not a Genshin device
benchmark. The phone was returned to Home after testing to stop leaving the live
scene unattended. No calibration was fitted to these measurements.

## Reusable collector

```sh
python host/gameecho_unrooted.py --serial PHONE --package com.miHoYo.GenshinImpact --seconds 10 --output artifacts/genshin/sample-1.json
```

Use `--adb PATH` if ADB is not on PATH. Optional `--kgsl` enables the Qualcomm
busy/total diagnostic. The app must already be running. The command does not
launch apps, simulate input or change settings. Capture duration is bounded to
2-30 s and polling to 0.25-1 s. Total command time also includes setup/readout;
each individual ADB read has a 15 s timeout.

The collector selects a unique target BLAST SurfaceView. If several candidates
exist, supply an exact `--layer` from `adb shell dumpsys SurfaceFlinger --list`.
If no supported surface is found, CPU collection can still finish with surface
timing unavailable. Do not combine several game/UI surfaces into one FPS count.

Actual-present timestamps are the second column in the AOSP FrameTracker dump.
The parser rejects zero and pending-fence sentinels. It deduplicates overlapping
ring snapshots and rejects resets, missing sources, non-advancing streams and
lost ring overlap. Unsupported output is unavailable, never zero FPS. It does
not clear global SurfaceFlinger statistics. See the
[AOSP FrameTracker implementation](https://android.googlesource.com/platform/frameworks/native/+/master/services/surfaceflinger/FrameTracker.cpp)
for the timestamp column order, and Android's
[game frame-rate guidance](https://developer.android.com/topic/performance/issues/slow-session)
for presentation-based measurement.

The JSON retains samples, thread snapshots, battery state, timing overhead and
an aggregate summary. Failed captures retain partial output with `complete=false`.
Successful output includes a SHA256 evidence identifier. An existing output file
is not overwritten. Store files under ignored `artifacts/`; they may contain
device/build identifiers and private scene context.

This collector intentionally does not emit a lab observation that pretends all
conditions passed. Before agent calibration, define a repeatable safe scene,
fixed camera/settings, controlled input/idle policy and cooldown; check capture
overhead and align the CPU/frame windows. Use a narrower CPU/frame contract if
those are the only validated instruments. PMU instruction counts, exact memory
access patterns, DRAM bandwidth and power remain separate missing capabilities.
CPU-time fitting is possible in principle without PMU but must be labeled
calibrated synthetic load, not instruction-equivalent replay.

## Perfetto diagnostic lessons

The phone has Perfetto v25. The initial config rejected the newer
`BATTERY_COUNTER_VOLTAGE` enum; it was removed from the diagnostic probe.
An initial single-buffer ring capture did not retain usable target process
metadata. Streaming to a bounded local file with process/frame data in a separate
buffer retained target identity. That corrected trace had no reported lost or
overwritten events in the queried statistics. It still reported the advisory
`config_write_into_file_no_flush`; future streaming configs should include a
supported periodic flush setting. Do not ignore capture-health diagnostics.

The corrected approximately 10.03 s trace attributed 2.494 CPU s to `UnityMain`
and 2.470 CPU s to `UnityGfxDeviceW`. These observed thread names support a Unity
engine hypothesis, but do not establish engine version or graphics API. Hardware
and engine facts still belong in the human context guide with their provenance.

Analysis used the official Perfetto trace processor v59.1 Windows binary, checked
against the SHA256 in the official launcher manifest. The dependency and raw
traces remain local and ignored. Trace source guidance:
[Android Perfetto tool](https://developer.android.com/tools/perfetto).

## Software validation and retained evidence

All 55 host tests passed, including seven new checks for procfs parsing, process
identity, timestamp column/sentinels, duplicate frame history, stale/lost/reset
streams, invalid GPU denominators and missing power/DRAM/PMU data.

Raw captures and private visual checks are under ignored
`artifacts/genshin-unrooted/`. Capture SHA256 identifiers:

| Sample | SHA256 |
| --- | --- |
| 1 | `76d23a47cfe7b03b90e45e8d7f08a967ff96984d8853e3b350656d3591cebcb3` |
| 2 | `e0fcd5860a5c33df888b75329a0e92ac7e47ae587c1e24554b97e57768d449c7` |
| 3 | `27cf9d5c33878caf49d1d28e9bf2dcdbaa943d74c8ef5d8fb0248a68c1c3043c` |

Only code, small software fixtures and this concise finding record belong in Git.
The PMU recorder, Android app and calibrated-model rules are unchanged. No claim
of replay fidelity, power matching or optimization improvement is made.
