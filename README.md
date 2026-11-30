# GameEcho

GameEcho is a PC-assisted Android workload recording and replay experiment.

**Status: working replay POC; rooted gameplay recording validation is pending.** The Android app has run synthetic CPU, memory, and GPU workloads on a Galaxy S20 FE (SM8250). This demonstrates execution and control flow, not game-performance or power equivalence.

Start with the [POC guide](docs/poc.md) for build, record, compile, replay, and comparison commands. See [validation results](docs/poc-validation.md) for observed checks and limitations.

Version 0.3 adds optional `frame_period_ms` control and a [controlled non-root
calibration workflow](docs/controlled-calibration.md). Device commands now stop
work and verify the display is OFF, including after failures.

Version 0.2 adds a [human hardware/game context guide](docs/human-context.md): read-only phone discovery, an interactive questionnaire, typed core/cache/DRAM wizards, source/assumption tracking, and context propagation into recordings, profiles, and Android results.

```sh
python host/gameecho.py context init --output artifacts/game.context.json
python host/gameecho.py context guide artifacts/game.context.json
python host/gameecho.py context review artifacts/game.context.json --output artifacts/context-review.md
```

Read [the project specification](docs/project-specification.md) for the problem, requirements, architecture, methods, validation gates, and implementation stages.

The [parameterized model design](docs/parameterized-model.md) and [agent calibration tools](docs/agent-calibration.md) add a bounded `ask -> measure -> tell` workflow. Agents can tune CPU work, memory settings and synthetic GPU budgets, compare independent repeated measurements, retain negative results, and freeze a model before fresh validation. Full sensor collection and richer task/render graphs remain future work; the tools do not establish game equivalence by themselves.

An [unrooted Genshin test](docs/unrooted-genshin.md) verified process CPU-time and surface-presentation collection on the S20 FE. Use `host/gameecho_unrooted.py` for bounded measurements; its CLI puts the display to sleep afterward. Hardware PMU attachment was denied; DRAM throughput and workload power remain unavailable. The initial live scene was not controlled enough for calibration. See the subsequent [controlled scene study](docs/controlled-calibration.md) for the calibration method and results.

The central principle is to preserve work and dependencies, then measure the resulting CPU load, GPU load, memory traffic, frame timing, and energy. Exact equivalence to an arbitrary game is not assumed. A separate calibrated-load mode may match selected measurements on a specific device, but must not be presented as a portable game benchmark.

The [installed-game analysis](docs/apk-workload-analysis.md) combines local APK
inspection with a controlled scheduler trace. It identifies different CPU roles,
an active EGL presentation path and a 60 Hz game / 120 Hz replay display mismatch.
These findings guide new experiments; they do not establish energy equivalence.

## Initial scope

- Rooted ARM64 recording phone with working ARM PMU access; replay phone with the same SoC.
- A short, repeatable scene with known capture permissions.
- PC orchestration and analysis, with capture performed on the phone.
- A native Android replay runtime combining nominal CPU instruction work, explicit memory-loop settings, and synthetic OpenGL ES graphics work.
- Independent validation against repeated runs of the original application.

## Repository contents

| Path | Purpose |
| --- | --- |
| `docs/project-specification.md` | Problem, requirements, design, methods, and research findings |
| `docs/poc.md` | POC capabilities, boundaries, and operating instructions |
| `host/gameecho.py` | PC record/compile/replay/compare commands |
| `host/gameecho_model.py` | Bounded parameters and compatible profile generation |
| `host/gameecho_lab.py` | Agent proposals, independent-metric scoring, trial history and holdout gates |
| `host/gameecho_unrooted.py` | Non-root process CPU and surface presentation measurements |
| `host/gameecho_apk.py` | Local APK split inventory with explicit static-evidence limits |
| `native/` | PMU recorder, native replay workers, ARM64 kernels |
| `app/` | Android app, profile validation, and synthetic GPU renderer |
| `tests/` | Host compiler regression tests |
| `tools/build-poc.ps1` | Build/lint the APK and build the recorder |
| `tools/smoke-device.py` | Device checks for replay, import integrity, cancellation, and SoC rejection |
| `tools/check_artifacts.py` | Check tracked paths, blob sizes, and the changed-file payload |
| `.github/workflows/repository-check.yml` | Run artifact checks on pushes and pull requests |

## Data handling

Keep raw captures, screenshots, telemetry, binaries, generated datasets, caches, and intermediate experiments in ignored local directories such as `artifacts/` and `work/`. Commit concise findings, provenance, limitations, and small aggregate tables only. Captured game assets are not automatically redistributable and must remain local unless distribution is authorized.

Before committing, stage individual files and run:

```sh
python -m unittest discover -s tests -v
python tools/check_artifacts.py
git diff --cached --check
git diff --cached
```

Before pushing, review the staged paths and run the checker against the committed tree as well:

```sh
python tools/check_artifacts.py --commit HEAD
```

The checker requires review for any blob over 1 MiB or changed-file payload over 10 MiB. It conservatively counts the full new blob for each added or modified file, rather than just text lines. Large generated files require explicit authorization; do not bypass a failure by moving the file to another directory.

Future private web previews should use the existing Tailscale network and private HTTPS through Tailscale Serve. Public Funnel is outside the default scope.
