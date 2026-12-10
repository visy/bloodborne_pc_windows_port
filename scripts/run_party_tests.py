#!/usr/bin/env python3
"""Build and run the party unit tests (no game files needed).

  python scripts/run_party_tests.py [--build out/gpu] [--jobs 4]

Takes every party-*-test, coop-*-test and game-admit-test target the build directory knows. Tests that read tables made
from your own game files are skipped unless --with-game-data is given (then run it from a folder that has
user/party_tables.txt). --all takes every *-test target instead (the pytest guard tests/test_native_tests.py runs the built ones).
Exit code 0 only when everything built and passed.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

NEEDS_GAME_DATA = {"party-desync-test"}
NEEDS_ARGS = {"ipmask-test", "savecommit-test"}  # driven by their own pytest modules
ALL_RE = re.compile(r"^([a-z0-9-]+-test)\.exe:", re.MULTILINE)
TARGET_RE = re.compile(r"^((?:party|coop|game-admit)[a-z0-9-]*-test)(?:\.exe)?:", re.MULTILINE)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--build", type=Path, default=Path("out/gpu"))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--all", action="store_true", help="every *-test target, not only the party ones")
    ap.add_argument("--with-game-data", action="store_true")
    args = ap.parse_args(argv)
    build = args.build.resolve()

    # The target list is only current after ninja re-ran CMake (`-t targets` alone reads the old file).
    if subprocess.run(["ninja", "-C", str(build), "build.ninja"]).returncode:
        return 2
    listing = subprocess.run(["ninja", "-C", str(build), "-t", "targets", "all"], capture_output=True, text=True,
                             check=True).stdout
    names = sorted(set((ALL_RE if args.all else TARGET_RE).findall(listing)) - NEEDS_ARGS)
    if not names:
        print(f"no party test targets in {build}: configure it first")
        return 2
    if not args.with_game_data:
        skipped = [n for n in names if n in NEEDS_GAME_DATA]
        names = [n for n in names if n not in NEEDS_GAME_DATA]
        if skipped:
            print("skipped (needs game data): " + " ".join(skipped))
    if subprocess.run(["ninja", "-C", str(build), "-j", str(args.jobs), *names]).returncode:
        print("build failed")
        return 1

    failed = []
    for name in names:
        exe = build / (name + (".exe" if sys.platform == "win32" else ""))
        if not exe.exists() and (build.parent / exe.name).exists():
            exe = build.parent / exe.name  # a few tests link into out/, not out/gpu
        try:
            run = subprocess.run([str(exe)], capture_output=True, timeout=300)
            ok, output = run.returncode == 0, run.stdout + run.stderr
        except subprocess.TimeoutExpired:
            ok, output = False, b"timed out after 300 s"
        print(f"{name}: {'ok' if ok else 'FAILED'}", flush=True)
        if not ok:
            failed.append(name)
            print(output.decode("utf-8", "replace")[-3000:])
    print(f"{len(names) - len(failed)} of {len(names)} tests passed" +
          (": failed " + " ".join(failed) if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
