"""
FRONTEND CHECK RUNNER
=====================
Runs the JavaScript checks against a real, freshly started NEXUS server.

    .\\.venv\\Scripts\\python.exe tests\\run_ui_checks.py

WHY THESE LIVE OUTSIDE run_tests.py
------------------------------------
They need Node and a running HTTP server, which the offline Python suite has
no business starting. Keeping them separate means `run_tests.py` stays fast,
network-free and dependency-free, and the UI is still verifiable on demand.

WHY THEY EXIST AT ALL
---------------------
Two of these caught real bugs that a syntax check cannot:

  * the chart legend was rendering `[1,2,3]` as its label, because
    `Object.entries` yields [key, value] and the destructuring named the value
    `label`;
  * moving-average overlays were drawn at NEGATIVE y and, with
    `overflow: visible`, painted over the price axis.

Both were invisible to `node --check` and would have been visible immediately
to anyone looking at the screen. That is exactly the class of defect these
checks exist to catch without a browser.

NODE IS OPTIONAL
----------------
If Node is not installed the runner says so and exits 0. A missing optional
tool must not fail the project's test suite - it should report that it could
not check, not that something is wrong.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
CHECKS = Path(__file__).resolve().parent / "frontend"

CHECK_ORDER = ("check_boot.mjs", "check_modules.mjs", "check_static.mjs", "check_contract.mjs",
               "check_chart.mjs", "check_render.mjs", "check_voice.mjs",
               "check_command.mjs", "check_paper.mjs",
               "check_universe.mjs")


def free_port() -> int:
    """An unused high port, so a running NEXUS on 5000 is never disturbed."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_for(url: str, timeout: float = 45.0) -> bool:
    """Poll until the server answers, or give up."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3):
                return True
        except (urllib.error.URLError, socket.timeout, OSError):
            time.sleep(0.5)
    return False


def _dump(log, limit: int = 2000) -> None:
    """Print the tail of the server log, for a failure message."""
    try:
        log.flush()
        log.seek(0)
        text = log.read()
    except OSError:
        return
    if text:
        print(text[-limit:])


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass

    node = shutil.which("node")
    if not node:
        print("Node is not installed. The frontend checks cannot run.")
        print("Install Node to verify the interface, or rely on:")
        print("  .\\.venv\\Scripts\\python.exe run.py   and open the page.")
        return 0

    missing = [name for name in CHECK_ORDER if not (CHECKS / name).exists()]
    if missing:
        print(f"Missing check files: {', '.join(missing)}")
        return 1

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    print("=" * 70)
    print("  NEXUS frontend checks")
    print(f"  node     {node}")
    print(f"  server   {base}")
    print("=" * 70)

    # The server's output goes to a FILE, never to an unread PIPE.
    #
    # This is a deadlock, not a style choice. `subprocess.PIPE` with nobody calling
    # `.read()` means the OS pipe buffer fills after roughly 64 KB and the server
    # process BLOCKS on its next write - usually the Werkzeug access log line for a
    # request. The checks then sit waiting on a server that is alive, healthy and
    # completely unable to answer. It reproduced as `check_static.mjs` hanging with
    # no output while the same check passed in eleven seconds against a server
    # started from a shell.
    server_log = tempfile.NamedTemporaryFile(
        mode="w+", suffix=".log", prefix="nexus-check-server-", delete=False,
        encoding="utf-8", errors="replace",
    )
    server = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py"), "--port", str(port)],
        cwd=str(ROOT), stdout=server_log, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )

    failures = 0
    try:
        if not wait_for(f"{base}/api/health"):
            print("  Server did not become ready. Output:")
            _dump(server_log, 2000)
            return 1
        print("  Server is up.\n")

        for name in CHECK_ORDER:
            print(f">>> {name}")
            result = subprocess.run(
                [node, str(CHECKS / name), base],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            output = (result.stdout or "") + (result.stderr or "")
            tally = [line for line in output.splitlines() if "passed," in line]
            failed = [line for line in output.splitlines() if line.strip().startswith("FAIL")]
            for line in failed:
                print(f"    {line.strip()}")
            if tally:
                print(f"    {tally[-1].strip()}")
            if result.returncode != 0:
                failures += 1
                if not failed:
                    print(output[-1500:])
                print(f"    -> {name} FAILED")
            else:
                print(f"    -> {name} passed")
            print()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        # Close the log handle. Without this the temp file stays open on Windows
        # and every run leaves another one behind, since it was created for a
        # process this script does not own the lifetime of.
        try:
            server_log.close()
            Path(server_log.name).unlink(missing_ok=True)
        except OSError:
            pass

    print("=" * 70)
    if failures:
        print(f"  {failures} of {len(CHECK_ORDER)} frontend check(s) FAILED")
    else:
        print(f"  All {len(CHECK_ORDER)} frontend checks passed")
    print("=" * 70)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())