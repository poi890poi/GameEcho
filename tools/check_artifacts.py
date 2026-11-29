"""Review staged files, or a commit, without reading raw artifacts into output."""

import argparse
import subprocess
import sys
from pathlib import PurePosixPath


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", help="Check this commit instead of the index")
    args = parser.parse_args()
    entries = []
    if args.commit:
        revision = git("rev-parse", "--verify", args.commit + "^{commit}").decode().strip()
        for record in git("ls-tree", "-r", "-z", revision).split(b"\0"):
            if record:
                meta, path = record.split(b"\t", 1)
                mode, kind, oid = meta.split()
                entries.append((path.decode("utf-8"), oid.decode(), kind == b"blob"))
        changed = git("diff-tree", "--root", "-m", "--first-parent", "--no-commit-id", "--name-only", "-r", "-z", "--diff-filter=AMCR", revision)
    else:
        for record in git("ls-files", "--stage", "-z").split(b"\0"):
            if record:
                meta, path = record.split(b"\t", 1)
                mode, oid, stage = meta.split()
                if stage != b"0":
                    raise RuntimeError("Resolve index conflicts before artifact review")
                entries.append((path.decode("utf-8"), oid.decode(), mode != b"160000"))
        changed = git("diff", "--cached", "--name-only", "-z", "--diff-filter=AMCR")
    changed_paths = {p.decode("utf-8") for p in changed.split(b"\0") if p}
    blocked_dirs = {"artifacts", "work", "captures", "datasets", "telemetry", "screenshots", "node_modules", ".venv", "__pycache__", ".gradle", ".cxx"}
    blocked_suffixes = {".perfetto-trace", ".pftrace", ".gfxr", ".hprof", ".trace", ".etl", ".npy", ".npz", ".pt", ".pth", ".onnx", ".apk", ".aab", ".zip", ".7z", ".jks", ".keystore", ".pem", ".key", ".dpapi"}
    failures = []
    total = 0
    payload = 0
    for path, oid, is_blob in entries:
        name = PurePosixPath(path)
        if not is_blob:
            failures.append(f"Explicit dependency review required: {path}")
            continue
        size = int(git("cat-file", "-s", oid))
        total += size
        if path in changed_paths:
            payload += size
        print(f"{size:>9} bytes  {path}")
        if size > 1024 * 1024:
            failures.append(f"Blob exceeds 1 MiB; explicit review required: {path}")
        if (blocked_dirs.intersection(name.parts) or name.suffix.lower() in blocked_suffixes
                or name.name.startswith("perf.data") or name.name.endswith(".perf.data")
                or name.name.endswith((".context.json", ".study.json", ".observation.json", ".model.json"))
                or (name.name.startswith(".env") and name.name != ".env.example")
                or name.name == "local.properties" or path.startswith("results/raw/")):
            failures.append(f"Generated/private artifact must not be tracked without explicit review: {path}")
    print(f"Tracked blobs: {total} bytes; changed-file payload: {payload} bytes")
    if payload > 10 * 1024 * 1024:
        failures.append("Changed-file payload exceeds 10 MiB; explicit review required")
    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
