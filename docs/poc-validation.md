# POC validation: 29 November 2026

Version 0.2 adds context collection/review and Android context display/export. Its host suite now has 25 passing tests. Read-only S20 FE discovery returned 110 observations; supplied context and its semantic hash survived a complete replay/export. Native workload execution is unchanged. See the [context guide](human-context.md) for the new contract and limitations. The initial 0.1 measurements below remain historical evidence, not new fidelity results.

The implementation runs, but original-game recording/replay equivalence has not been established.

## Contract

This new feature adds a host CLI, rooted ARM64 PMU recorder, and Android replay app. Replay uses the profile and explicit kernel/GPU settings. Independent PMU, frame, and energy observations are evaluation data, not feedback used to force a passing result. No other app, root/security setting, governor, or release track is changed.

The synthetic smoke input has two workers, 25 intervals of 200 ms, 20% assumed memory-loop work, 4 MiB per worker, and a 20% synthetic GPU wall-time budget. The versioned `demo` command generates it. It is not a game recording.

## Observed checks

| Check | Result | Evidence boundary |
| --- | --- | --- |
| Android debug APK | Built | ARM64, API 29 minimum, AGP 8.10.1 / NDK 27.2.12479018 |
| Android lint | 0 errors, 19 warnings | Includes POC UI localization/layout concerns; not zero warnings. |
| Native recorder | Built and executed | Probe observed 20 target threads; PMU instruction access returned error 13 on the unrooted phone. |
| Initial verified replay | Completed | S20 FE SM-G781B / SM8250; 2 workers, 306,000,000 nominal loop instructions, zero missed CPU intervals. |
| Initial GPU activity | Executed | 291 renderer callbacks, 835 draws, no missing requested GPU interval; not independently measured presented frames or utilization. |
| Initial elapsed time | 5.0165 seconds | Runtime telemetry, not an original-game comparison. |
| Profile provenance | Exact bytes/hash matched | Device regression also sends Windows CRLF deliberately. |
| Host regression suite | 10 tests passed | PMU scaling, missing data, timing, coverage, TID reuse, parameter bounds, and comparison uncertainty. |
| Device regression suite | 4 checks passed | Exact-byte transfer, normal replay, cancellation on backgrounding, and visible SoC rejection. |
| Rooted gameplay capture | Not run | Neither connected phone exposed `su`; no rooted recording phone was available. |
| Game/DRAM/power fidelity | Unvalidated | No independent original/replay pair or external energy measurement yet. |

Raw JSON, logs, screenshots, and profiles remain only in ignored local `artifacts/`. This table is the committed aggregate evidence.

## Diagnosed issues

- Output-only ADB `exec-out` did not forward profile input; the remote file stayed empty. Input-capable shell transfer and bounded command timeouts fixed the stall.
- Windows newline normalization changed profile bytes. Base64 transport now preserves the original SHA-256; the device regression checks exact bytes.
- The initial device-test assertion assumed `exec-out` returned the remote file-read exit code. File-existence checks now use shell exit status. Recording also validates the completion footer rather than trusting transport success.
- An ARM64 `std::min` type-deduction conflict prevented the first recorder build. An explicit `uint64_t` type fixed compilation.

## Decision

Retain as a runnable POC and measurement harness. Do not describe it as equivalent game replay or treat nominal counts as proof of accuracy. Next evidence: a complete rooted PMU capture, an independent same-phone replay capture, then a fresh holdout session. Synthetic success does not replace those checks.
