"""
LOCAL PERSISTENCE for the stock universe.

One JSON file, written atomically, with the same guarantees `store/state.py` gives
the watchlist and the paper account: a temp file, a flush, then an `os.replace`, so
a crash mid-write cannot leave a half-written master behind.

The previous master is only ever replaced AFTER a full validation pass. A failed
refresh leaves the file untouched, so the stock directory keeps working with the
last known-good universe - which is the property that makes offline search possible
at all.

SIZE
----
Around 7,700 listings of ~10 short fields is roughly 2 MB on disk and rather less
in memory as a Python object graph. That is not large, and it is the reason this is
a plain file rather than a database: no extra dependency, no server process, and
nothing to install on the 4 GB machine.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import config as cfg
from data.universe.model import Universe, UniverseError

#: Bumped when the on-disk shape changes. `Universe.from_dict` refuses a file
#: written by a different version instead of misreading it.
UNIVERSE_FILE = "stock_universe.json"

#: Refuse to load anything implausible rather than binding half a million rows.
#: The real NSE + BSE master is around 7,700 listings; the ceiling leaves generous
#: room for growth while still catching a truncated or HTML-parsed file.
MAX_LISTINGS = 200_000
#: Below this, the file is not a security master. 500 is well under the real
#: count, so a partial or wrong-format file is rejected at load rather than being
#: served as a universe of nine companies.
MIN_LISTINGS = 500

_lock = threading.RLock()
_cached: Optional[Universe] = None
_cache_path: Optional[Path] = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def universe_path(directory: Optional[Path] = None) -> Path:
    return Path(directory or cfg.DATA_DIR) / UNIVERSE_FILE


def is_loaded(universe: Optional[Universe] = None) -> bool:
    return (universe or _cached) is not None


def load(directory: Optional[Path] = None, *, use_cache: bool = True) -> Optional[Universe]:
    """
    The saved universe, or None if there is not a usable one.

    None is a normal, expected state on a first run and after a deliberately
    deleted file. Callers must treat "no universe" as "search falls back to the
    shipped symbol list", never as an error.
    """
    global _cached, _cache_path
    path = universe_path(directory)
    with _lock:
        if use_cache and _cached is not None and _cache_path == path:
            return _cached

        if not path.exists():
            _cached, _cache_path = None, path
            return None

        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            _cached, _cache_path = None, path
            raise UniverseError(
                f"The saved stock universe at {path.name} could not be read: {exc}.",
                hint="Delete the file and refresh the universe, or import a "
                     "security master. Until then, search falls back to the "
                     "shipped symbol list.") from exc

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            _cached, _cache_path = None, path
            raise UniverseError(
                f"{path.name} is not valid JSON ({exc.msg}, line {exc.lineno}).",
                hint="It has been left in place rather than deleted. Move it aside "
                     "and refresh the universe to rebuild it.") from exc

        universe = Universe.from_dict(payload)
        if len(universe) < MIN_LISTINGS:
            _cached, _cache_path = None, path
            raise UniverseError(
                f"{path.name} holds only {len(universe)} listings, which is far too "
                f"few to be a security master.",
                hint=f"A real NSE + BSE master has thousands. This file is treated "
                     f"as unusable rather than served as the whole universe.")
        if len(universe) > MAX_LISTINGS:
            _cached, _cache_path = None, path
            raise UniverseError(
                f"{path.name} holds {len(universe)} listings, above the "
                f"{MAX_LISTINGS} ceiling NEXUS will load.",
                hint="The file is probably not an equity security master.")
        _cached, _cache_path = universe, path
        return universe


def save(universe: Universe, directory: Optional[Path] = None) -> Path:
    """
    Write the universe atomically.

    Only called after a validated import. The temp file is in the same directory so
    `os.replace` is a rename on the same volume rather than a copy, which is what
    makes it atomic on Windows too.
    """
    path = universe_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    payload = json.dumps(universe.as_dict(), ensure_ascii=False, separators=(",", ":"))
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)

    global _cached, _cache_path
    with _lock:
        _cached, _cache_path = universe, path
    return path


def forget(directory: Optional[Path] = None) -> None:
    """Drop the in-memory copy. The file, if any, stays where it is."""
    global _cached, _cache_path
    with _lock:
        _cached, _cache_path = None, universe_path(directory)


def stats(universe: Optional[Universe]) -> dict:
    """What the UI needs about the saved universe. Never guesses."""
    path = universe_path()
    present = path.exists()
    if universe is None:
        return {
            "loaded": False,
            "file": path.name,
            "file_present": present,
            "listings": 0,
            "securities": 0,
            "last_refresh": "",
            "last_attempt": "",
            "last_error": "",
            "stale": present,
            "size_bytes": path.stat().st_size if present else 0,
            "note": ("A universe file exists but could not be loaded. Search is "
                     "using the shipped symbol list until it is refreshed."
                     if present else
                     "No stock universe has been imported yet. Search is using the "
                     "shipped symbol list until one is."),
        }
    stale_days = age_in_days(universe.last_refresh)
    return {
        "loaded": True,
        "file": path.name,
        "file_present": present,
        "listings": len(universe),
        "securities": universe.securities,
        "last_refresh": universe.last_refresh,
        "last_attempt": universe.last_attempt,
        "last_error": universe.last_error,
        "stale": stale_days > cfg.UNIVERSE_STALE_DAYS,
        "age_days": stale_days,
        "size_bytes": path.stat().st_size if present else 0,
        "source_files": dict(universe.source_files),
        "source_dates": dict(universe.source_dates),
        "note": (f"Security masters are older than {cfg.UNIVERSE_STALE_DAYS} days. "
                 f"Refresh before relying on the listing details."
                 if stale_days > cfg.UNIVERSE_STALE_DAYS else ""),
    }


def age_in_days(timestamp: str) -> Optional[int]:
    """Whole days since an ISO timestamp, or None if it cannot be read."""
    if not timestamp:
        return None
    try:
        stamp = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - stamp
    return max(0, delta.days)