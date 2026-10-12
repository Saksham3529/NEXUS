"""
TEST RUNNER
===========
Runs every `tests/test_*.py` file and reports one combined verdict.

WHY THIS FILE EXISTS
--------------------
Running a test directly used to fail:

    > python tests\\test_backtest.py
    ModuleNotFoundError: No module named 'engine'

Python puts the *script's* directory on `sys.path`, so `tests/` became the
import root and the project root - where `engine/` and `data/` live - was
invisible. The tests themselves were fine; the invocation was wrong.

Rather than scatter `sys.path` hacks across every test file, this runner sets
the environment once, correctly, for all of them.

    > python run_tests.py            # everything
    > python run_tests.py backtest   # only files matching "backtest"

EACH TEST FILE RUNS IN ITS OWN SUBPROCESS
-----------------------------------------
Deliberate. The test suite monkeypatches module attributes to isolate cost
rates, and a shared interpreter would let that state leak between files. A
crash in one file also must not hide the results of the others - which
matters here, because a single failing test should never look like a total
collapse of the suite.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TESTS_DIR = ROOT / "tests"

# Fail loudly rather than printing mojibake. The tests print box-drawing
# characters and rupee amounts; the Windows console defaults to a codepage that
# cannot represent them.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass


def find_tests(pattern: str | None) -> list[Path]:
    """Return test files, optionally filtered by a case-insensitive substring."""
    if not TESTS_DIR.is_dir():
        raise SystemExit(f"No tests directory at {TESTS_DIR}")
    files = sorted(TESTS_DIR.glob("test_*.py"))
    if pattern:
        needle = pattern.lower()
        files = [f for f in files if needle in f.name.lower()]
    return files


def run_one(path: Path) -> tuple[bool, float, str]:
    """
    Execute a single test file in an isolated interpreter.

    Returns (passed, seconds, tail_of_output).
    """
    env = os.environ.copy()
    # Belt and braces: the parent already inserts ROOT into sys.path, but the
    # subprocess needs its own PYTHONPATH to resolve `engine` and `data`.
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    env["PYTHONIOENCODING"] = "utf-8"

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, str(path)],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        ok = proc.returncode == 0
    except subprocess.TimeoutExpired:
        output = "TIMEOUT: exceeded 300s. Something is hanging - investigate before assuming the test is merely slow."
        ok = False
    except OSError as exc:
        output = f"COULD NOT LAUNCH: {exc}"
        ok = False

    return ok, time.perf_counter() - started, output.strip()


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    pattern = args[0] if args else None
    verbose = "-v" in sys.argv[1:] or "--verbose" in sys.argv[1:]

    files = find_tests(pattern)
    if not files:
        target = f" matching {pattern!r}" if pattern else ""
        print(f"No test files{target} in {TESTS_DIR}")
        return 1

    print("=" * 68)
    print("  NEXUS test suite")
    print(f"  python  {sys.version.split()[0]}")
    print(f"  root    {ROOT}")
    print(f"  files   {len(files)}")
    print("=" * 68)

    results: list[tuple[Path, bool, float]] = []
    for path in files:
        print(f"\n>>> {path.name}")
        ok, seconds, output = run_one(path)
        results.append((path, ok, seconds))

        if verbose or not ok:
            print(output)

        # Surface the suite's own tally line without reprinting everything.
        tally = [ln for ln in output.splitlines() if "passed," in ln and "failed" in ln]
        status = "PASS" if ok else "FAIL"
        note = f"   [{tally[-1].strip()}]" if tally else ""
        print(f"    {status}  {seconds:.2f}s{note}")

    failed = [r for r in results if not r[1]]
    total_time = sum(r[2] for r in results)

    print("\n" + "=" * 68)
    if not failed:
        print(f"  ALL {len(results)} TEST FILES PASSED   ({total_time:.2f}s)")
        print("=" * 68)
        return 0

    print(f"  {len(results) - len(failed)}/{len(results)} TEST FILES PASSED   ({total_time:.2f}s)")
    print("")
    for path, _, _ in failed:
        print(f"  FAILED  {path.name}")
    print("")
    print("  Re-run one file in isolation with its full output:")
    for path, _, _ in failed:
        print(f"    python {path.relative_to(ROOT)}")
    print("=" * 68)
    return 1


if __name__ == "__main__":
    sys.exit(main())