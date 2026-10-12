"""
Live check for the Probability + Evidence endpoint.

`test_probability.py` proves the arithmetic on synthetic frames, where every
expected value can be worked out by hand. That leaves one thing untested: what
the engine does on the price history a real symbol actually has.

The interesting cases here are the refusals. A large-cap Indian equity at most
horizons does NOT have enough history for its own rule to fire often enough to
support a percentage, and seeing that happen live - with a reason attached, and
no percentage invented - is the point of the feature.

Reports rather than asserts on the measured percentages: they depend on what the
data source returned today, and a check that failed because the market moved
would be a check that trains everyone to ignore it. What IS asserted is every
invariant that must hold regardless of the data.

Usage:  python tests/live_probability_check.py [baseUrl]
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5000"

SYMBOL = "RELIANCE"
HORIZONS = ["jobbing", "intraday", "swing", "positional", "long_term"]

PROBLEMS: list[str] = []


def get(path: str):
    try:
        with urllib.request.urlopen(f"{BASE}{path}", timeout=180) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {}
    except Exception as exc:  # noqa: BLE001
        return 0, {"kind": "unreachable", "message": str(exc)}


def problem(text: str) -> None:
    PROBLEMS.append(text)
    print(f"  PROBLEM  {text}")


print("=" * 74)
print(f"PROBABILITY + EVIDENCE - live check against {BASE}")
print("=" * 74)

# ---------------------------------------------------------------------------
print("\n-- the endpoint answers --")
status, body = get(f"/api/probability?symbol={SYMBOL}&horizon=swing")
if status != 200:
    problem(f"/api/probability returned {status}: {body.get('message')}")
    print("\nCannot continue without a working endpoint.")
    sys.exit(1)
print("  GET /api/probability -> 200")

print("\n-- validation is intact --")
for query, expected in (
    ("/api/probability", 400),
    ("/api/probability?symbol=RELIANCE&horizon=not_a_horizon", 400),
    ("/api/probability?symbol=ZZZZINVALIDNAME&horizon=swing", 404),
):
    code, payload = get(query)
    if code != expected:
        problem(f"{query} returned {code}, expected {expected}")
    else:
        print(f"  {query[:52]:52} -> {code}")

# ---------------------------------------------------------------------------
print("\n-- every horizon --")
header = f"{'horizon':<11} {'state':<18} {'evid':<7} {'n':>5} {'up':>13} {'down':>13} {'bars':>6}"
print(f"  {header}")
print("  " + "-" * (len(header) + 2))

for horizon in HORIZONS:
    status, payload = get(f"/api/probability?symbol={SYMBOL}&horizon={horizon}")
    if status != 200:
        problem(f"{horizon}: HTTP {status}")
        continue

    data = payload.get("data") if "data" in payload else payload
    state = data.get("state", "?")
    evidence = data.get("evidence", "?")
    conditional = data.get("conditional") or {}
    baseline = data.get("baseline") or {}
    window = data.get("window") or {}
    sample = conditional.get("sample_size", 0)

    def show(value):
        return "not reported" if value is None else f"{value}%"

    print(f"  {horizon:<11} {state:<18} {evidence:<7} {sample:>5} "
          f"{show(conditional.get('favourable_pct')):>13} "
          f"{show(conditional.get('unfavourable_pct')):>13} "
          f"{window.get('bars', 0):>6}")

    # ---- invariants that must hold whatever the data says ------------------
    if state not in ("available", "insufficient data"):
        problem(f"{horizon}: unrecognised state {state!r}")

    published = conditional.get("favourable_pct") is not None
    if published and not data.get("available"):
        problem(f"{horizon}: published a percentage while state is "
                f"{state!r} - a percentage and a refusal on one screen")
    if data.get("available") and not published:
        problem(f"{horizon}: state is available but no percentage was published")

    if not data.get("available") and not data.get("reasons"):
        problem(f"{horizon}: refused without giving a reason")

    # The sample can never be larger than the window it was measured from.
    if sample > (window.get("bars") or 0):
        problem(f"{horizon}: conditional n={sample} exceeds window "
                f"bars={window.get('bars')}")
    if baseline.get("sample_size", 0) > (window.get("bars") or 0):
        problem(f"{horizon}: baseline n exceeds window bars")

    # Counts must reconcile with the sample size.
    counts = conditional.get("counts") or {}
    if counts and sum(counts.values()) != sample:
        problem(f"{horizon}: counts {counts} sum to {sum(counts.values())}, "
                f"not the sample size {sample}")

    # Percentages, where published, must be traceable to those counts.
    if published and sample:
        derived = round(conditional["favourable_pct"] * sample / 100)
        if abs(derived - counts.get("favourable", -1)) > 1:
            problem(f"{horizon}: {conditional['favourable_pct']}% of {sample} is "
                    f"{derived}, not the {counts.get('favourable')} counted")

    if evidence not in ("LOW", "MEDIUM", "HIGH"):
        problem(f"{horizon}: unrecognised evidence grade {evidence!r}")
    if not data.get("evidence_rules"):
        problem(f"{horizon}: evidence grade {evidence} given without a rule")

    if not data.get("method"):
        problem(f"{horizon}: no method string, so the number is not traceable")
    if not data.get("disclaimer"):
        problem(f"{horizon}: no disclaimer attached")

    # No promise language in the payload.
    flat = json.dumps(data, default=str).lower()
    for phrase in ("guarantee", "sure-shot", "risk-free", "will rise",
                   "will fall", "certain to", "100% accurate"):
        if phrase in flat:
            problem(f"{horizon}: payload contains promise language {phrase!r}")

# ---------------------------------------------------------------------------
print("\n-- the sideways band scales with the instrument --")
_, daily = get(f"/api/probability?symbol={SYMBOL}&horizon=swing")
_, weekly = get(f"/api/probability?symbol={SYMBOL}&horizon=long_term")
band_daily = (daily.get("data") or daily).get("neutral_band_pct")
band_weekly = (weekly.get("data") or weekly).get("neutral_band_pct")
print(f"  swing (daily bars)  band = {band_daily}%")
print(f"  long_term (weekly)  band = {band_weekly}%")
if band_daily and band_weekly and band_weekly <= band_daily:
    problem("weekly bars produced a narrower sideways band than daily bars")

print("\n-- the refusal path is the common case, and says why --")
refusals = 0
for horizon in HORIZONS:
    _, payload = get(f"/api/probability?symbol={SYMBOL}&horizon={horizon}")
    data = payload.get("data") if "data" in payload else payload
    if not data.get("available"):
        refusals += 1
        reason = (data.get("reasons") or ["(no reason)"])[0]
        print(f"  {horizon:<11} {reason[:88]}")
        if not data.get("conditional", {}).get("counts"):
            problem(f"{horizon}: refused without even reporting its counts")
print(f"\n  {refusals} of {len(HORIZONS)} horizons declined to give a percentage.")
print("  That is the feature working. It is the expected answer for a large-cap")
print("  name at most of these horizons, not a fault.")

# ---------------------------------------------------------------------------
print("\n" + "=" * 74)
if PROBLEMS:
    print(f"{len(PROBLEMS)} PROBLEM(S) FOUND")
    for text in PROBLEMS:
        print(f"  - {text}")
    sys.exit(1)
print("LIVE PROBABILITY CHECK CLEAN")