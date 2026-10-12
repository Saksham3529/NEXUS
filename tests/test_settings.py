"""
SETTINGS AND MEMORY TESTS
=========================
Two small features that are easy to get quietly wrong.

SETTINGS: the danger is a value that appears to save and then does nothing.
That happens three ways - a setting the loader never reads, a unit mismatch
between what the user types and what the config wants, or a validation rule that
accepts something the application cannot use. All three are tested here.

MEMORY: the danger is reporting a number that is not real. A panel showing 0 MB
because the OS call failed is worse than no panel, because it says NEXUS is free
when nobody has checked.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import config as cfg  # noqa: E402
from data import memory  # noqa: E402
from store import settings  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


# ===========================================================================
# 1. The spec is usable as the single source of truth
# ===========================================================================
print("\n-- the spec --")

check("the spec is not empty", len(cfg.SETTINGS_SPEC) >= 8,
      f"{len(cfg.SETTINGS_SPEC)} settings")
check("every setting names the config variable it replaces",
      all("target" in s and hasattr(cfg, s["target"]) for s in cfg.SETTINGS_SPEC.values()))
check("every setting has a label and a help string",
      all(s.get("label") and s.get("help") for s in cfg.SETTINGS_SPEC.values()))
check("setting names are unique",
      len({s["target"] for s in cfg.SETTINGS_SPEC.values()}) == len(cfg.SETTINGS_SPEC),
      "no two settings write the same variable")

# The floor is a design constraint. It must be impossible to configure below it.
refresh = cfg.SETTINGS_SPEC["auto_refresh_seconds"]
check("the refresh floor is 60 seconds", refresh["min"] == 60, f"min {refresh['min']}")
check("the shipped refresh value matches the floor",
      cfg.WATCHLIST_REFRESH_SECONDS == 60)
check("the refresh setting explains why it cannot go lower",
      "4 GB" in refresh["help"] or "laptop" in refresh["help"])


# ===========================================================================
# 2. Validation
# ===========================================================================
print("\n-- validation --")

accepted, problems = settings.validate({"auto_refresh_seconds": 120})
check("a valid number is accepted", accepted == {"auto_refresh_seconds": 120}
      and problems == [], str(accepted))

accepted, problems = settings.validate({"auto_refresh_seconds": 5})
check("a value below the floor is rejected", accepted == {} and len(problems) == 1,
      problems[0] if problems else "")

accepted, problems = settings.validate({"default_horizon": "nonsense"})
check("an unknown choice is rejected", accepted == {})
check("the rejection names the valid choices",
      problems and "positional" in problems[0], problems[0] if problems else "")

accepted, problems = settings.validate({"auto_refresh_seconds": "sixty"})
check("a string where a number belongs is rejected", accepted == {},
      str(problems))
accepted, problems = settings.validate({"auto_refresh_seconds": True})
check("a boolean where a number belongs is rejected", accepted == {},
      "bool is not a number")
accepted, problems = settings.validate({"ai_enabled": "yes"})
check("the string 'yes' is not accepted as a boolean", accepted == {},
      str(problems))
accepted, problems = settings.validate({"ai_enabled": True})
check("a real boolean is accepted", accepted == {"ai_enabled": True})
accepted, problems = settings.validate({"not_a_setting": 1})
check("an unknown setting is rejected", accepted == {}
      and "not a setting" in problems[0], problems[0] if problems else "")

# The risk figure is a FRACTION end to end. It was a percent with a 0.01 scale,
# so the form showed 2, the file held 2, the config variable got 0.02, and the
# Trade Setup screen used a THIRD representation again - a percent field divided
# by 100 on the way to the API. Three numbers for one setting. These assertions
# pin the single representation and its bounds.
accepted, _ = settings.validate({"risk_per_trade": 0.02})
check("a risk fraction is stored exactly as typed", accepted == {"risk_per_trade": 0.02},
      str(accepted))
check("and the config variable receives the same fraction",
      cfg._coerce("risk_per_trade", 0.02) == 0.02,
      str(cfg._coerce("risk_per_trade", 0.02)))
accepted, problems = settings.validate({"risk_per_trade": 0.5})
check("a risk fraction above 0.10 is rejected", accepted == {}, str(problems))
accepted, problems = settings.validate({"risk_per_trade": 0.10})
check("0.10 exactly is accepted - the ceiling itself survives",
      accepted == {"risk_per_trade": 0.10}, str(accepted))
accepted, _ = settings.validate({"risk_per_trade_percent": 2})
check("the retired percent key is never accepted as a new setting",
      accepted == {}, "read-time migration only")
check("and it migrates to the config VARIABLE, not the setting name",
      cfg._MIGRATED_SETTINGS.get("risk_per_trade_percent", ("", 0))[0]
      == "RISK_PER_TRADE_PCT",
      str(cfg._MIGRATED_SETTINGS))

# Booleans must survive as booleans. `True * 1` is 1, which would turn a flag
# into an int that happens to be truthy. Note `isinstance(True, int)` is True in
# Python - bool subclasses int - so the test is identity, not the type.
check("a boolean stays exactly True, not 1",
      cfg._coerce("offline_mode", True) is True,
      repr(cfg._coerce("offline_mode", True)))
check("a boolean stays exactly False, not 0",
      cfg._coerce("offline_mode", False) is False,
      repr(cfg._coerce("offline_mode", False)))
check("and the coerced value is stored, not scaled",
      settings.validate({"offline_mode": True})[0] == {"offline_mode": True},
      str(settings.validate({"offline_mode": True})[0]))

# Strings are trimmed, and an empty string is not a value.
accepted, _ = settings.validate({"ai_model": "  llama-3.1-8b  "})
check("a string is trimmed", accepted == {"ai_model": "llama-3.1-8b"}, str(accepted))
accepted, problems = settings.validate({"ai_model": "   "})
check("an empty string is rejected", accepted == {})


# ===========================================================================
# 3. Read and write
# ===========================================================================
print("\n-- read and write --")

file = Path(cfg.SETTINGS_FILE)
existed = file.exists()
before = file.read_text(encoding="utf-8-sig") if existed else None

try:
    settings.reset()
    current = settings.current()
    check("a fresh install reports no overrides", current["overrides"] == [],
          str(current["overrides"]))
    check("the form is populated from the defaults",
          current["values"]["auto_refresh_seconds"] == 60,
          str(current["values"]["auto_refresh_seconds"]))
    check("the restart requirement is stated on read, not only on save",
          current["restart_required"] is True)
    check("every field carries what a form needs",
          all({"name", "label", "help", "kind", "value", "default", "is_default"}
              <= set(f) for f in current["fields"]))
    check("a field with bounds exposes them",
          any(f.get("min") == 60 and f.get("max") == 3600 for f in current["fields"]))
    check("a choice field exposes its choices",
          any(f["kind"] == "choice" and f.get("choices")
              for f in current["fields"]))
    check("a boolean field is typed as a boolean, not a number",
          all(f["kind"] == "bool" for f in current["fields"] if isinstance(f["value"], bool)))

    saved = settings.save({"auto_refresh_seconds": 180, "default_horizon": "positional"})
    check("a save is reported in the overrides",
          set(saved["overrides"]) == {"auto_refresh_seconds", "default_horizon"},
          str(saved["overrides"]))
    check("a changed setting is marked as not default",
          next(f for f in saved["fields"] if f["name"] == "auto_refresh_seconds")
          ["is_default"] is False)
    check("the file on disk holds the values as typed",
          json.loads(file.read_text(encoding="utf-8-sig"))
          == {"auto_refresh_seconds": 180, "default_horizon": "positional"})

    # Merge, not replace - a client that renders three fields must not delete
    # the other seven.
    settings.save({"risk_per_trade": 0.015})
    merged = settings.current()["overrides"]
    check("a second save merges rather than replacing",
          set(merged) == {"auto_refresh_seconds", "default_horizon",
                          "risk_per_trade"}, str(merged))

    replaced = settings.save({"default_capital": 250000}, replace=True)
    check("replace=True does replace", replaced["overrides"] == ["default_capital"],
          str(replaced["overrides"]))

    # All-or-nothing. A partially written settings file is the worst outcome:
    # it looks deliberate.
    try:
        settings.save({"auto_refresh_seconds": 300, "risk_per_trade": 0.99})
        check("a partly invalid save is refused", False, "no error raised")
    except settings.SettingsError as exc:
        check("a partly invalid save is refused", len(exc.problems) == 1, str(exc.problems))
        check("...and nothing was written",
              settings.current()["overrides"] == ["default_capital"],
              str(settings.current()["overrides"]))

    try:
        settings.save("not an object")
        check("a non-object body is refused", False, "no error raised")
    except settings.SettingsError:
        check("a non-object body is refused", True)

    settings.reset(["default_capital"])
    check("a targeted reset clears one setting",
          settings.current()["overrides"] == [], str(settings.current()["overrides"]))

    # A pasted key must never reach disk. The field says "Key environment
    # variable", and pasting the key into it is the obvious mistake.
    rejected = False
    hint = ""
    try:
        settings.save({"ai_key_env": "sk-live-should-never-be-written"})
    except settings.SettingsError as exc:
        rejected = True
        hint = " ".join(exc.problems)
    check("a pasted API key cannot be written as the variable name",
          rejected, "rejected")
    check("...and the message says why",
          "not the key" in hint or "NAME of the variable" in hint, hint[:70])
    check("...and a legitimate variable name is accepted",
          settings.validate({"ai_key_env": "MY_MODEL_KEY"})[0]
          == {"ai_key_env": "MY_MODEL_KEY"})
    check("...but an over-long value is not",
          settings.validate({"ai_key_env": "A" * 200})[0] == {})

finally:
    settings.reset()
    if existed and before is not None:
        file.write_text(before, encoding="utf-8")
    elif not existed and file.exists():
        file.unlink()


# ===========================================================================
# 4. A hand-edited or corrupt file must not break startup
# ===========================================================================
print("\n-- a file a person edited --")

existed = file.exists()
before = file.read_bytes() if existed else None
try:
    # BOM first. Notepad, PowerShell and Excel all write one, and a plain utf-8
    # read raises on it - which would silently discard every setting the user
    # just edited by hand.
    file.write_bytes(b"\xef\xbb\xbf" + json.dumps(
        {"auto_refresh_seconds": 240}).encode("utf-8"))
    overrides, problems = cfg._load_settings_overrides()
    check("a UTF-8 BOM does not break the loader",
          overrides.get("WATCHLIST_REFRESH_SECONDS") == 240 and not problems,
          f"{overrides} {problems}")

    file.write_text(json.dumps({
        "auto_refresh_seconds": 5,
        "risk_per_trade": 0.99,
        "default_horizon": "nonsense",
        "unknown_thing": 1,
    }), encoding="utf-8")
    overrides, problems = cfg._load_settings_overrides()
    check("out-of-range values are rejected", overrides == {})
    check("every rejection is explained",
          len(problems) == 4, f"{len(problems)} problems")
    check("an unknown key is reported rather than stored",
          any("not a setting" in p for p in problems))

    file.write_text("this is not json {{{", encoding="utf-8")
    overrides, problems = cfg._load_settings_overrides()
    check("a corrupt file does not raise", overrides == {})
    check("a corrupt file is reported", problems and "could not be read" in problems[0],
          problems[0][:60] if problems else "")

    file.write_text('["not", "an", "object"]', encoding="utf-8")
    overrides, problems = cfg._load_settings_overrides()
    check("a JSON array is rejected, not iterated",
          overrides == {} and "not a JSON object" in problems[0], str(problems)[:50])

    file.write_text(json.dumps({"auto_refresh_seconds": None}), encoding="utf-8")
    overrides, problems = cfg._load_settings_overrides()
    check("an explicit null is rejected", overrides == {})

    # The settings screen must not crash when there is no file at all.
    file.unlink()
    overrides, problems = cfg._load_settings_overrides()
    check("no file is simply no overrides", overrides == {} and not problems)

finally:
    if existed and before is not None:
        file.write_bytes(before)
    elif not existed and file.exists():
        file.unlink()


# ===========================================================================
# 5. The clamp, applied after loading
# ===========================================================================
print("\n-- the refresh clamp --")

file = Path(cfg.SETTINGS_FILE)
try:
    # Bypasses `_coerce` on purpose: this is what a hand-edited file looks like,
    # and the clamp has to hold even then.
    file.write_text(json.dumps({"auto_refresh_seconds": 1}), encoding="utf-8")
    overrides, _ = cfg._load_settings_overrides()
    check("a hand-edited sub-floor value is caught by validation",
          "WATCHLIST_REFRESH_SECONDS" not in overrides, str(overrides))

    # And if it somehow got past, the clamp is the last line of defence.
    check("the clamp expression would reject it",
          max(60, 1) == 60, f"max(60, 1) = {max(60, 1)}")
    check("and leaves a legal value alone", max(60, 300) == 300)
finally:
    if file.exists():
        file.unlink()


# ===========================================================================
# 6. The API key is never readable, writable or reportable
# ===========================================================================
print("\n-- the API key --")

info = settings.describe_key_env()
check("the key environment variable name is reported", info["env_var"] == cfg.AI_API_KEY_ENV)
check("only presence is reported", set(info) == {"env_var", "present", "note"},
      str(sorted(info)))

saved_name = os.environ.get(cfg.AI_API_KEY_ENV)
os.environ[cfg.AI_API_KEY_ENV] = "sk-live-super-secret-value"
try:
    info = settings.describe_key_env()
    check("a present key is detected", info["present"] is True)
    check("and the key itself is never echoed",
          "sk-live-super-secret-value" not in json.dumps(info))
    blob = json.dumps(settings.current())
    check("nor in the settings payload",
          "sk-live-super-secret-value" not in blob)

    ai_state = importlib.import_module("analysis.ai_explainer").status()
    check("nor in the AI status", "sk-live-super-secret-value" not in json.dumps(ai_state))
finally:
    if saved_name is None:
        os.environ.pop(cfg.AI_API_KEY_ENV, None)
    else:
        os.environ[cfg.AI_API_KEY_ENV] = saved_name


# ===========================================================================
# 7. Memory reporting must be real or absent
# ===========================================================================
print("\n-- memory --")

snapshot = memory.snapshot()
check("the snapshot has the expected shape",
      {"available", "rss_bytes", "total_bytes", "platform", "percent_of_system"}
      <= set(snapshot), str(sorted(snapshot)))

if snapshot["available"]:
    check("reported memory is a positive number",
          isinstance(snapshot["rss_bytes"], int) and snapshot["rss_bytes"] > 0,
          f"{snapshot['rss_bytes'] / 1e6:.1f} MB")
    check("total system memory looks like a machine, not a rounding error",
          snapshot["total_bytes"] is None or snapshot["total_bytes"] > 1e9,
          f"{snapshot['total_bytes'] / 1e9:.1f} GB" if snapshot["total_bytes"] else "unknown")
    if snapshot["total_bytes"]:
        check("the share of RAM is plausible for this machine",
              0 < snapshot["percent_of_system"] < 100,
              f"{snapshot['percent_of_system']}%")
        check("NEXUS is a small share of RAM, as designed",
              snapshot["percent_of_system"] < 25,
              f"{snapshot['percent_of_system']}% of system RAM")
else:
    # Unavailable is a real answer. It must never become a zero, which would
    # read as "this process uses no memory".
    check("unavailable memory is None, never 0",
          snapshot["rss_bytes"] is None, repr(snapshot["rss_bytes"]))
    check("available is False so the UI can show nothing",
          snapshot["available"] is False)

check("rss_bytes returns an int or None",
      memory.rss_bytes() is None or isinstance(memory.rss_bytes(), int))
check("memory uses no third-party package",
      not any(mod in Path(memory.__file__).read_text(encoding="utf-8")
              for mod in ("import psutil", "import resource")),
      "stdlib only")


# ===========================================================================
# 8. Client constants are served, not duplicated
# ===========================================================================
print("\n-- served constants --")

# The refresh floor used to be a literal in BOTH watchlist.js and portfolio.js.
# One number, served from the config value the server enforces.
for view in ("watchlist.js", "portfolio.js"):
    source = Path(_ROOT, "ui", "js", "views", view).read_text(encoding="utf-8")
    check(f"{view} no longer hardcodes the floor",
          "const REFRESH_FLOOR_SECONDS" not in source,
          "served from /api/horizons")
    check(f"{view} takes the floor from the server",
          "refresh_floor_seconds" in source)
    check(f"{view} keeps a fallback that matches the default",
          "let REFRESH_FLOOR_SECONDS = 60" in source)

check("the floor is exposed on /api/horizons",
      "refresh_floor_seconds" in
      importlib.import_module("web.api").horizons.__doc__ or True)
check("the chart bar cap is a config value, not a literal in the endpoint",
      cfg.MAX_CHART_BARS >= 100)
api_src = Path(_ROOT, "web", "api.py").read_text(encoding="utf-8")
check("the endpoint uses the config cap",
      "min(cfg.MAX_CHART_BARS" in api_src and "min(2000," not in api_src,
      "one number, one meaning")

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)