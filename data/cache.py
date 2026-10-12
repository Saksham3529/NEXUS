"""
CACHE
=====
A small, dependency-free, disk-backed TTL cache.

WHY THIS IS SOAKING UP A MODULE OF ITS OWN
------------------------------------------
Three separate pressures, all of which bite on this machine:

1.  API limits. Free market-data endpoints throttle aggressively. Refetching a
    daily bar chart on every page view gets a user rate-limited within minutes,
    and rate limits are per-IP, so the failure looks like "NEXUS is broken".

2.  RAM. 4 GB total, usually under 0.5 GB free. Holding a year of hourly bars
    for twenty symbols in memory is not a large number in absolute terms, but it
    is a large number here, and it competes with the browser and the editor.
    On disk costs nothing while idle.

3.  Latency. A cached daily chart returns in single-digit milliseconds. A live
    fetch takes one to two seconds. On an i3-6006U that difference is the gap
    between an app that feels instant and one that feels broken.

HONESTY OVER FRESHNESS
----------------------
When an entry is older than its TTL it is returned only if `allow_stale=True`,
and it comes back with `is_stale=True` so the UI can label it. Serving a stale
price silently marked as live would be worse than being slow. Where a value
could be genuinely misleading - a price - the caller decides; where it cannot
move intraday - a fundamental figure - a long TTL is just correct.

Storage is one JSON file per entry under `cache/`. No database: these are small
isolated blobs, and SQLite would add a dependency and a file-lock model to solve
a problem this does not have.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from config import CACHE_DIR, CACHE_MAX_AGE_DAYS


# How an OHLCV frame is stored: {"index": [...], "columns": {"open": [...]}}.
# A column-per-key layout rather than row records, because a 2000-row daily
# frame is then 2 arrays per column instead of 2000 tiny objects. On a 4 GB
# machine the difference between parsing 2000 dicts and 5 lists is real.
_FRAME_FORMAT = 1


class Cache:
    """
    TTL cache with a disk backing.

    Thread-safe, via one lock. The web layer serves requests on threads so that
    a slow two-second analysis does not freeze the whole interface, and without
    a lock two threads clearing entries concurrently would race - the `dict`
    operations are individually atomic under the GIL, but the read-modify-write
    in `set` is not, and `prune` unlinks files another thread may be reading.

    One lock is used rather than per-operation locking because every operation
    here is sub-millisecond: contention is a non-issue, and correctness is not
    worth optimising away.
    """

    def __init__(self, directory: Path | str = CACHE_DIR, enabled: bool = True):
        self.directory = Path(directory)
        self.enabled = enabled
        self._memo: dict[str, tuple[float, Any]] = {}   # in-process hot cache
        self._lock = threading.Lock()
        if self.enabled:
            self.directory.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Keys
    # ------------------------------------------------------------------
    @staticmethod
    def make_key(namespace: str, **parts: Any) -> str:
        """
        Build a stable, filesystem-safe key.

        Values are stringified and non-alphanumerics collapsed to "_", so
        "^NSEI" and "1d" cannot produce a path separator or a colon. Long keys
        are hashed rather than truncated, because a truncated key can collide
        two genuinely different requests and silently serve the wrong data -
        the one failure a cache must never cause.
        """
        import hashlib
        import re as _re

        raw = namespace
        for key in sorted(parts):
            raw += f"|{key}={parts[key]}"
        cleaned = _re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_")
        if len(cleaned) <= 80:
            return cleaned
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
        return f"{cleaned[:60]}_{digest}"

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    # ------------------------------------------------------------------
    # Primitives
    # ------------------------------------------------------------------
    def get(self, key: str, ttl: float, *, allow_stale: bool = False) -> tuple[Any, float, bool]:
        """
        Fetch an entry.

        Returns:
            (value, age_seconds, is_stale)

            On a miss, value is None and age is inf. When `allow_stale` is set
            an expired entry is still returned, with is_stale=True, so a caller
            can show the user "last updated 4 hours ago" instead of nothing.
        """
        if not self.enabled:
            return None, float("inf"), False

        with self._lock:
            entry = self._memo.get(key)
            if entry is None:
                entry = self._read_disk(key)
                if entry is None:
                    return None, float("inf"), False
                self._memo[key] = entry

        stored_at, value = entry
        age = max(0.0, time.time() - stored_at)

        if age <= ttl:
            return value, age, False
        if allow_stale:
            return value, age, True
        return None, age, False

    def set(self, key: str, value: Any) -> None:
        """Store an entry. Never raises - a cache that cannot write is a cache
        that has been switched off, not a reason to fail the request."""
        if not self.enabled:
            return
        stored_at = time.time()
        with self._lock:
            self._memo[key] = (stored_at, value)
        try:
            self._write_disk(key, stored_at, value)
        except (OSError, TypeError, ValueError):
            # An unserialisable value must not propagate. Losing a cache entry
            # costs a slower request; raising costs the user their analysis.
            pass

    def delete(self, key: str) -> None:
        with self._lock:
            self._memo.pop(key, None)
        try:
            self._path(key).unlink(missing_ok=True)
        except OSError:
            pass

    def clear(self) -> int:
        """Remove everything. Returns the number of files deleted."""
        removed = 0
        with self._lock:
            for path in self.directory.glob("*.json"):
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
            self._memo.clear()
        return removed

    # ------------------------------------------------------------------
    # Typed helpers - these are what callers should use
    # ------------------------------------------------------------------
    def get_frame(self, key: str, ttl: float, *, allow_stale: bool = False) -> tuple[Optional[pd.DataFrame], float, bool]:
        """Cached OHLCV frame, or (None, inf, False) on a miss."""
        value, age, stale = self.get(key, ttl, allow_stale=allow_stale)
        if value is None:
            return None, age, stale
        try:
            return _decode_frame(value), age, stale
        except (KeyError, TypeError, ValueError):
            # Corrupt or format-shifted entry. Drop it and treat as a miss.
            self.delete(key)
            return None, float("inf"), False

    def set_frame(self, key: str, frame: pd.DataFrame) -> None:
        """Cache an OHLCV frame, copying only what NEXUS actually uses."""
        if frame is None or frame.empty:
            return
        wanted = [c for c in ("open", "high", "low", "close", "volume") if c in frame.columns]
        self.set(key, {
            "_format": _FRAME_FORMAT,
            "index": [str(ts) for ts in frame.index],
            "columns": {c: [None if pd.isna(v) else float(v) for v in frame[c].to_numpy()] for c in wanted},
        })

    def get_json(self, key: str, ttl: float, *, allow_stale: bool = False) -> tuple[Any, float, bool]:
        """Cached plain-Python object (a Quote, Fundamentals, ...)."""
        return self.get(key, ttl, allow_stale=allow_stale)

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------
    def prune(self, max_age_days: int = CACHE_MAX_AGE_DAYS) -> int:
        """
        Delete entries older than `max_age_days`.

        Called at startup. Without it `cache/` grows forever on a machine
        nobody is going to remember to clean, and a stale directory is one more
        reason a free laptop eventually feels slow.
        """
        cutoff = time.time() - max_age_days * 86_400
        removed = 0
        for path in self.directory.glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                pass
        # The in-process memo is only milliseconds old, so it needs no pruning.
        return removed

    def stats(self) -> dict:
        """Size and entry count, for the Settings screen and for debugging."""
        files = list(self.directory.glob("*.json")) if self.directory.exists() else []
        return {
            "enabled": self.enabled,
            "directory": str(self.directory),
            "files_on_disk": len(files),
            "bytes_on_disk": sum(p.stat().st_size for p in files if p.exists()),
            "entries_in_memory": len(self._memo),
        }

    # ------------------------------------------------------------------
    # Disk I/O
    # ------------------------------------------------------------------
    def _read_disk(self, key: str) -> tuple[float, Any] | None:
        path = self._path(key)
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        try:
            payload = json.loads(raw)
            return float(payload["t"]), payload["v"]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            # Truncated file from a hard shutdown, or written by an older
            # format. Delete it rather than let it fail forever.
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None

    def _write_disk(self, key: str, stored_at: float, value: Any) -> None:
        path = self._path(key)
        # Write to a sibling temp file, then replace, so a crash mid-write
        # cannot leave a half-written file that fails to parse on every future
        # request. os.replace is atomic on Windows and on POSIX.

        # The handle is closed explicitly BEFORE the rename, inside a `with`
        # block. On Windows a file cannot be renamed or deleted while any handle
        # to it is open, and leaving the close to garbage collection has been
        # observed to hold the new file briefly after the rename - long enough
        # for a caller immediately after a cold start to fail to delete or
        # overwrite it. Deterministic close, deterministic rename.
        tmp = path.with_suffix(".tmp")
        payload = json.dumps({"t": stored_at, "v": value}, separators=(",", ":"))
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
        os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Frame (de)serialisation
# ---------------------------------------------------------------------------
def _decode_frame(payload: dict) -> pd.DataFrame:
    if payload.get("_format") != _FRAME_FORMAT:
        raise ValueError(f"unrecognised frame format {payload.get('_format')!r}")
    index = pd.to_datetime(payload["index"])
    frame = pd.DataFrame(payload["columns"], index=index)
    frame.index.name = "Date"
    return frame


# ---------------------------------------------------------------------------
# Process-wide default
# ---------------------------------------------------------------------------
# One instance, because two caches over one directory would let each believe it
# owned the entries and serve each other stale data indefinitely.
_default: Cache | None = None


def get_cache() -> Cache:
    """The shared cache instance."""
    global _default
    if _default is None:
        _default = Cache()
        _default.prune()
    return _default


def reset_cache() -> None:
    """Drop the shared instance. For tests."""
    global _default
    _default = None