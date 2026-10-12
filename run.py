"""
NEXUS ENTRYPOINT
================
Starts the web application on one process, one port.

    .\\.venv\\Scripts\\python.exe run.py
    .\\.venv\\Scripts\\python.exe run.py --port 8080
    .\\.venv\\Scripts\\python.exe run.py --host 127.0.0.1 --port 8000 --debug

HARDWARE NOTES (i3-6006U, 2 cores, 4 GB)
-----------------------------------------
The reloader is switched OFF deliberately. Werkzeug's reloader starts a second
interpreter to watch for file changes, which on two physical cores roughly
doubles baseline memory for a development convenience this app does not need -
NEXUS has no server-side code to hot-reload during analysis work, and the
frontend can be refreshed in the browser.

Binding defaults to 127.0.0.1, not 0.0.0.0. This is a single-user research tool
holding a user's watchlist and portfolio on their own machine; exposing it on
the local network would be an unrequested and unwelcome risk. `--host` exists
for anyone who genuinely needs it, and says so.

Threading is left ON so a slow two-second analysis does not freeze the whole
interface. The cache is lock-protected for exactly this reason.
"""

from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import config as cfg  # noqa: E402

BANNER = r"""
  ___  _   _ ____
 |   \| | | |  _ \  Neural EXploration &
 |  _` | |_| | | | | Unified Securities
 |_| |_|  _  | |_| | Intelligence System
         \_/ \___/     research platform
"""


def _free_port_in_use(host: str, port: int) -> bool:
    """Best-effort check, so a port clash is explained rather than a raw traceback."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.4)
        return probe.connect_ex((host, port)) == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nexus", description="Start the NEXUS market analysis platform."
    )
    parser.add_argument("--host", default="127.0.0.1",
                        help="Interface to bind. Default 127.0.0.1 (this machine only).")
    parser.add_argument("--port", type=int, default=5000, help="Port. Default 5000.")
    parser.add_argument("--debug", action="store_true",
                        help="Flask debug mode. Off by default: heavier, and shows tracebacks.")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass

    if not (Path(_ROOT) / "ui" / "index.html").exists():
        print("  WARNING: no frontend found at ui/index.html.")
        print("           The JSON API will still work; the interface will not load.")

    from web import create_app

    app = create_app(debug=args.debug)

    print(BANNER)
    print(f"  Provider      {cfg.DEFAULT_PROVIDER}")
    print(f"  Offline mode  {'ON' if cfg.OFFLINE_MODE else 'off'}")
    print(f"  Data          {cfg.DATA_DIR}")
    print(f"  Cache         {cfg.CACHE_DIR}")
    print()
    print(f"  NEXUS is starting on  http://{args.host}:{args.port}")
    if args.host not in ("127.0.0.1", "localhost"):
        print()
        print("  NOTE: you have bound NEXUS beyond this machine. Anyone who can reach")
        print("        that address can query it. There is no authentication.")
    print()
    print("  Press Ctrl+C to stop.")
    print()

    if _free_port_in_use(args.host, args.port):
        print(f"  WARNING: something is already listening on {args.host}:{args.port}.")
        print("           Use --port to pick another.\n")

    try:
        # use_reloader=False is the important flag here - see the module docstring.
        app.run(host=args.host, port=args.port, debug=args.debug,
                use_reloader=False, threaded=True)
    except KeyboardInterrupt:
        print("\n  NEXUS stopped.")
    except OSError as exc:
        print(f"\n  Could not start: {exc}")
        print("  Try a different port with --port.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())