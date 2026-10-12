"""
Live check for the final NEXUS assessment.

`test_assessment.py` proves the combination logic on synthetic fixtures, where
every expected value is derivable by hand. This checks what the endpoint actually
produces against real NSE history, where the interesting cases are the refusals.

The three symbols named in the brief are each here for a different reason:
TCS/intraday has plenty of comparable cases, RELIANCE/swing has none, and
INFY/positional sits right on the edge of the reporting threshold.

As with every other live script, measured percentages are REPORTED rather than
asserted - they depend on what the data source returned today, and a check that
failed because the market moved would train everyone to ignore it. What is
asserted is every invariant that must hold regardless of the data.

Usage:  python tests/live_assessment_check.py [baseUrl]
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5000"

CASES = [
    ("TCS", "intraday", "expected to produce a percentage"),
    ("RELIANCE", "swing", "expected to be refused"),
    ("INFY", "positional", "expected near the reporting threshold"),
    ("TCS", "long_term", "a second symbol on a different horizon"),
]

FORBIDDEN = re.compile(
    r"\b(buy now|sell now|guaranteed (?:profit|gain|return)|"
    r"sure[- ]?shot|100% accurate)\b", re.I)

# "No guaranteed outcome is possible" is the honest wording, not a promise. A
# blunt keyword scan cannot tell the two apart, so the negated constructions are
# removed first - otherwise the only way to pass would be to stop denying
# guarantees, which is the opposite of what this check is for.
NEGATED = re.compile(
    r"\b(no guaranteed outcome|not a guarantee|never a guarantee|no guarantee|"
    r"not guaranteed|never guaranteed|possible or implied|"
    r"no such guarantee|is not a forecast|not a prediction|not a recommendation|"
    r"will not be possible)\b", re.I)


def promise_wording(payload) -> list[str]:
    """Forbidden phrases that survive after negated forms are removed."""
    blob = NEGATED.sub(" ", json.dumps(payload))
    return [m.group(0) for m in FORBIDDEN.finditer(blob)]

PROBLEMS: list[str] = []


def get(path: str):
    try:
        with urllib.request.urlopen(f"{BASE}{path}", timeout=240) as response:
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
print(f"FINAL ASSESSMENT - live check against {BASE}")
print("=" * 74)

# ---------------------------------------------------------------------------
print("\n-- the endpoint answers --")
status, body = get("/api/assessment?symbol=TCS&horizon=intraday")
if status != 200:
    problem(f"/api/assessment returned {status}: {body.get('message')}")
    print("\nCannot continue without a working endpoint.")
    sys.exit(1)
print("  GET /api/assessment -> 200")

print("\n-- validation is intact --")
for query, expected in (
    ("/api/assessment", 400),
    ("/api/assessment?symbol=TCS&horizon=not_a_horizon", 400),
    ("/api/assessment?symbol=ZZZZINVALIDNAME&horizon=intraday", 404),
):
    code, payload = get(query)
    if code != expected:
        problem(f"{query} returned {code}, expected {expected}")
    else:
        print(f"  {query[:52]:52} -> {code}")

# ---------------------------------------------------------------------------
print("\n-- the three named symbols --")
header = (f"{'symbol':9} {'horizon':11} {'verdict':22} {'pos':>13} {'neg':>13} "
          f"{'n':>5} {'evid':>7} {'data':>14}")
print(f"  {header}")
print("  " + "-" * (len(header) + 2))

seen_insufficient = False

for symbol, horizon, why in CASES:
    status, payload = get(f"/api/assessment?symbol={symbol}&horizon={horizon}")
    if status != 200 or not payload.get("ok"):
        problem(f"{symbol}/{horizon}: HTTP {status} {payload.get('message')}")
        continue

    state = payload.get("state", "?")
    evidence = payload.get("evidence", "?")
    positive = payload.get("favourable_pct")
    negative = payload.get("unfavourable_pct")
    sample = payload.get("sample_size", 0)
    data_status = payload.get("data_status", "?")

    def show(value):
        return "UNAVAILABLE" if value is None else f"{value}%"

    print(f"  {symbol:9} {horizon:11} {str(state).upper():22} "
          f"{show(positive):>13} {show(negative):>13} {sample:>5} "
          f"{evidence:>7} {data_status:>14}")
    print(f"  {'':9} {why}")

    insufficient = state == "insufficient evidence" or positive is None
    seen_insufficient = seen_insufficient or insufficient

    # ---- invariants ------------------------------------------------------
    if state not in ("favourable", "neutral", "unfavourable",
                     "insufficient evidence"):
        problem(f"{symbol}/{horizon}: unrecognised state {state!r}")

    if positive is not None and insufficient:
        problem(f"{symbol}/{horizon}: published {positive}% beside a refusal")

    if insufficient:
        if not payload.get("reasons"):
            problem(f"{symbol}/{horizon}: refused without a reason")
        if payload.get("sample_size", 0) and not (
                payload.get("probability_payload", {}).get("conditional", {})
                      .get("counts")):
            problem(f"{symbol}/{horizon}: sample reported but no counts published")
    else:
        parts = [positive, negative, payload.get("neutral_pct")]
        if abs(sum(parts) - 100.0) > 0.15:
            problem(f"{symbol}/{horizon}: shares sum to {sum(parts)}, not 100")
        counts = (payload.get("probability_payload", {})
                        .get("conditional", {}).get("counts", {}))
        if counts and sum(counts.values()) != sample:
            problem(f"{symbol}/{horizon}: counts {counts} do not sum to {sample}")
        if counts and abs(round(positive * sample / 100)
                          - counts.get("favourable", -1)) > 1:
            problem(f"{symbol}/{horizon}: {positive}% of {sample} is not the "
                    f"{counts.get('favourable')} counted")

    window = payload.get("window", {})
    if sample > (window.get("bars") or 0):
        problem(f"{symbol}/{horizon}: n={sample} exceeds window bars")

    if not payload.get("statement"):
        problem(f"{symbol}/{horizon}: no statement published")
    if insufficient and "cannot determine" not in payload.get("statement", ""):
        problem(f"{symbol}/{horizon}: refusal statement does not say so")

    if evidence not in ("LOW", "MEDIUM", "HIGH"):
        problem(f"{symbol}/{horizon}: unrecognised grade {evidence!r}")

    quality = payload.get("evidence_quality", {})
    if not quality.get("method"):
        problem(f"{symbol}/{horizon}: no methodology published")
    if not quality.get("min_samples_for_a_percentage"):
        problem(f"{symbol}/{horizon}: the reporting threshold is not published")

    if data_status not in ("live", "delayed", "cached", "market closed",
                           "data unavailable", ""):
        problem(f"{symbol}/{horizon}: unrecognised data status {data_status!r}")
    # A daily-or-longer bar is never live.
    if horizon in ("swing", "positional", "long_term") and data_status == "live":
        problem(f"{symbol}/{horizon}: daily bars reported as LIVE")

    offenders = promise_wording(payload)
    if offenders:
        problem(f"{symbol}/{horizon}: payload contains execution or promise "
                f"wording: {offenders[:2]}")

    if not any("sector" in m.lower() for m in payload.get("not_available", [])):
        problem(f"{symbol}/{horizon}: the missing sector context is not named")

print(f"\n  At least one case refused: {seen_insufficient}")

# ---------------------------------------------------------------------------
print("\n-- the endpoints the assessment reuses still answer --")
for path in ("/api/analysis?symbol=TCS&horizon=intraday",
             "/api/probability?symbol=TCS&horizon=intraday",
             "/api/verdict?symbol=TCS&horizon=intraday",
             "/api/backtest?symbol=TCS&horizon=intraday",
             "/api/setup?symbol=TCS&horizon=intraday"):
    code, _ = get(path)
    if code != 200:
        problem(f"{path} returned {code}")
    else:
        print(f"  {path[:52]:52} -> {code}")

# ---------------------------------------------------------------------------
print("\n-- the assessment and the verdict cannot disagree --")
_, verdict = get("/api/verdict?symbol=TCS&horizon=intraday")
_, assessment = get("/api/assessment?symbol=TCS&horizon=intraday")
if verdict.get("state") != assessment.get("state"):
    problem(f"verdict says {verdict.get('state')} but assessment says "
            f"{assessment.get('state')}")
else:
    print(f"  both report {assessment.get('state')}")
if verdict.get("sample_size") != assessment.get("sample_size"):
    problem(f"verdict n={verdict.get('sample_size')} but assessment "
            f"n={assessment.get('sample_size')}")
else:
    print(f"  both report n={assessment.get('sample_size')}")

print("\n" + "=" * 74)
if PROBLEMS:
    print(f"{len(PROBLEMS)} PROBLEM(S) FOUND")
    for text in PROBLEMS:
        print(f"  - {text}")
    sys.exit(1)
print("LIVE ASSESSMENT CHECK CLEAN")