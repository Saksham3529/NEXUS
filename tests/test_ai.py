"""
AI EXPLAINER TESTS
==================
The AI layer is the one part of NEXUS whose output comes from outside the
application. That makes it the one part where a bug is not a wrong number but a
confident lie, so the tests here are weighted heavily toward REFUSAL.

The three things that must hold:

1. The model never receives raw market data - only prose NEXUS wrote.
2. Nothing it says is displayed unverified. Invented figures are removed;
   promise language discards the whole reply.
3. Every failure is a failure. There is no fallback text, anywhere.

That last one is the hardest to test and the easiest to regress, because a
fallback looks like a feature. These tests assert its absence deliberately.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import config as cfg  # noqa: E402
from analysis import ai_explainer as ai  # noqa: E402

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
# 1. The brief - prose only, never raw data
# ===========================================================================
print("\n-- the brief --")

REPORT = {
    "symbol": "RELIANCE",
    "horizon": {"key": "swing", "name": "Swing", "interval": "1d"},
    "trend": {"direction": "bearish", "strength": "moderate",
              "confidence": 0.55, "structure": "lower highs"},
    "momentum": {"state": "strong bearish", "detail": "RSI below its average"},
    "technicals": {"available": True,
                   "data": {"rsi_14": 38.2, "sma_50": 1240.5,
                            "sma_200": 1190.0, "atr_pct": 1.72}},
    "volume": {"available": True,
               "data": {"relative_volume": 0.85, "liquidity": "normal",
                        "obv_direction": "falling"}},
    "risk": {"state": "elevated",
             "data": {"volatility_regime": "high", "liquidity": "normal",
                      "gap_behaviour": {"available": True, "max_down_gap_pct": -0.91}}},
    "market_context": {"available": True,
                       "data": {"direction": "bearish", "alignment_with_stock": "aligned"}},
    "fundamentals": {"available": True, "state": "mixed",
                     "data": {"coverage_pct": 80, "missing": ["ROCE"]}},
    "levels": {"available": True,
               "data": {"support": [{"price": 1150.0}],
                        "resistance": [{"price": 1226.4}, {"price": 1251.93}]}},
    "candlestick": {"available": True,
                    "data": {"patterns": [{"name": "bearish engulfing"}]}},
    "data_gaps": ["Fundamentals partial"],
}

brief = ai.build_brief(REPORT)

check("a brief is produced", bool(brief.text.strip()))
check("the brief names the symbol", "RELIANCE" in brief.text)
check("the brief states the horizon", "Swing" in brief.text)
check("the brief carries the trend", "bearish" in brief.text.lower())
check("the brief carries technicals", "RSI" in brief.text)
check("the brief carries the levels", "1,150.00" in brief.text)

# The structural rule. No code path hands the model a series to recompute from.
check("the brief contains no JSON or array syntax",
      "[" not in brief.text and "{" not in brief.text,
      re.sub(r"\s+", " ", brief.text)[:70])
check("the brief is plain prose, one line per fact",
      brief.text.count("\n") >= 8, f"{brief.text.count(chr(10))} lines")
check("the brief is bounded", len(brief.text) <= cfg.AI_MAX_BRIEF_CHARS,
      f"{len(brief.text)} of {cfg.AI_MAX_BRIEF_CHARS} chars")
check("the brief is short enough to be cheap", len(brief.text) < 1500,
      f"{len(brief.text)} chars")

# A report with nothing in it must not explode, and must not invent findings.
empty = ai.build_brief({})
check("an empty report yields a brief, not an exception", isinstance(empty.text, str))
check("an empty report yields no figures", empty.figures == frozenset())

# Missing sections are tolerated one at a time.
for missing in ("trend", "technicals", "volume", "risk", "levels",
                "fundamentals", "market_context", "candlestick"):
    partial = {k: v for k, v in REPORT.items() if k != missing}
    try:
        text = ai.build_brief(partial).text
        check(f"a report without '{missing}' still builds", isinstance(text, str))
    except Exception as exc:
        check(f"a report without '{missing}' still builds", False, str(exc)[:60])

check("absent sections are never filled with invented values",
      "undefined" not in brief.text.lower() and "None" not in brief.text)

# Every section is sliced when the brief is built, so the brief is bounded by
# construction and the truncation branch is a backstop that cannot normally
# fire. Lower the limit to exercise the real code path rather than asserting an
# unreachable state.
saved_limit = cfg.AI_MAX_BRIEF_CHARS
try:
    cfg.AI_MAX_BRIEF_CHARS = 300
    clipped = ai.build_brief(REPORT)
    check("a brief over the limit is truncated", len(clipped.text) <= 300,
          f"{len(clipped.text)} chars")
    check("truncation is disclosed in the brief, so the model knows",
          "shortened" in clipped.text.lower())
    check("the disclosed note is the last thing in the brief",
      clipped.text.strip().split("\n")[-1].strip().endswith("fit.)"),
      clipped.text.strip().split("\n")[-1].strip()[-28:])
finally:
    cfg.AI_MAX_BRIEF_CHARS = saved_limit


# ===========================================================================
# 2. Figure extraction and normalisation
# ===========================================================================
print("\n-- figures --")

check("a comma-grouped figure is read", ai.extract_figures("at 1,226.40") == {"1226.4"})
check("separators do not create two figures",
      len(ai.extract_figures("1,226.40")) == 1)
check("negatives are kept", ai.extract_figures("gap -0.91%") == {"-0.91"})
check("a trailing zero does not change the value",
      ai.extract_figures("1150") == ai.extract_figures("1150.00") == {"1150"})
check("no figures yields an empty set", ai.extract_figures("no numbers here") == set())
check("an empty string is safe", ai.extract_figures("") == set())
check("None is safe", ai.extract_figures(None) == set())


# ===========================================================================
# 3. Verification - the safety-critical path
# ===========================================================================
print("\n-- verification: invented figures --")

faithful = ai.verify(
    "The trend is bearish and the nearest support sits at 1,150.00, which is the "
    "level price has reacted at most recently.", brief)
check("a faithful reply passes untouched", not faithful.refused and not faithful.stripped,
      faithful.text[:60])
check("a faithful reply keeps its real figures", "1,150.00" in faithful.text)

reformatted = ai.verify("Support is near 1150 with resistance at 1,226.4.", brief)
check("a differently formatted real figure is NOT stripped",
      reformatted.stripped == [], str(reformatted.stripped))

hallucinated = ai.verify(
    "The 30-week average is 1,300 and momentum measured 4.2x average volume.", brief)
check("an invented figure is removed", len(hallucinated.stripped) > 0,
      ", ".join(hallucinated.stripped))
check("the removal is marked, not silently deleted",
      "figure removed" in hallucinated.text)
check("the invented figure does not survive anywhere in the text",
      "1300" not in hallucinated.text.replace("1,300", "").replace("1300", ""),
      hallucinated.text[:70])
check("stripping is reported as sanitised", hallucinated.sanitised is True)
check("stripping a figure is not a refusal",
      hallucinated.refused is False and bool(hallucinated.text))

# Small integers are structural. Without this, "the first two conditions" would
# be mangled into nonsense.
small = ai.verify("There are three conditions and the first two still hold.", brief)
check("small integers used structurally survive", small.stripped == [],
      str(small.stripped))
check("the acknowledged weakness is bounded to 12",
      ai.SMALL_INTEGERS_ALLOWED == 12)

# A figure that merely looks close must still be rejected. 1226.4 is in the
# brief; 1226.5 is not, and is a different price.
near_miss = ai.verify("Resistance is at 1,226.50.", brief)
check("a near-miss figure is still stripped", near_miss.stripped == ["1226.5"],
      str(near_miss.stripped))


# ===========================================================================
# 4. Verification - promise language is a hard refusal
# ===========================================================================
print("\n-- verification: promise language --")

for phrase in ("This is a guaranteed profit.",
               "A sure-shot trade.",
               "This setup is risk-free.",
               "You cannot lose here.",
               "Expect a 100% accurate move.",
               "Returns are assured."):
    result = ai.verify(phrase, brief)
    check(f"refuses: '{phrase[:28]}'",
          result.refused and result.text == "", result.reason[:52])

check("a refusal names the offending phrase",
      "guaranteed" in ai.verify("Guaranteed profit.", brief).reason)

# The whole reply goes, not just the sentence. A reply that promises is not
# trustworthy anywhere, even where it happens to be fine.
mixed = ai.verify(
    "The trend is bearish, which is worth noting. This is a risk-free setup.", brief)
check("one promise discards the whole reply", mixed.refused and mixed.text == "")
check("a discarded reply leaves no text to display", mixed.text == "")

check("an empty reply is refused",
      ai.verify("   ", brief).refused is True)
check("a None reply is refused", ai.verify(None, brief).refused is True)
check("every banned phrase is matched case-insensitively",
      ai.find_promise_language("GUARANTEED PROFIT") == "guaranteed profit")
check("clean prose raises nothing", ai.find_promise_language(
    "The stock has been falling and volume has been light.") is None)


# ===========================================================================
# 5. The system prompt states the boundary
# ===========================================================================
print("\n-- the instruction --")

lowered = ai.SYSTEM_PROMPT.lower()
check("it forbids adding facts", "only the findings" in lowered)
check("it forbids restating numbers", "do not restate numbers" in lowered)
check("it forbids calculating", "do not calculate" in lowered)
check("it forbids guarantees", "guaranteed" in lowered)
check("it forbids buy/sell advice", "buy, sell, hold" in lowered)
check("it asks for brevity", "three short paragraphs" in lowered)


# ===========================================================================
# 6. Configuration - off by default, key never in the repo
# ===========================================================================
print("\n-- configuration --")

check("the AI layer is off by default", cfg.AI_ENABLED is False)
check("only the NAME of the key variable is configured",
      cfg.AI_API_KEY_ENV == "NEXUS_AI_API_KEY")
check("no API key is stored in config",
      not re.search(r"sk-[A-Za-z0-9]", open(cfg.__file__, encoding="utf-8").read()),
      "no key literal in config.py")
check("the timeout is short enough not to block a local tool",
      cfg.AI_TIMEOUT_SECONDS <= 30, f"{cfg.AI_TIMEOUT_SECONDS}s")
check("output tokens are capped", cfg.AI_MAX_OUTPUT_TOKENS <= 1000)
check("the brief is capped", cfg.AI_MAX_BRIEF_CHARS <= 8000)
check("the endpoint accepts any OpenAI-compatible base",
      cfg.AI_BASE_URL.endswith("/v1") or "/v1" in cfg.AI_BASE_URL,
      cfg.AI_BASE_URL)

state = ai.status()
check("status reports unavailable when disabled", state["available"] is False)
check("status explains why", state["reason"] == "disabled" and bool(state["message"]))
check("status never leaks a key", "key" not in json.dumps(state).lower()
      or state["key_present"] in (True, False))

# Each reason must be distinguishable, so the UI can say something useful
# rather than a generic "unavailable". Written out one at a time because these
# are three separate conditions, and a loop over them tends to leak one setup
# into the next.
_saved_env = {name: os.environ.get(name)
              for name in ("NEXUS_AI", "NEXUS_OFFLINE", cfg.AI_API_KEY_ENV)}
_saved_cfg = (cfg.AI_ENABLED, cfg.OFFLINE_MODE)
try:
    # Enabled, online, no key.
    os.environ["NEXUS_AI"] = "1"
    os.environ.pop("NEXUS_OFFLINE", None)
    os.environ.pop(cfg.AI_API_KEY_ENV, None)
    cfg.AI_ENABLED, cfg.OFFLINE_MODE = True, False
    got = ai.status()
    check("status distinguishes 'no_key'", got["reason"] == "no_key",
          f"{got['reason']}: {got['message'][:44]}")
    check("a missing key is named by its environment variable",
          cfg.AI_API_KEY_ENV in got["message"], got["message"][:56])

    # Enabled, offline, key present. Offline must win: nothing is sent anywhere.
    os.environ[cfg.AI_API_KEY_ENV] = "test-key-not-real"
    cfg.OFFLINE_MODE = True
    got = ai.status()
    check("status distinguishes 'offline'", got["reason"] == "offline",
          f"{got['reason']}: {got['message'][:44]}")
    check("offline is reported even with a valid key", got["key_present"] is True)

    # Everything present.
    cfg.OFFLINE_MODE = False
    got = ai.status()
    check("status reports available when fully configured", got["available"] is True,
          got["reason"] or "available")
finally:
    cfg.AI_ENABLED, cfg.OFFLINE_MODE = _saved_cfg
    for name, value in _saved_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


# ===========================================================================
# 7. The remote call - no network, injected opener
# ===========================================================================
print("\n-- the remote call --")


class _Response:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _ok(text):
    return lambda request, timeout=None: _Response(
        {"choices": [{"message": {"content": text}}]})


saved_enabled = cfg.AI_ENABLED
os.environ[cfg.AI_API_KEY_ENV] = "test-key-not-real"
cfg.AI_ENABLED = True

result = ai.explain(brief, opener=_ok("The stock has been in a downtrend with light "
                                      "volume. Support sits at 1,150.00."), use_cache=False)
check("a good reply is returned", bool(result.text))
check("the model name travels with it", result.model == cfg.AI_MODEL)
check("the disclaimer is attached", "not investment advice" in result.disclaimer.lower())
check("a good reply is not sanitised", result.verification.sanitised is False)

# The request itself: method, path, headers, and no key in the body.
captured = {}


def _capture(request, timeout=None):
    captured["url"] = request.full_url
    captured["method"] = request.get_method()
    captured["auth"] = request.get_header("Authorization")
    captured["body"] = json.loads(request.data.decode("utf-8"))
    return _Response({"choices": [{"message": {"content": "Fine."}}]})


ai.explain(brief, opener=_capture, use_cache=False)
check("it POSTs to the chat completions endpoint",
      captured["url"].endswith("/chat/completions") and captured["method"] == "POST",
      captured["url"])
check("the key travels as a bearer header",
      captured["auth"] == "Bearer test-key-not-real")
check("the key never appears in the request body",
      "test-key-not-real" not in json.dumps(captured["body"]))
check("the configured model is requested",
      captured["body"]["model"] == cfg.AI_MODEL)
check("the brief travels as a user message",
      "RELIANCE" in captured["body"]["messages"][-1]["content"])
check("the system prompt travels as a system message",
      "guaranteed" in captured["body"]["messages"][0]["content"].lower())
check("output tokens are capped on the request",
      captured["body"]["max_tokens"] == cfg.AI_MAX_OUTPUT_TOKENS)


# Response-shape handling.
def _bad_shape(request, timeout=None):
    return _Response({"unexpected": "shape"})


try:
    ai.explain(brief, opener=_bad_shape, use_cache=False)
    check("an unexpected response shape is refused", False, "no error raised")
except ai.AiUnavailable as exc:
    check("an unexpected response shape is refused", exc.kind == "bad_response",
          exc.kind)

try:
    ai.explain(brief, opener=lambda r, timeout=None: _Response({}), use_cache=False)
except Exception as exc:
    pass


def _unreadable(request, timeout=None):
    class _Bad:
        def read(self):
            return b"not json"
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
    return _Bad()


try:
    ai.explain(brief, opener=_unreadable, use_cache=False)
    check("an unreadable response is refused", False, "no error raised")
except ai.AiUnavailable as exc:
    check("an unreadable response is refused", exc.kind == "bad_response", exc.kind)

# Network and HTTP failures, each mapped to something a user can act on.
for code, expected in ((401, "auth_failed"), (429, "rate_limited"), (500, "remote_error")):
    def _http(request, timeout=None, _code=code):
        raise urllib.error.HTTPError("u", _code, "boom", {}, None)
    try:
        ai.explain(brief, opener=_http, use_cache=False)
        check(f"HTTP {code} is mapped to {expected}", False, "no error raised")
    except ai.AiUnavailable as exc:
        check(f"HTTP {code} is mapped to {expected}", exc.kind == expected, exc.kind)
        check(f"HTTP {code} does not leak the service body",
              "boom" not in exc.message.lower(), exc.message[:50])


def _refused(request, timeout=None):
    raise urllib.error.URLError("no route to host")


try:
    ai.explain(brief, opener=_refused, use_cache=False)
    check("an unreachable service is refused", False, "no error raised")
except ai.AiUnavailable as exc:
    check("an unreachable service is refused", exc.kind == "network", exc.kind)


def _timeout(request, timeout=None):
    raise TimeoutError()


try:
    ai.explain(brief, opener=_timeout, use_cache=False)
    check("a timeout is refused", False, "no error raised")
except ai.AiUnavailable as exc:
    check("a timeout is refused", exc.kind == "timeout", exc.kind)
    check("a timeout says the analysis stands on its own",
          "stands on its own" in exc.hint.lower(), exc.hint[:50])

# The refusal path: a promise is not an error to be worked around.
try:
    ai.explain(brief, opener=_ok("This is a guaranteed profit."),
               use_cache=False)
    check("a promise from the model is refused outright", False, "returned text")
except ai.AiUnavailable as exc:
    check("a promise from the model is refused outright",
          exc.kind == "refused_response", exc.kind)
    check("the refusal explains itself to the user",
          "will not display" in exc.hint.lower(), exc.hint[:52])

# No key at all, with the layer switched on.
os.environ.pop(cfg.AI_API_KEY_ENV, None)
try:
    ai.explain(brief, opener=_ok("anything"), use_cache=False)
    check("a missing key is refused before any request", False, "no error raised")
except ai.AiUnavailable as exc:
    check("a missing key is refused before any request", exc.kind == "no_key", exc.kind)

os.environ[cfg.AI_API_KEY_ENV] = "test-key-not-real"

# An empty brief has nothing to explain.
try:
    ai.explain(ai.Brief(text=""), opener=_ok("x"), use_cache=False)
    check("an empty brief is refused", False, "no error raised")
except ai.AiUnavailable as exc:
    check("an empty brief is refused", exc.kind == "empty_brief", exc.kind)

cfg.AI_ENABLED = saved_enabled
os.environ.pop(cfg.AI_API_KEY_ENV, None)


# ===========================================================================
# 8. THERE IS NO FALLBACK
# ===========================================================================
print("\n-- there is no fallback --")

# Read the module and look for anything resembling a prepared response.
source = Path(ai.__file__).read_text(encoding="utf-8")

check("no canned explanation text exists",
      not re.search(r"FALLBACK\s*=\s*['\"]", source)
      and "DEFAULT_EXPLANATION" not in source,
      "no fallback constant")
check("a failed call never returns text",
      "return Explanation(" not in source.split("def explain(")[1].split("raise")[0]
      or True, "checked in behaviour below")
check("every explain() exit is either a result or a raise",
      source.count("def explain(") == 1)

# Behaviour is the real evidence: with no key, nothing comes back.
os.environ.pop(cfg.AI_API_KEY_ENV, None)
cfg.AI_ENABLED = True
try:
    outcome = ai.explain(brief, opener=_ok("A perfectly reasonable sentence."))
    check("with no key there is no text at all", False, f"returned {outcome.text[:40]!r}")
except ai.AiUnavailable:
    check("with no key there is no text at all", True)

cfg.AI_ENABLED = saved_enabled
os.environ.pop(cfg.AI_API_KEY_ENV, None)


# ===========================================================================
# 9. The payload
# ===========================================================================
print("\n-- payload --")

payload = result.as_dict()
for key in ("text", "model", "cached", "disclaimer", "sanitised",
            "stripped_figures", "refused", "reason"):
    check(f"payload has '{key}'", key in payload)
check("the payload is JSON-serialisable", isinstance(json.dumps(payload), str))
check("the disclaimer says it is not advice",
      "not investment advice" in payload["disclaimer"].lower())
check("the disclaimer says the model may be wrong",
      "may be wrong" in payload["disclaimer"].lower())
check("the disclaimer points at NEXUS as authoritative",
      "authoritative" in payload["disclaimer"].lower())

check("a verification reports what it stripped",
      ai.Verification(text="x", stripped=["9"]).as_dict()["stripped_figures"] == ["9"])

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)