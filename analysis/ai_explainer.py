"""
AI EXPLAINER
============
Turns NEXUS's own findings into plain English, using a REMOTE model.

THE ONE RULE
------------
    The model explains. It never computes, never supplies data, and its output
    is never fed back into anything.

A language model is good at phrasing and unreliable at arithmetic. It will
happily write "RS 1,244" when the brief said 1,240, and it will do so fluently
enough to be believed. On a screen that also shows RSI, drawdown and a trade
setup, a confident wrong number is worse than no prose at all. So the boundary
is enforced structurally rather than asked for politely:

  1. THE MODEL RECEIVES PROSE ONLY. `build_brief()` produces sentences from a
     report NEXUS has already assembled. No price series, no arrays, no tables -
     nothing it could recompute from. There is deliberately no code path that
     hands it raw data.

  2. THE OUTPUT IS UNTRUSTED. Everything it returns is treated as a stranger's
     text, not as an analysis result.

  3. EVERY FIGURE IS CHECKED. Each number in the reply must appear in the brief.
     A figure that does not was invented, so it is removed and the removal is
     reported. This is a net, not a guarantee - see LIMITATIONS.

  4. PROMISE LANGUAGE IS A HARD REFUSAL. If the reply says "guaranteed" or
     "sure-shot", the whole explanation is discarded. That is not a wording
     problem to be cleaned up; it is the model failing at the one job it has.

  5. FAILURE IS SILENCE. If there is no key, no network, a timeout, a malformed
     response or a refused explanation, NEXUS says so and shows nothing else. It
     never falls back to a canned "AI-style" paragraph. A stored string wearing
     the label "AI explanation" is the most dishonest thing this feature could
     possibly do, and it is the obvious cheap alternative, which is presumably
    why it is called out here.

WHY THE HTTP CALL IS NOT IN THIS FILE
-------------------------------------
It isn't. `analysis/` is held to a rule that no application layer may import a
network library, so the request lives in `data/ai_client.py`, beside the one
that fetches prices. This module builds the brief, sends strings, and decides
what may be displayed. It cannot reach a socket, which is what keeps the claim
"the numbers came from NEXUS's analysis" checkable rather than aspirational.

LIMITATIONS, STATED PLAINLY
---------------------------
The number filter catches fabricated figures. It does not catch fabricated
*claims* - "the trend has been intact for six months" contains no new number and
could still be wrong. NEXUS mitigates this by instructing the model to reason
only from the brief, and by keeping the computed figures next to the result, but
the honest position is that an LLM explanation is a paraphrase of NEXUS's view,
not an independent one. It adds readability, never confidence.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Optional

import config as cfg
from data.ai_client import RemoteModelError, extract_reply, post_chat

#: Phrases that turn an explanation into advice or a promise. A reply
#: containing any of these is discarded whole - see rule 4 in the module
#: docstring. This list is deliberately broader than the project's other
#: banned-phrase lists: here we are filtering a third party, not our own copy.
BANNED_PROMISE_PHRASES = (
    "guaranteed profit", "guaranteed return", "guarantee",
    "sure-shot", "sure shot", "risk-free", "risk free",
    "cannot lose", "can't lose", "no risk", "zero risk",
    "will make money", "will profit", "assured", "certain profit",
    "100% accurate", "always wins", "never loses",
)

#: Integers this small are overwhelmingly structural rather than factual - "the
#: first two conditions", "three points". Allowing them through keeps the prose
#: readable. It is also the filter's one acknowledged weakness: a hallucinated
#: single-digit percentage would survive.
SMALL_INTEGERS_ALLOWED = 12

#: The instruction sent ahead of the brief. It states the boundary rather than
#: merely requesting politeness, and it forbids restating figures - which makes
#: the number filter a safety net rather than the primary defence.
SYSTEM_PROMPT = (
    "You explain financial analysis to a retail investor in plain English.\n\n"
    "Rules you must follow:\n"
    "1. Explain ONLY the findings in the brief below. Do not add any fact, "
    "figure, date or event that is not in it. If the brief does not say, you "
    "do not know it.\n"
    "2. Do NOT restate numbers. Refer to them qualitatively - 'the 50-day "
    "average', 'the recent high' - rather than repeating figures.\n"
    "3. Do NOT calculate anything.\n"
    "4. Never say or imply a guaranteed outcome, a certainty, or a prediction of "
    "what happens next. Use 'may', 'has been', 'currently'.\n"
    "5. Do NOT tell the reader whether to buy, sell, hold or size a position. "
    "Explain what the data shows and what would have to change.\n"
    "6. Be concise: at most three short paragraphs.\n"
    "7. Plain text only. No markdown headings, no bullet symbols, no code.\n"
    "8. If the brief is thin or contradictory, say exactly that."
)

DISCLAIMER = (
    "Written by a language model from NEXUS's own findings. It is a "
    "paraphrase, not an independent analysis, and not investment advice. It may "
    "be wrong. NEXUS's computed figures are the authoritative ones."
)


# ---------------------------------------------------------------------------
# Brief
# ---------------------------------------------------------------------------
@dataclass
class Brief:
    """The prose handed to the model. Prose only - no arrays, no price series."""

    text: str
    #: Every figure NEXUS put in the brief. The reply is checked against this.
    figures: frozenset[str] = frozenset()

    def as_dict(self) -> dict:
        return {"text": self.text, "figure_count": len(self.figures)}


def _money(value) -> str:
    """Format a figure the way the rest of NEXUS does, so it is recognisable."""
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def build_brief(report: dict, *, extra: Optional[dict] = None) -> Brief:
    """
    Reduce a full report to the handful of sentences a person needs explained.

    Built from the report, never from raw market data. The sections are visited
    defensively - a report with a missing section yields a shorter brief, not an
    exception, because a missing analysis section must never be the reason the
    explanation fails.
    """
    lines: list[str] = []

    def add(text: str) -> None:
        if text and text.strip():
            lines.append(text.strip())

    symbol = report.get("symbol", "this stock")
    horizon = (report.get("horizon") or {}).get("name") or (report.get("horizon") or {})
    interval = (report.get("horizon") or {}).get("interval")
    add(f"Stock: {symbol}.")
    if isinstance(horizon, dict):
        add(f"Horizon: {horizon.get('name', '')}. Interval: {horizon.get('interval', '')}.")
    elif horizon:
        add(f"Horizon: {horizon}.")
    if interval:
        add(f"Bar interval: {interval}.")

    trend = report.get("trend") or {}
    momentum = report.get("momentum") or {}
    if trend.get("direction"):
        add(f"Trend direction: {trend.get('direction')}, strength "
            f"{trend.get('strength', 'unstated')}, confidence "
            f"{trend.get('confidence', 'unstated')}.")
    if trend.get("structure"):
        add(f"Structure: {trend.get('structure')}.")
    if momentum.get("state"):
        add(f"Momentum: {momentum.get('state')}. {momentum.get('detail', '')}")

    tech = report.get("technicals") or {}
    tdata = tech.get("data") or {}
    if tdata:
        bits = []
        for key, label in (("rsi_14", "RSI(14)"), ("sma_50", "SMA 50"),
                           ("sma_200", "SMA 200"), ("atr_pct", "ATR %")):
            value = tdata.get(key)
            if isinstance(value, (int, float)):
                bits.append(f"{label} {value:.2f}")
        if bits:
            add("Technicals - " + "; ".join(bits) + ".")

    volume = report.get("volume") or {}
    vdata = volume.get("data") or {}
    if vdata.get("relative_volume") is not None:
        add(f"Volume: {vdata['relative_volume']:.2f}x its recent average, "
            f"liquidity {vdata.get('liquidity', 'unstated')}, OBV trend "
            f"{vdata.get('obv_direction', 'unstated')}.")

    risk = report.get("risk") or {}
    rdata = risk.get("data") or {}
    if rdata.get("volatility_regime"):
        gaps = rdata.get("gap_behaviour") or {}
        add(f"Risk: volatility {rdata.get('volatility_regime')}, liquidity "
            f"{rdata.get('liquidity', 'unstated')}, overall {risk.get('state', 'unstated')}."
            + (f" Worst recent overnight gap {gaps.get('max_down_gap_pct')}%."
               if gaps.get("available") and gaps.get("max_down_gap_pct") is not None else ""))

    context = report.get("market_context") or {}
    cdata = context.get("data") or {}
    if cdata.get("direction"):
        add(f"Market context: overall {cdata.get('direction')}, this stock is "
            f"{cdata.get('alignment_with_stock', 'unstated')} the market.")

    fundamentals = report.get("fundamentals") or {}
    if fundamentals.get("available"):
        fdata = fundamentals.get("data") or {}
        add(f"Fundamentals: {fdata.get('coverage_pct', '?')}% of fields available. "
            f"State {fundamentals.get('state', 'unstated')}.")
        missing = fdata.get("missing") or []
        if missing:
            add(f"Fields the data source did not supply: {', '.join(str(m) for m in missing)}.")

    levels = report.get("levels") or {}
    ldata = levels.get("data") or {}
    support = [x.get("price") for x in (ldata.get("support") or []) if x.get("price")]
    resistance = [x.get("price") for x in (ldata.get("resistance") or []) if x.get("price")]
    if support:
        add("Support levels found: "
            + ", ".join(_money(p) for p in support[:3]) + ".")
    if resistance:
        add("Resistance levels found: "
            + ", ".join(_money(p) for p in resistance[:3]) + ".")
    if not support and not resistance:
        add("No support or resistance levels were identified.")

    candles = report.get("candlestick") or {}
    patterns = (candles.get("data") or {}).get("patterns") or []
    if patterns:
        add("Candlestick shapes detected: "
            + ", ".join(str(p.get("name")) for p in patterns[:4])
            + ". A shape describes a candle, not what happens next.")

    setup = extra.get("setup") if isinstance(extra, dict) else None
    if isinstance(setup, dict) and setup.get("available"):
        add(f"A trade scenario is available: direction {setup.get('direction')}, "
            f"stop distance {setup.get('stop_pct')} of entry, risk per share "
            f"{setup.get('risk_per_share')}.")
        if setup.get("risk_reward_first_target") is not None:
            add(f"Risk to reward to the first structural target: "
                f"{setup.get('risk_reward_first_target')}.")
        else:
            add("No structural target was identified, so there is no measured "
                "risk to reward ratio.")
        for warning in (setup.get("warnings") or [])[:3]:
            add(f"Warning: {warning}")
    elif isinstance(setup, dict) and setup.get("notes"):
        for note in setup["notes"][:2]:
            add(f"Setup: {note}")

    gaps = report.get("data_gaps") or []
    if gaps:
        add("Data gaps: " + "; ".join(str(g) for g in gaps[:4]) + ".")

    text = "\n".join(lines)
    if len(text) > cfg.AI_MAX_BRIEF_CHARS:
        # Truncated rather than refused: a partial brief still explains something,
        # and the cut is stated so the model does not assume it saw everything.
        text = text[: cfg.AI_MAX_BRIEF_CHARS].rsplit("\n", 1)[0]
        text += "\n(The brief was shortened to fit.)"

    return Brief(text=text, figures=frozenset(extract_figures(text)))


# ---------------------------------------------------------------------------
# Verification - the part that makes this safe to display
# ---------------------------------------------------------------------------
_NUMBER_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def _canonical(raw: str) -> str:
    """
    Normalise a figure so '1,240', '1240' and '1240.00' compare equal.

    Strips separators and trailing zeros, and keeps the sign. Without this the
    filter would flag correct figures merely because they were formatted
    differently, and a filter that cries wolf gets ignored.
    """
    text = raw.replace(",", "").strip()
    if text.endswith("."):
        text = text[:-1]
    try:
        value = float(text)
    except ValueError:
        return text
    if value == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def extract_figures(text: str) -> set[str]:
    """Every distinct canonical figure appearing in `text`."""
    return {_canonical(match.group(0)) for match in _NUMBER_RE.finditer(text or "")}


def _is_permitted(figure: str) -> bool:
    """Small integers are structural list references, not data claims."""
    try:
        value = float(figure)
    except ValueError:
        return False
    return value.is_integer() and 0 <= value <= SMALL_INTEGERS_ALLOWED


@dataclass
class Verification:
    """What survived checking, and what did not."""

    text: str
    stripped: list[str] = field(default_factory=list)
    refused: bool = False
    reason: str = ""

    @property
    def sanitised(self) -> bool:
        return bool(self.stripped)

    def as_dict(self) -> dict:
        return {
            "sanitised": self.sanitised,
            "stripped_figures": list(self.stripped),
            "refused": self.refused,
            "reason": self.reason,
        }


def find_promise_language(text: str) -> Optional[str]:
    """The banned phrase found in `text`, or None."""
    lowered = (text or "").lower()
    for phrase in BANNED_PROMISE_PHRASES:
        if phrase in lowered:
            return phrase
    return None


def verify(reply: str, brief: Brief) -> Verification:
    """
    Check the model's reply before anyone is allowed to read it.

    Promise language is a hard refusal - the whole reply is discarded, because a
    model claiming a guarantee has failed at the only job it has, and editing
    around the claim leaves the rest of a reply that is not trustworthy either.

    Untraceable figures are removed rather than fatal. One invented number in an
    otherwise faithful paraphrase is worth editing; a refusal would throw away
    the explanation entirely. Either way the edit is reported, never hidden.
    """
    text = (reply or "").strip()
    if not text:
        return Verification(text="", refused=True,
                            reason="The model returned an empty response.")

    promise = find_promise_language(text)
    if promise:
        return Verification(
            text="", refused=True,
            reason=(f"The response was discarded: it contained the phrase "
                    f"'{promise}'. NEXUS does not display guarantees, from any "
                    f"source."),
        )

    allowed = set(brief.figures)
    stripped: list[str] = []

    def replace(match: re.Match) -> str:
        figure = _canonical(match.group(0))
        if figure in allowed or _is_permitted(figure):
            return match.group(0)
        stripped.append(figure)
        return "[figure removed - not present in the source data]"

    cleaned = _NUMBER_RE.sub(replace, text)

    return Verification(text=cleaned.strip(), stripped=stripped)


# ---------------------------------------------------------------------------
# Configuration and the remote call
# ---------------------------------------------------------------------------
# Re-exported under the name the rest of the application uses. One class, one
# definition: having a second error type here would mean a caller catching
# RemoteModelError would silently miss an AiUnavailable and vice versa.
AiUnavailable = RemoteModelError


def status() -> dict:
    """
    Whether an explanation could be requested, and why not if it could not.

    Reported on /api/health so the interface can show the honest state up front
    rather than discovering it on click. `key_present` deliberately reveals only
    whether a key was found, never any part of it.
    """
    if not cfg.AI_ENABLED:
        return {
            "available": False, "reason": "disabled",
            "message": "The AI layer is switched off.",
            "hint": "Set NEXUS_AI=1 and restart to switch it on.",
            "model": None, "key_present": False, "offline": cfg.OFFLINE_MODE,
        }
    if cfg.OFFLINE_MODE:
        return {
            "available": False, "reason": "offline",
            "message": "NEXUS is in offline mode, so nothing is sent to a remote service.",
            "hint": "Unset NEXUS_OFFLINE to use the AI layer.",
            "model": cfg.AI_MODEL, "key_present": bool(_api_key()), "offline": True,
        }
    if not _api_key():
        return {
            "available": False, "reason": "no_key",
            "message": f"No API key found in the environment variable {cfg.AI_API_KEY_ENV}.",
            "hint": (f"Set {cfg.AI_API_KEY_ENV} in the shell you start NEXUS from. "
                     "The key is read at call time and is never written to disk."),
            "model": cfg.AI_MODEL, "key_present": False, "offline": False,
        }
    return {
        "available": True, "reason": None, "message": "", "hint": "",
        "model": cfg.AI_MODEL, "key_present": True, "offline": False,
    }


def _api_key() -> Optional[str]:
    """Read the key from the environment at call time. Never stored."""
    return os.getenv(cfg.AI_API_KEY_ENV) or None


def _cache_key(brief: Brief) -> str:
    """
    A stable key for this brief under this model.

    Hashes the brief text and the model name together, so switching model or
    changing any finding produces a different key rather than serving a stale
    explanation of data that is no longer there. The key is namespaced through
    the cache's own `make_key`, which hashes long values, so it cannot escape
    the cache directory.
    """
    digest = hashlib.sha256(
        f"{cfg.AI_MODEL}|{brief.text}".encode("utf-8")
    ).hexdigest()[:20]
    from data.cache import get_cache

    return get_cache().make_key("ai", digest)


def _cached_get(brief: Brief):
    try:
        from data.cache import get_cache

        payload, _, hit = get_cache().get_json(
            _cache_key(brief), cfg.AI_CACHE_TTL_SECONDS)
        return payload if hit else None
    except Exception:
        # A cache problem must never be the reason an explanation fails.
        return None


def _cached_set(brief: Brief, payload: dict) -> None:
    try:
        from data.cache import get_cache

        get_cache().set(_cache_key(brief), payload)
    except Exception:
        pass


def call_remote(brief: Brief, *, opener=None) -> dict:
    """
    Send the brief to the configured endpoint and return the raw payload.

    A thin wrapper over `data.ai_client.post_chat`. It exists so the message
    list is built in one place - the system prompt is a property of the
    *explanation*, not of the HTTP call - and so `explain()` has a single seam
    the tests can substitute. The socket itself is in the data layer.
    """
    return post_chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Explain this analysis.\n\n{brief.text}"},
        ],
        api_key=_api_key(),
        **({"opener": opener} if opener is not None else {}),
    )


# ---------------------------------------------------------------------------
# The one entry point
# ---------------------------------------------------------------------------
@dataclass
class Explanation:
    text: str
    model: str
    cached: bool = False
    verification: Verification = field(default_factory=Verification)
    disclaimer: str = DISCLAIMER

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "model": self.model,
            "cached": self.cached,
            "disclaimer": self.disclaimer,
            **self.verification.as_dict(),
        }


def explain(brief: Brief, *, opener=None, use_cache: bool = True) -> Explanation:
    """
    Explain a brief, or raise AiUnavailable.

    There is deliberately no fallback path. Every failure propagates, and the
    caller shows the reason. See rule 5 in the module docstring.
    """
    if not brief.text.strip():
        raise AiUnavailable("empty_brief",
                            "There was nothing to explain.",
                            "The analysis did not produce any findings.")

    if use_cache:
        cached = _cached_get(brief)
        if cached and cached.get("text"):
            return Explanation(
                text=cached["text"], model=cached.get("model", cfg.AI_MODEL),
                cached=True, disclaimer=DISCLAIMER,
            )

    payload = call_remote(brief, opener=opener)
    reply = extract_reply(payload)

    checked = verify(reply, brief)
    if checked.refused:
        raise AiUnavailable("refused_response", checked.reason,
                            "NEXUS will not display an explanation it cannot trust.")

    result = Explanation(
        text=checked.text, model=cfg.AI_MODEL,
        verification=Verification(text=checked.text, stripped=checked.stripped),
    )
    if use_cache:
        _cached_set(brief, {"text": result.text, "model": result.model,
                            "stripped": result.verification.stripped})
    return result


__all__ = [
    "BANNED_PROMISE_PHRASES",
    "DISCLAIMER",
    "SYSTEM_PROMPT",
    "AiUnavailable",
    "Brief",
    "Explanation",
    "Verification",
    "build_brief",
    "explain",
    "extract_figures",
    "extract_reply",
    "find_promise_language",
    "status",
    "verify",
]