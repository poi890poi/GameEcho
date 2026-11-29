# GameEcho

GameEcho is a proposed PC-assisted tool for recording an Android game's workload and generating an Android app workload that can be replayed and measured.

**Status: design only.** This repository contains the project definition and artifact controls. It does not yet contain a working recorder, workload compiler, or Android replay app. No replay accuracy or device performance has been measured.

Read [the project specification](docs/project-specification.md) for the problem, requirements, architecture, methods, validation gates, and implementation stages.

The central principle is to preserve work and dependencies, then measure the resulting CPU load, GPU load, memory traffic, frame timing, and energy. Exact equivalence to an arbitrary game is not assumed. A separate calibrated-load mode may match selected measurements on a specific device, but must not be presented as a portable game benchmark.

## Initial scope

- One Android ARM64 device and one accessible Vulkan game or sample.
- A short, repeatable scene with known capture permissions.
- PC orchestration and analysis, with capture performed on the phone.
- A native Android replay runtime combining CPU work, memory access, synchronization, and graphics work.
- Independent validation against repeated runs of the original application.

## Repository contents

| Path | Purpose |
| --- | --- |
| `docs/project-specification.md` | Problem, requirements, design, methods, and research findings |
| `tools/check_artifacts.py` | Check tracked paths, blob sizes, and the changed-file payload |
| `.github/workflows/repository-check.yml` | Run artifact checks on pushes and pull requests |

## Data handling

Keep raw captures, screenshots, telemetry, binaries, generated datasets, caches, and intermediate experiments in ignored local directories such as `artifacts/` and `work/`. Commit concise findings, provenance, limitations, and small aggregate tables only. Captured game assets are not automatically redistributable and must remain local unless distribution is authorized.

Before committing, stage individual files and run:

```sh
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
