# Controlled Genshin calibration: 29 November 2026

This study compares a fixed **Character Attributes preview** with a fitted
synthetic workload on the same unrooted Galaxy S20 FE (SM8250, Android 13).
It measures main-process CPU seconds per elapsed second, presented FPS, and
p95 presentation interval. It does not measure GPU equivalence, memory bandwidth,
instruction mix, or power. CPU time does not establish matching CPU frequency,
per-core residency, or thread/task structure. Collection overhead was not separately
measured against an uninstrumented run. A menu preview is not an active-world gameplay benchmark.

## Measured results

**CPU and average FPS gaps improved; the full three-metric match was not validated.**

Each entry is the median of three separate 30-second captures. Gaps are absolute relative differences from the game; a lower p95 interval is not automatically a better workload match.

| Metric | Genshin | Initial replay | Selected replay | Initial gap | Selected gap | Gap reduction |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CPU time (s/s) | 1.3036 | 1.0945 | 1.3406 | 16.04% | 2.84% | 82.28% |
| Presented FPS | 30.0917 | 59.9678 | 29.9973 | 99.28% | 0.31% | 99.68% |
| p95 frame interval (ms) | 33.9735 | 25.4048 | 42.4402 | 25.22% | 24.92% | 1.19% |

The worst normalized gap fell from 19.857 to 2.492 (87.45% smaller). P95 changed from too short at about 60 FPS to too long at about 30 FPS; its absolute mismatch did not materially improve.

| Trial | Single change from parent | CPU s/s | FPS | p95 ms | Decision |
| --- | --- | ---: | ---: | ---: | --- |
| 0 | Initial seed | 1.0945 | 59.9678 | 25.4048 | accepted |
| 1 | Frame period 33.333333 ms | 1.0447 | 29.9993 | 42.4389 | rejected |
| 2 | Frame period 33.86 ms | 1.0214 | 29.5278 | 42.3711 | rejected |
| 3 | CPU scale 1.25, from rejected trial 1 | 1.3406 | 29.9973 | 42.4402 | accepted |
| 4 | GPU scale 0.5, from trial 3 | 1.2757 | 30.0000 | 42.4203 | rejected |

### Fresh validation after freezing

| Metric | Fresh Genshin | Frozen replay | Relative gap | Relative tolerance |
| --- | ---: | ---: | ---: | ---: |
| CPU time (s/s) | 1.2913 | 1.3407 | 3.83% | 15% |
| Presented FPS | 30.0905 | 30.0074 | 0.28% | 5% |
| p95 frame interval (ms) | 33.9623 | 42.4478 | 24.98% | 10% |

Terminal verdict: **not-validated**. Repeat stability: **passed**. The selected model was frozen at `2026-11-29T15:27:45.228501+00:00`; both validation batches started afterward. These observations were not used for another parameter update.

This study contains 24 valid 30-second captures: three development references, fifteen trial captures, and six fresh validation captures. The [small aggregate result file](controlled-calibration-results.json) records ranges, parameter values, profile/APK/contract hashes and the evidence-bundle digest. Raw telemetry and screenshots remain under ignored local `artifacts/calibration-controlled/`.

Verification: 62 host tests passed; Android build and lint completed with 0 errors and 19 warnings. Selected replay runs completed their work with no recorded deadline misses. Final batch cleanup restored brightness 255 and mode 0 and verified **`mScreenState=OFF`**. Cleanup is mandatory on failure as well as success.

## Method and fixed acceptance contract

- Existing game installation, version `7.2.0_48751704_49008628` (1258).
- Same character preview, camera and settings; no movement or combat. A local
  screenshot label mask checks the scene before and after every reference capture.
  Screenshots and account details stay in ignored local storage.
- Manual brightness 128 during batches, then restore the previous brightness and
  mode. Existing refresh policy and Wi-Fi stay unchanged. USB powered, battery
  at least 95%, battery sensor 28–35 C (observed 28.8–30.8 C). This does not constrain junction temperature.
- Allow reconnect to finish, reopen the menu if necessary, warm it for at least
  45 seconds, then collect three independent 30-second windows. Each capture has
  another five seconds of settling. Tap an inert location once per second in both
  apps to avoid the game overlay's idle policy.
- `/proc/PID/stat` user+system ticks measure actual process CPU time (100 Hz).
  SurfaceFlinger actual-present timestamps measure FPS and interval p95. Deduplicate
  snapshots, reject missing/stale history and require ring-buffer overlap.
  The two windows have ADB timing uncertainty; each must be within 0.5 s of 30 s.
  Window zero is the local analysis origin after settling, not application launch.
  This study uses constant work across all profile intervals.
