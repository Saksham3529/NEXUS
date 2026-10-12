"""
SETTINGS
========
Reads and writes `storage/settings.json`, the user's overrides for the handful
of values listed in `config.SETTINGS_SPEC`.

WHY THIS IS A SEPARATE FILE AND NOT JUST config.py
--------------------------------------------------
`config.py` is code, and editing it by hand means editing code. The settings file
holds only values, it is the one file a user is expected to change, and it is
listed in `.gitignore` so their capital figure and endpoint never end up in a
commit.

THE RESTART IS NOT HIDDEN, IT IS STATED
---------------------------------------
Most modules do `from config import SLIPPAGE_RATE`, which captures the value at
import time. So a setting written here cannot take effect until NEXUS restarts.
That is a real limitation and the API says so on every response
(`"restart_required": true`) rather than pretending a save changed anything.
Pretending otherwise would be the single most dishonest thing this endpoint
could do, because the user would restart, see no change, and have no idea why.

WHAT CANNOT BE SET
------------------
Only names in `config.SETTINGS_SPEC`. An unknown key is reported and ignored
rather than stored, so a typo cannot become a setting that silently does nothing
forever - and so this file can never be used to write an arbitrary attribute of
the config module.

The same rule protects the key: `ai_key_env` stores the NAME of the environment
variable holding the key. The key itself is never accepted here, never written to
disk and never returned.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import config as cfg

#: Values a user may set, straight from the spec so the two cannot drift.
SPEC = cfg.SETTINGS_SPEC


class SettingsError(ValueError):
    """A settings write that cannot be satisfied. Carries per-field detail."""

    def __init__(self, message: str, problems: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.problems = problems or []


def _defaults() -> dict:
    """The shipped defaults, in the units the user types them."""
    return {name: spec["default"] for name, spec in SPEC.items()}


def _effective() -> dict:
    """
    What is actually in force right now.

    Read from the config module rather than recomputed from the file, because the
    config module is what the rest of the application reads. If the two ever
    disagree - a file edited by hand, say - this shows the truth rather than the
    file's intention.
    """
    values: dict[str, Any] = {}
    for name, spec in SPEC.items():
        raw = getattr(cfg, spec["target"], spec["default"])
        scale = spec.get("scale", 1)
        if spec["kind"] is bool:
            values[name] = bool(raw)
        elif scale == 1:
            values[name] = raw
        else:
            # Back out of the scale so the user sees the percent they typed.
            values[name] = round(raw / scale, 6)
    return values


def _stored() -> dict:
    """What the file contains, filtered to known settings. Never raises."""
    try:
        if not cfg.SETTINGS_FILE.exists():
            return {}
        raw = json.loads(cfg.SETTINGS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {name: value for name, value in raw.items() if name in SPEC}


def current() -> dict:
    """
    The full settings picture the interface needs.

    `values` is what the form should show: the effective value, falling back to
    the default for anything the file did not set. `overrides` lists which names
    the user has actually customised, so a form can mark those and a "reset" can
    target them.
    """
    effective = _effective()
    overrides = _stored()
    values = {name: overrides.get(name, effective[name]) for name in SPEC}

    fields = []
    for name, spec in SPEC.items():
        fields.append({
            "name": name,
            "label": spec["label"],
            "help": spec["help"],
            "kind": "bool" if spec["kind"] is bool else
                    "choice" if spec.get("choices") else
                    "number" if spec["kind"] in (int, float) else "text",
            "value": values[name],
            "default": spec["default"],
            "is_default": name not in overrides,
            "min": spec.get("min"),
            "max": spec.get("max"),
            "choices": list(spec.get("choices") or ()) or None,
        })

    return {
        "ok": True,
        "file": str(cfg.SETTINGS_FILE),
        "exists": cfg.SETTINGS_FILE.exists(),
        "values": values,
        "effective": effective,
        "overrides": sorted(overrides),
        "fields": fields,
        "problems": list(cfg.SETTINGS_PROBLEMS),
        # Stated on every response, not just the save, because it is a property of
        # the design rather than of this particular request.
        "restart_required": True,
        "restart_note": (
            "Settings are read when NEXUS starts. Save, then restart, for a change "
            "to take effect."
        ),
        # A guardrail the user should be able to see rather than discover by
        # hitting it.
        "refresh_floor_seconds": cfg.WATCHLIST_REFRESH_SECONDS,
    }


def validate(values: dict) -> tuple[dict, list[str]]:
    """
    Split `values` into (accepted, problems).

    Reuses `config._coerce` rather than reimplementing the rules, so a setting
    cannot be accepted by the form and rejected by the loader - or the reverse,
    which is the worse of the two.
    """
    accepted: dict = {}
    problems: list[str] = []
    for name, value in values.items():
        if name not in SPEC:
            problems.append(f"'{name}' is not a setting NEXUS knows.")
            continue
        coerced = cfg._coerce(name, value)
        if coerced is None:
            spec = SPEC[name]
            detail = ""
            if spec.get("pattern_hint"):
                # The important one. Saying "this must be a name, not a key"
                # stops the user pasting their key and wondering why it was
                # rejected.
                detail = f" {spec['pattern_hint']}"
            elif spec.get("choices"):
                detail = f" Choose one of: {', '.join(spec['choices'])}."
            elif spec.get("min") is not None:
                detail = f" Must be between {spec['min']} and {spec['max']}."
            problems.append(f"'{name}' was rejected: {value!r}.{detail}")
            continue
        if SPEC[name]["kind"] is bool:
            accepted[name] = coerced
        else:
            scale = SPEC[name].get("scale", 1)
            accepted[name] = coerced / scale if scale != 1 else coerced
    return accepted, problems


def save(values: dict, *, replace: bool = False) -> dict:
    """
    Write settings to disk.

    Args:
        values:   the settings to change.
        replace:  True replaces the whole file, False merges into it. Merge is the
                  default because a settings screen that sends only the fields it
                  renders must not delete settings it does not know about.

    Raises:
        SettingsError: if anything was rejected, or the write failed. Never writes
                       a partial file - half a settings file is worse than none,
                       because it looks intentional.
    """
    if not isinstance(values, dict):
        raise SettingsError("Settings must be sent as a JSON object.")

    accepted, problems = validate(values)
    if problems:
        raise SettingsError("Nothing was saved.", problems)

    existing = {} if replace else _stored()
    merged = {**existing, **accepted}
    _write(merged)
    return current()


def reset(names: list[str] | None = None) -> dict:
    """Remove one setting, or all of them, so the defaults apply again."""
    existing = _stored()
    if not names:
        _write({})
        return current()
    kept = {name: value for name, value in existing.items() if name not in set(names)}
    _write(kept)
    return current()


def _write(values: dict) -> None:
    """
    Write atomically.

    Same rule as the watchlist and portfolio: a settings file truncated by a
    crash mid-write reads back as corrupt and every setting the user had chosen
    silently disappears. A temporary file plus an atomic replace cannot be
    observed half-written.
    """
    path = Path(cfg.SETTINGS_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)

    handle, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".settings-",
                                         suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(values, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(tmp_name, path)
    except OSError as exc:
        # Never let a stale temporary file accumulate in storage/.
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise SettingsError(f"The settings file could not be written: {exc}") from exc


def describe_key_env() -> dict:
    """Whether the configured key variable is present. Never the key itself."""
    name = cfg.AI_API_KEY_ENV
    return {
        "env_var": name,
        "present": bool(os.getenv(name)),
        "note": ("NEXUS reads this from the environment at call time. It is never "
                 "written to disk, never shown and never sent anywhere."),
    }


__all__ = [
    "SPEC",
    "SettingsError",
    "current",
    "describe_key_env",
    "reset",
    "save",
    "validate",
]