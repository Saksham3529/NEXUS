"""
PROCESS MEMORY
==============
How much RAM this process is using, read from the OS without adding a dependency.

WHY THIS EXISTS
---------------
4 GB is the machine NEXUS was built for, and RAM is the binding constraint on
everything here - the chart bar caps, the Flask threading, the choice not to load
a charting library. None of that is visible to the user, who sees an interface
that feels normal and has no idea whether it is about to fall over.

So the number is shown. A user who notices memory climbing can close a tab; a
user who cannot see it cannot.

NO DEPENDENCY
-------------
`psutil` would be the obvious tool and is deliberately not used. The stdlib can
answer this on every platform NEXUS runs on:

  * Windows - `ctypes` against `psapi.dll`, which has been present since XP.
  * Linux   - `/proc/self/status`, no ctypes needed at all.
  * Anything else - `None`.

Unavailable is a real answer here. A memory panel showing a fabricated zero
would be worse than no panel, so every consumer treats `None` as "not measurable
on this platform" rather than as zero.

WHAT IS AND IS NOT MEASURED
---------------------------
`rss` is the resident set: memory actually held in RAM right now. It is the
number that matters for "will this fit on my machine", and it is not the same as
committed virtual address space, which Windows reports far larger and which means
nothing to a non-programmer.
"""

from __future__ import annotations

import os
import sys

#: Windows kernel32/psapi signatures.
_PSAPI = None


def _windows_rss_bytes() -> int | None:
    """
    Resident set size via K32GetProcessMemoryInfo.

    Three details this took a few tries to get right, kept as comments because
    each one fails silently rather than loudly:

      * `K32GetProcessMemoryInfo` on kernel32, NOT `GetProcessMemoryInfo` on
        psapi.dll. The psapi name was removed from the import library on Windows
        7 and later; on a current system the call resolves but returns 0, which
        looks exactly like "this process uses no memory".
      * `argtypes` must be declared. Without them ctypes assumes a return type of
        `int`, which truncates the 64-bit `HANDLE` from `GetCurrentProcess` on
        x64, and the call then fails with an invalid handle.
      * `restype` must be BOOL. It defaults to int, which mostly works, but
        there is no reason to rely on the default.
    """
    global _PSAPI
    if _PSAPI is None:
        try:
            import ctypes
            from ctypes import wintypes

            class _Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            fn = getattr(kernel32, "K32GetProcessMemoryInfo", None)
            if fn is None:
                return None
            fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Counters), wintypes.DWORD]
            fn.restype = wintypes.BOOL
            _PSAPI = (ctypes, kernel32, fn, _Counters)
        except Exception:
            return None

    ctypes, kernel32, fn, counters_type = _PSAPI
    try:
        counters = counters_type()
        counters.cb = ctypes.sizeof(counters)
        handle = kernel32.GetCurrentProcess()
        if not fn(ctypes.c_void_p(handle), ctypes.byref(counters),
                  ctypes.sizeof(counters)):
            return None
        return int(counters.WorkingSetSize)
    except Exception:
        return None


def _linux_rss_bytes() -> int | None:
    """Resident set size from /proc/self/status, in kB."""
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as stream:
            for line in stream:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def rss_bytes() -> int | None:
    """
    Resident memory in bytes, or None where the OS will not say.

    None is a real answer. Every caller must be able to render "not measurable"
    rather than substituting a zero, which would read as "NEXUS uses no memory".
    """
    try:
        if sys.platform.startswith("win"):
            return _windows_rss_bytes()
        if sys.platform.startswith("linux"):
            return _linux_rss_bytes()
    except Exception:
        return None
    return None


def _total_system_bytes() -> int | None:
    """Physical RAM installed, if the platform will say."""
    try:
        if sys.platform.startswith("win"):
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
            return None
        if sys.platform.startswith("linux"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return int(pages) * int(page_size)
    except Exception:
        return None
    return None


def snapshot() -> dict:
    """
    A memory picture for /api/health.

    `available` is False on a platform that will not report, and the UI shows
    nothing rather than a fabricated figure.
    """
    rss = rss_bytes()
    total = _total_system_bytes()
    payload = {
        "available": rss is not None,
        "rss_bytes": rss,
        "total_bytes": total,
        "platform": sys.platform,
        # A share of total RAM, which is the figure that matters on a small
        # machine: not "how many megabytes" but "how much of my 4 GB".
        "percent_of_system": (round(rss / total * 100.0, 2)
                              if rss and total else None),
    }
    return payload


__all__ = ["rss_bytes", "snapshot"]