# Hardware and game context guide

GameEcho 0.2 adds a human-guided context workflow for information that PMU counts cannot supply. It covers 24 fields: CPU architecture/core groups/features, memory hierarchy and DRAM, GPU specifications/driver, game engine/build, render engine/API/pipeline/settings, gameplay conditions, thread roles, and measurement methods.

This is a new metadata and review feature. It does not change CPU kernels, memory fractions, GPU budgets, timing, or automatic affinity. Existing profiles without context still work. Supplied facts, device observations, and explicit assumptions remain separate. Context completeness is not workload fidelity.

## 1. Start with the phone's observations

```sh
python host/gameecho.py context init --serial PHONE_SERIAL --package com.example.game --output artifacts/game.context.json
```

Use `--adb /path/to/adb` when needed. Omit `--serial` for offline preparation. Existing files are not overwritten; use `guide` or `set` to update them.

Discovery only reads device properties, CPU present/online IDs, CPU frequency-policy membership and maximum frequency, exposed cache attributes, and OS-visible memory. It does not use root, alter settings, inspect game assets, or guess an engine. Missing kernel attributes remain unavailable. Detected SoC can satisfy the identity information check without being copied into a human claim.

The observation set does not prove a complete hardware specification:

- `arm64-v8a` is an ABI, not the exact Arm ISA revision or core microarchitecture.
- A frequency policy groups CPUs that share frequency control; it does not prove their core design or cache topology.
- OS `MemTotal` is not installed RAM, channel width, memory speed, or measured bandwidth.
- Unsupported or unexposed cache attributes are unknown, not zero-size caches.

## 2. Fill the critical information

```sh
python host/gameecho.py context guide artifacts/game.context.json
```

The guide explains each field and asks the critical questions first. Use `--all` to include optional details. At each field:

| Input | Effect |
| --- | --- |
| Enter | Keep the current value |
| `?` | Show format guidance and an illustrative example |
| `wizard` | Ask individual questions for CPU groups, cache levels, DRAM, resolution, or thread roles |
| `unknown` | Clear the value and mark it unknown |
| `quit` | Save progress and stop |
| A value or JSON | Supply a text/number or structured value directly |

Each accepted field is saved immediately. EOF or Ctrl+C preserves completed fields. Structured wizard entries use explicit units: CPU clock MHz, caches KiB, line size bytes, installed DRAM GiB, data rate MT/s, render pixels, and frame cap frames/s. CPU lists accept ranges such as `0-3,6,7`. Unknown values are allowed inside structured entries and continue to appear as review gaps.

Every supplied value requires a basis and source/explanation:

| Basis | Meaning |
| --- | --- |
| `documented` | A specification, engine/build document, or other cited document states it |
| `measured` | The operator has a measurement and identifies its method/artifact |
| `reported` | A developer/operator or other named source reports it |
| `assumed` | A hypothesis for an experiment, with a rationale |
| `unknown` | No value supplied; represented by JSON null |

These labels record the operator's evidence claim; GameEcho does not independently authenticate the source or measurement. Do not mark an inferred engine, microarchitecture, or memory configuration as measured.

## What to supply and why

| Group | Useful information | Why it matters |
| --- | --- | --- |
| CPU | ISA revision, each core group's CPU IDs and microarchitecture, clock limits, relevant SIMD/FP features | The same instruction count can exercise different execution units and core classes |
| Memory hierarchy | L1I/L1D/L2/L3/system cache sizes, line size, sharing CPUs; LPDDR type, capacity, channels, total data-bus width, MT/s | Defines meaningful working-set/locality experiments; does not directly reveal traffic |
| GPU | Exact model/architecture, shader/core configuration where known, clock limits, driver build | Helps interpret GPU measurements and identify limits of the synthetic renderer |
| Game | Package, game/content build, engine and version | Makes recordings attributable to a specific workload implementation |
| Rendering | Active API, render engine/pipeline, internal resolution, frame cap, dynamic resolution/upscaling, quality overrides | Distinguishes actual session configuration from device capabilities |
| Scene and conditions | Repeatable actions/checkpoint, seed, starting temperature, charging, brightness, refresh rate, game mode, network/background activity | Makes comparisons repeatable and exposes energy confounders |
| Thread roles | Exact thread names plus known roles and evidence | Adds human-readable worker annotations without inventing dependencies or rescheduling work |
| Measurement | PMU definitions/access/scope and power instrument/boundary | Prevents incompatible counters or power boundaries being treated as equivalent |

