#!/usr/bin/env python3
"""Compile the app's source, without rewriting its algorithm, into a test executable."""
import argparse
import hashlib
import json
import platform
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
FILES = ["HiOS/Services/Tool.swift", "HiOS/Services/HiOS/TaskNode.swift", "HiOS/Services/HiOS/TaskGraph.swift"]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--app", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--simulator", help="Booted simulator UDID; omit for the macOS host")
    a = p.parse_args()
    out = a.out.resolve(); out.mkdir(parents=True, exist_ok=True)
    sources = {name: (a.app / name).read_bytes() for name in FILES}
    harness = (ROOT / "graph_harness.swift").read_bytes()
    source = out / "main.swift"
    # Combine is required by the app's ObservableObject state container.
    source.write_bytes(b"import Combine\n" + b"\n".join(sources.values()) + b"\n" + harness)
    executable = out / "graph-check"
    command = ["xcrun", "swiftc", "-O", "-module-cache-path", str(out / "module-cache")]
    if a.simulator:
        sdk = subprocess.check_output(["xcrun", "--sdk", "iphonesimulator", "--show-sdk-path"], text=True).strip()
        command += ["-sdk", sdk, "-target", f"{platform.machine()}-apple-ios26.0-simulator"]
    command += [str(source), "-o", str(executable)]
    subprocess.run(command, check=True)
    run = [str(executable), str(out)]
    if a.simulator:
        run = ["xcrun", "simctl", "spawn", a.simulator] + run
    subprocess.run(run, check=True)
    metadata = {"sources": {k: hashlib.sha256(v).hexdigest() for k, v in sources.items()},
                "harness_sha256": hashlib.sha256(harness).hexdigest(),
                "compile_command": command, "run_command": run,
                "xcode": subprocess.check_output(["xcodebuild", "-version"], text=True).strip()}
    (out / "provenance.json").write_text(json.dumps(metadata, indent=2) + "\n")


if __name__ == "__main__":
    main()
