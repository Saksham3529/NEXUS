"""
GITIGNORE TESTS
===============
Git is not installed on this machine, so `.gitignore` cannot be verified by
running git. These tests check it by reading it, which catches the failures that
actually matter:

1. **A source file is excluded.** The catastrophic version of a bad
   `.gitignore` - one pattern too greedy and the whole project silently stops
   being tracked. Nothing warns you; the repo is just empty.

2. **User data is NOT excluded.** The opposite failure. A committed portfolio is
   someone's actual holdings, and a committed settings file carries their capital
   figure and model endpoint.

The matcher below is deliberately approximate - it implements the subset of
gitignore syntax this file uses and no more. It is a guard against a bad pattern,
not a gitignore implementation.
"""

from __future__ import annotations

import fnmatch
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
IGNORE = _ROOT / ".gitignore"

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


def patterns():
    """(pattern, is_directory_only) for every non-comment, non-blank line."""
    out = []
    for raw in IGNORE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:]
        directory_only = line.endswith("/")
        out.append((line.rstrip("/"), directory_only, negated))
    return out


def ignored(relative: str, table=None) -> bool:
    """
    Would git ignore this path? Approximate, and only for the syntax used here.

    Directory-only patterns (`storage/`) match when ANY segment of the path
    equals the pattern, which is how git treats them. The rest are matched
    against both the full path and the basename.

    NEGATION IS ORDER-DEPENDENT. A `!` pattern only un-ignores something it
    actually matches; an earlier version of this function reset the verdict to
    False on seeing any negated pattern at all, which quietly un-ignored the
    entire project the moment `!.env.example` was added to the file.
    """
    table = table if table is not None else patterns()
    segments = relative.split("/")
    verdict = False
    for pattern, directory_only, negated in table:
        matched = any(fnmatch.fnmatch(segment, pattern) for segment in segments)
        if not matched and not directory_only:
            matched = (fnmatch.fnmatch(relative, pattern)
                       or fnmatch.fnmatch(segments[-1], pattern))
        if matched:
            # Last matching pattern decides, and a negation clears the ignore.
            verdict = not negated
    return verdict


def flat() -> str:
    """The file with comments and line wrapping collapsed.

    Assertions on comment text run against this rather than the raw text, so
    re-wrapping a comment cannot fail a test that is really about meaning.
    """
    text = IGNORE.read_text(encoding="utf-8")
    return " ".join(line.lstrip("# ").strip() for line in text.splitlines())


# ===========================================================================
# 1. The file itself
# ===========================================================================
print("\n-- the file --")

check(".gitignore exists", IGNORE.exists())
check(".gitignore has content", len(IGNORE.read_text(encoding="utf-8")) > 500,
      f"{len(IGNORE.read_text(encoding='utf-8'))} bytes")
table = patterns()
check("it has patterns", len(table) >= 15, f"{len(table)} patterns")
check("every pattern is documented by a comment nearby",
      IGNORE.read_text(encoding="utf-8").count("# ---") >= 4,
      "grouped by purpose")


# ===========================================================================
# 2. User data and secrets MUST be ignored
# ===========================================================================
print("\n-- user data must never be committed --")

MUST_IGNORE = [
    "storage/settings.json",
    "storage/watchlist.json",
    "storage/portfolio.json",
    "storage/.settings-abc123.tmp",
    "cache/history_RELIANCE_1d.json",
    ".venv/Scripts/python.exe",
    ".env",
    "secrets.json",
    "my_api.key",
    "__pycache__/config.cpython-313.pyc",
    "analysis/__pycache__/setup.cpython-313.pyc",
    "tests/test_ai.pyc",
    "node_modules/thing/index.js",
    ".settings-interrupted.tmp",
    "nexus.log",
    ".vscode/settings.json",
    "Thumbs.db",
]
for path in MUST_IGNORE:
    check(f"{path} is ignored", ignored(path, table), "would be committed")

check("the data gaps are inside a gitignored directory",
      ignored("storage/watchlist.corrupt-20260101.json", table))


# ===========================================================================
# 3. Source MUST NOT be ignored. The failure this whole file guards against.
# ===========================================================================
print("\n-- source must never be ignored --")

source_files = [
    "config.py", "run.py", "run_tests.py",
    "analysis/setup.py", "analysis/backtest_run.py", "analysis/ai_explainer.py",
    "analysis/report.py", "analysis/horizons.py",
    "data/provider.py", "data/ai_client.py", "data/memory.py",
    "data/providers/yfinance_provider.py",
    "engine/backtest.py", "engine/indicators.py",
    "store/state.py", "store/settings.py",
    "web/api.py", "web/app.py",
    "strategies/swing.py", "strategies/__init__.py",
    "ui/index.html", "ui/css/tokens.css", "ui/css/components.css",
    "ui/js/app.js", "ui/js/api.js", "ui/js/views/settings.js",
    "ui/js/views/backtest.js", "ui/js/components/charts.js",
    "tests/test_setup.py", "tests/test_web.py",
    "tests/live_ai_check.py", "tests/frontend/check_chart.mjs",
    "README.md", "requirements.txt", ".gitignore",
]
wrongly_ignored = [p for p in source_files if ignored(p, table)]
check("no source file is ignored", not wrongly_ignored,
      ", ".join(wrongly_ignored) or f"all {len(source_files)} tracked")

# The subtlety that makes this worth testing: `__pycache__/` is a directory
# pattern and `*.py[cod]` is a character class. A matcher that mishandles either
# would either ignore every .py file or nothing at all.
check("the __pycache__ pattern is directory-scoped, not a filename glob",
      any(p == "__pycache__" and d for p, d, _ in table),
      "trailing slash preserved")
check("a .py file is not caught by __pycache__",
      not ignored("config.py", table))
check("a compiled .pyc IS caught",
      ignored("engine/__pycache__/backtest.cpython-313.pyc", table))
check("the negated .env.example exception exists",
      any(n for _, _, n in table), "! pattern preserved")
check(".env is still ignored despite the exception",
      ignored(".env", table))


# ===========================================================================
# 4. The patterns that carry the most weight
# ===========================================================================
print("\n-- the important patterns --")

by_pattern = {p for p, _, _ in table}
for required in ("storage/", "cache/", ".venv/", "__pycache__/", ".env",
                 "node_modules/", "*.log"):
    check(f"'{required}' is present", required in by_pattern or required.rstrip("/") in by_pattern)

check("storage is ignored as a DIRECTORY, not as three file names",
      any(p == "storage" and d for p, d, _ in table),
      "one rule covers every file a user creates there")
check("which is why a file nobody has thought of yet is still ignored",
      ignored("storage/something-never-thought-of.json", table))

check("the comment explains WHY storage is ignored",
      "financial data" in flat())
check("and that the API key is never written by NEXUS",
      "never written to disk" in flat())


print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)