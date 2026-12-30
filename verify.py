"""Verify the frozen ten-window research bundle offline. Requires Python 3.10+ only."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FREEZE = "c91168d5e039cf01f6f77fe4bead53f95a3e035d1cc2b1a9bdf6452bb03599f6"
WINDOWS = [f"w{i:02d}" for i in range(1, 11)]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checksum(name):
    file = ROOT / name
    require(not Path(name).is_absolute() and ".." not in Path(name).parts, f"Unsafe path {name}")
    require(
        file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(ROOT),
        f"Missing or invalid file {name}",
    )
    return hashlib.sha256(file.read_bytes()).hexdigest()


def verify_evidence():
    require(checksum("checks/frozen.json") == FREEZE, "The frozen inventory changed")
    frozen = json.loads((ROOT / "checks/frozen.json").read_bytes())
    require(frozen["windows"] == WINDOWS, "Unexpected window list")
    files = frozen["sha256"]
    for name, value in files.items():
        require(checksum(name) == value, f"Changed frozen file {name}")
    for directory in ("raw", "data"):
        listed = {n for n in files if n.startswith(directory + "/")}
        actual = {
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / directory).rglob("*")
            if p.is_file() and not p.name.startswith(".")
        }
        require(listed == actual, f"Unexpected contents of {directory}")
    print(
        f"Frozen inputs verified. {len(files)} files through {frozen['last_observation_utc']}.",
        flush=True,
    )
    return files


def verify_manifest(files):
    seen = set()
    for line in (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        value, name = line.split("  ", 1)
        require(name not in seen and checksum(name) == value, f"Manifest mismatch for {name}")
        seen.add(name)
    required = set(files) | {
        "LICENSE",
        "NOTICE",
        ".gitattributes",
        ".gitignore",
        "verify.py",
        "checks/frozen.json",
        "output/pdf/unborrow-dealer-economics.pdf",
        "charts/dealer_margin.png",
        "charts/route_cost.png",
        "REPORT.md",
        "METHOD.md",
        "README.md",
    }
    require(required <= seen, "Incomplete manifest")
    print(f"Package verified. {len(seen)} SHA-256 digests match.", flush=True)


def run(script):
    # Ignore inherited interpreter options, keep assertions on and use only the standard library.
    return subprocess.run(
        [sys.executable, "-E", "-B", "-S", f"src/{script}.py"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    ).stdout


def main():
    require(sys.version_info >= (3, 10), "Use Python 3.10 or later")
    verify_manifest(verify_evidence())
    for test in ("test_model", "test_axis"):
        run(test)
    log = run("check").replace(b"\r\n", b"\n")
    require(log == (ROOT / "checks/replay.json").read_bytes(), "Replay log differs")
    result = json.loads(log)
    require(
        result["windows"] == 10
        and result["nominal_comparisons"] == 60
        and result["axis"]["windows"] == WINDOWS[5:]
        and result["axis"]["matched"] == 30,
        "Unexpected sample coverage",
    )
    print(
        f"Offline replay passed. All {len(result['counts'])} CSVs match byte for byte. 10 windows, 60 nominal comparisons, 30 AXIS pairs."
    )
    print(
        "Verification covers saved observations and calculations only. Execution and demand remain unknown."
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, KeyError) as exc:
        sys.exit(f"Verification failed. {exc}")
