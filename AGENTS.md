# Device testing

Wrap device test batches in `host/gameecho_device.py:test_device` (or equivalent `finally` cleanup). Stop test workloads and restore temporary settings before leaving the guard. It sends `KEYCODE_SLEEP` and verifies `mScreenState=OFF`; Home, dimming, DOZE, and timeout are insufficient. Never use a power toggle. Keep the screen off between batches. Report cleanup failure explicitly.

# Research artifacts

Raw telemetry and screenshots stay under ignored `artifacts/`. Commit only concise conclusions, provenance hashes, small aggregate tables, and source code. Inspect staged paths, blob sizes and total added data before every commit and push.