- Median across three repeats. Relative tolerances: CPU 15%, FPS 5%, p95 10%;
  absolute floors: 0.05 CPU s/s, 0.5 FPS, 2 ms. A repeat range must not exceed half
  its metric's tolerance. The score is the largest gap divided by its tolerance.
- Freeze the selected parameters before collecting fresh reference and replay
  holdout batches. A failed holdout remains a failed validation; do not retune it.

The base is a `calibrated-load` profile: four unpinned synthetic workers, 45 million
nominal work units per worker per 200 ms, 20% memory-kernel iterations, 4 MiB per
worker, GPU duty 0.15, 48-second duration and initial frame period 16.666667 ms.
Those work units are an implementation estimate, **not measured game instructions**.
Only one parameter changes per proposal. The runtime receives no measured target
CPU time or holdout results during a replay.

Genshin uses the full landscape display; the POC retains its portrait UI and
512×512 synthetic surface. This study therefore cannot establish visual, GPU,
whole-device power, or render-resolution fidelity even if these three metrics agree.

## Reproduction and cleanup

Build/install the POC using the existing guide. The controlled batch tool requires
Pillow and an operator-verified local scene template. Its default coordinates and
white-label ROI fit this phone's 2400×1080 landscape layout; verify them before
using another layout or language. The gate detects scene transitions, not all
possible state changes. Do not redistribute captured game screenshots.

```sh
python tools/controlled-study.py reference --serial PHONE --output-dir artifacts/study --scene-template artifacts/study/character.png
python tools/controlled-study.py trial0 --serial PHONE --output-dir artifacts/study --profile artifacts/study/trial-0.json
```

Use `host/gameecho_lab.py` to initialize, propose, submit reviewed observations,
freeze and validate, as described in the agent guide. Capture evidence alone does
not certify conditions; review the scene gates, battery state, exact profile hash,
runtime completion and that the measured window falls inside replay work. Missing
metrics must stay unavailable. Keep separate evidence hashes for each physical run.

All batches use `gameecho_device.test_device` in `finally`. Work stops, temporary
settings are restored, `KEYCODE_SLEEP` is sent, and `dumpsys display` must report
`mScreenState=OFF`. DOZE is not accepted. A cleanup failure makes the command fail
and is recorded in its receipt. The command-line recorder, replay and non-root
collector also sleep after completion; the smoke test uses the same guard.

## Rejected setup measurements

A resumed game returned to the live world. Those captures were excluded. A first
image check also rejected a valid menu because it included animated particles;
it was replaced with a fixed white-label mask and checked against both known-world
and known-menu screenshots. Two ten-second reference batches then exceeded the
CPU repeatability bound (about 9–11% range). Before measuring any replay baseline,
the study moved to 30-second windows while retaining the same tolerances. All
rejected batches remain local; none contribute to the calibration score.

## Search decisions

The unchanged replay had median CPU 1.094 s/s, FPS 59.968 and p95 25.405 ms,
versus the reference's 1.304 s/s, 30.092 FPS and 33.973 ms. The score was 19.857
tolerance units. A 33.333333 ms frame period removed most of the FPS gap, but CPU
regressed just beyond the fixed limit and p95 remained long. A 33.86 ms proposal
also failed the CPU regression limit. Both results were retained as rejected.

To test a repair without changing two parameters in one experiment, the agent
tools gained an explicit measured parent option. Trial 3 starts from trial 1
and changes only `cpu_scale` to 1.25. Acceptance still uses the original incumbent,
contract, noise limit and per-metric regression checks. This search change does
not relabel either rejected trial as accepted.

The repaired CPU trial was accepted with median CPU 1.340621 s/s, FPS 29.997330,
and p95 42.440157 ms. Its CPU gap is 2.84% and FPS gap 0.313%; p95 still misses
by 24.92%. This is an improvement, not a full match. The following diagnostic
changes only GPU scale from 1.0 to 0.5 to test the draw-budget contribution to
presentation tails. It cannot establish real-game GPU load without an independent
GPU measurement.

The GPU-scale 0.5 probe had p95 42.420 ms versus 42.440 ms for its parent. Its
worst normalized gap improved by only 0.00584, below the predeclared 0.05 minimum,
so it was rejected. Trial 3 was frozen with the original GPU budget retained.
Neither cadence alignment nor halving the GPU budget closed the tail gap. These
tests do not identify the exact presentation-jitter cause; submission/presentation
phase measurements are needed before attributing it to a particular subsystem.