Engine name and rendering pipeline are separate fields. For example, knowing the engine does not establish whether this build uses forward/deferred rendering, which graphics API is active, or how its worker pool behaves.

To update one field without the interactive guide:

```sh
python host/gameecho.py context set artifacts/game.context.json --field game.engine --value Unity --basis reported --source "Game developer build information"
python host/gameecho.py context set artifacts/game.context.json --field render.api --value Vulkan --basis measured --source "Graphics capture from this game build"
```

These commands illustrate the format, not facts about a particular game. Text fields accept plain text; structured fields accept JSON. Use `unknown` with `--basis unknown` to clear a field. Copy the complete context file to retain an earlier experimental condition before editing it.

## 3. Review gaps, conflicts, and experiment suggestions

```sh
python host/gameecho.py context review artifacts/game.context.json --output artifacts/context-review.md
```

The review lists critical unknowns, assumptions, supplied information with sources, detected observations, and suggested experiments. It checks units/ranges, CPU-list overlap, IDs absent from the observed phone, SoC disagreement, and ABI-only architecture descriptions. The schema does not prove that every cache level or specification detail has been enumerated correctly.

Suggested memory sweeps use the declared cache sizes and the POC's 1/2/4/8/16 MiB working-set choices. They are not automatically applied. A game reported as Vulkan produces a warning because the POC GPU generator uses synthetic OpenGL ES. Thread-role entries annotate exact matching names; they do not establish task dependencies, wakeups, or affinity.

`context review --strict` returns failure when critical information remains missing/assumed or identity conflicts exist. This optional gate checks information completeness only. It does not certify accuracy or restrict normal exploratory work.

## 4. Bind the context to the recording and profile

```sh
python host/gameecho.py record --serial RECORDING_SERIAL --package com.example.game --recorder build/recorder/gameecho-record --seconds 10 --context artifacts/game.context.json --output artifacts/original.jsonl
python host/gameecho.py compile artifacts/original.jsonl --output artifacts/profile.json
```

Recording embeds the complete context document, its semantic SHA-256, and review in the capture. Compilation preserves that context and checks it against recording SoC/package metadata. A conflicting identity is rejected. Providing a different external context for a recording that already embeds one is also rejected; an edited file cannot silently replace recording provenance.

For an older capture with no embedded context:

```sh
python host/gameecho.py compile artifacts/original.jsonl --context artifacts/game.context.json --output artifacts/profile.json
```

Add `--require-context` to compilation when critical non-assumed context is an explicit requirement. Without it, missing information remains visible and does not block exploratory replay. Context does not override `--memory-percent`, `--working-set-mib`, `--gpu-mode`, or `--pin-recorded-cpu`.

The Android app shows the engine/API and number of critical gaps after import. **Hardware & game context** opens the supplied information, its basis and source, and a summary of detected device attributes. Exported run results retain the full document, review, observations, and context hash. The whole profile still has its separate exact-byte hash.

The context hash normalizes equivalent integer numeric representations such as `60.0` and `60`, since Android JSON serialization may change that representation. It does not imply a signed or externally verified statement.

## Data and validation

Store per-game/device context and generated reviews in ignored `artifacts/`. Files ending `.context.json` are also ignored. Real phone observations and human notes are not automatically published. Source code, concise aggregate findings, and this guide belong in Git.

Verified on 29 November 2026: 25 host tests passed, Android build/lint passed (0 errors, 19 existing warnings), read-only S20 FE discovery returned 110 observations, and an attached synthetic-test context survived Android replay/export with its values, assumptions, sources, and semantic hash intact. The on-phone context dialog was opened and visually checked. Rooted gameplay fidelity remains unvalidated.

## Design references

- [Linux CPU/cache ABI](https://github.com/torvalds/linux/blob/master/Documentation/ABI/testing/sysfs-devices-system-cpu) defines exposed cache attributes and sharing information. The probe preserves these observations rather than inventing missing specs.
- [Linux CPUFreq documentation](https://docs.kernel.org/admin-guide/pm/cpufreq.html) distinguishes frequency policies and related CPUs. Those groups are not silently relabeled as microarchitectural clusters.
- [Arm devlib platform model](https://devlib.readthedocs.io/en/latest/platform.html) combines supplied platform descriptions with discovery. GameEcho adopts that separation but leaves uncertain microarchitecture/engine details explicitly unknown instead of inferring them. No devlib code or dependency is copied.
