"""
CONFIGURATION
=============
Every tunable for the trading engine lives here so that a backtest can be
reproduced exactly by changing one file rather than hunting through code.

HARDWARE NOTES (i3-6006U, 4 GB RAM, no GPU, integrated graphics):
  - Everything here is deliberately small-frame. Daily and hourly candles for a
    focused universe fit comfortably; multi-year minute data does not.
  - No deep learning in this project. Torch alone costs more RAM than the whole
    rest of the stack combined, and on this machine that is the difference
    between a usable tool and the pagefile.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# `data/` is the Python package holding providers, the cache and the cost model.
# It must NOT also be where runtime state is written, or user JSON would sit
# beside importable modules. State therefore lives in `storage/`.
DATA_DIR = BASE_DIR / "storage"
CACHE_DIR = BASE_DIR / "cache"
OUTPUT_DIR = BASE_DIR / "output"

for _d in (DATA_DIR, CACHE_DIR, OUTPUT_DIR):
    _d.mkdir(parents=True, exist_ok=True)


# ============================================================================
# MARKET
# ============================================================================
MARKET = "NSE"
TIMEZONE = "Asia/Kolkata"

# NSE equity session. Backtests must never fill outside these hours.
MARKET_OPEN = "09:15"
MARKET_CLOSE = "15:30"

# yfinance appends .NS for NSE-listed instruments. If we ever swap the data
# source for a broker feed, only the fetch layer has to change.
NSE_SUFFIX = ".NS"


# ============================================================================
# UNIVERSE
# ============================================================================
# Start narrow on purpose. A focused list of liquid names has tight spreads,
# clean historical data and no survivorship surprises from obscure tickers.
# Widen this only after the engine is trustworthy.
DEFAULT_UNIVERSE: list[str] = [
    "RELIANCE",     # Reliance Industries
    "HDFCBANK",     # HDFC Bank
    "ICICIBANK",    # ICICI Bank
    "INFY",         # Infosys
    "TCS",          # Tata Consultancy Services
    "SBIN",         # State Bank of India
    "BHARTIARTL",   # Bharti Airtel
    "ITC",          # ITC
    "LT",           # Larsen & Toubro
    "AXISBANK",     # Axis Bank
    "KOTAKBANK",    # Kotak Mahindra Bank
    "HINDUNILVR",   # Hindustan Unilever
    "MARUTI",       # Maruti Suzuki
    "SUNPHARMA",    # Sun Pharma
    "TITAN",        # Titan
    "ULTRACEMCO",   # UltraTech Cement
    "WIPRO",        # Wipro
    "ASIANPAINT",   # Asian Paints
    "BAJFINANCE",   # Bajaj Finance
    "HCLTECH",      # HCL Technologies
]

# ---------------------------------------------------------------------------
# Spoken-symbol aliases
# ---------------------------------------------------------------------------
# A person speaking does not say "RELIANCE.NS". They say "reliance", or "relians"
# because the recogniser misheard them, or "reliance industries". This table maps
# those phrasings onto the tickers NEXUS actually supports.
#
# THE RULE THIS TABLE EXISTS TO ENFORCE
# --------------------------------------
# Every value must be a ticker in `DEFAULT_UNIVERSE`, and `tests/test_verdict.py`
# fails the build if one is not. That is what makes a spoken symbol "verified"
# rather than guessed: NEXUS is not deciding that "ril" means Reliance because
# that seemed likely, it is declining to resolve anything it cannot name from a
# list it already ships.
#
# Consequence, stated plainly: a spoken name outside this table is NOT resolved.
# It produces "I could not match that to a stock NEXUS supports" and the user
# types the ticker. That is the intended behaviour. A voice feature that invents
# a ticker on a bad transcription would send the user to analyse a company they
# did not ask about, which is worse than not answering at all.
#
# Deliberately absent: bare ticker guesses that are not in the universe. "RELY"
# is not RIL. Two-letter or three-letter audio fragments ("L&T", "TCS") are
# included only because the exact ticker is itself in the list.
SPOKEN_ALIASES: dict[str, str] = {
    # -- Reliance -----------------------------------------------------------
    "reliance": "RELIANCE",
    "reliance industries": "RELIANCE",
    "reliance industries limited": "RELIANCE",
    "relianse": "RELIANCE",          # common misspelling
    "relians": "RELIANCE",           # recogniser truncating the final vowel
    "releans": "RELIANCE",           # recogniser substituting the vowel
    "reliance ltd": "RELIANCE",
    # -- HDFC Bank ----------------------------------------------------------
    "hdfc bank": "HDFCBANK",
    "hdfc": "HDFCBANK",
    "h d f c bank": "HDFCBANK",
    # -- ICICI Bank ---------------------------------------------------------
    "icici bank": "ICICIBANK",
    "icici": "ICICIBANK",
    "i c i c i bank": "ICICIBANK",
    # -- Infosys ------------------------------------------------------------
    "infosys": "INFY",
    "infy": "INFY",
    "info sys": "INFY",
    "infosys limited": "INFY",
    "informatic": "INFY",            # recogniser often returns this for Infosys
    "infosyss": "INFY",             # doubled final consonant
    "infosis": "INFY",
    # -- TCS ----------------------------------------------------------------
    "tcs": "TCS",
    "t c s": "TCS",
    "tata consultancy services": "TCS",
    "tata consultancy": "TCS",
    "tata consultancies services": "TCS",
    # -- SBI ----------------------------------------------------------------
    "sbi": "SBIN",
    "state bank of india": "SBIN",
    "s b i": "SBIN",
    # -- Bharti Airtel ------------------------------------------------------
    "airtel": "BHARTIARTL",
    "bharti airtel": "BHARTIARTL",
    "bhartiairtel": "BHARTIARTL",
    "bharty airtel": "BHARTIARTL",   # recogniser variant
    # -- ITC ----------------------------------------------------------------
    "itc": "ITC",
    "i t c": "ITC",
    # -- Larsen & Toubro ----------------------------------------------------
    "lt": "LT",
    "l t": "LT",
    "larsen and toubro": "LT",
    "larsen and tower": "LT",        # recogniser variant
    "l and t": "LT",
    # -- Banks and finance --------------------------------------------------
    "axis bank": "AXISBANK",
    "axis": "AXISBANK",
    "kotak bank": "KOTAKBANK",
    "kotak": "KOTAKBANK",
    "kotak mahindra bank": "KOTAKBANK",
    "bajaj finance": "BAJFINANCE",
    "bajaj fins": "BAJFINANCE",
    # -- Consumer and industrial --------------------------------------------
    "hindustan unilever": "HINDUNILVR",
    "hind unilever": "HINDUNILVR",
    "unilever": "HINDUNILVR",
    "hul": "HINDUNILVR",
    "maruti suzuki": "MARUTI",
    "maruti": "MARUTI",
    "maruthi suzuki": "MARUTI",      # recogniser variant
    "titan": "TITAN",
    "ultra tech cement": "ULTRACEMCO",
    "ultratech cement": "ULTRACEMCO",
    "ultra tech": "ULTRACEMCO",
    "asian paints": "ASIANPAINT",
    "asianpaints": "ASIANPAINT",
    # -- Pharma and IT services --------------------------------------------
    "sun pharma": "SUNPHARMA",
    "sun pharmaceutical": "SUNPHARMA",
    "wipro": "WIPRO",
    "hcl tech": "HCLTECH",
    "hcl technologies": "HCLTECH",
    "h c l tech": "HCLTECH",
}

# Index used as the market benchmark for buy-and-hold comparison.
BENCHMARK = "^NSEI"  # NIFTY 50


# ============================================================================
# BACKTEST DEFAULTS
# ============================================================================
INITIAL_CAPITAL = 100_000.0   # INR
BACKTEST_START = "2019-01-01"
BACKTEST_END = "2024-12-31"

# Bars are generated per symbol. Daily gives ~1450 bars over the window above,
# hourly roughly 10x that. Both are fine; minute data is not.
BAR_INTERVAL = "1d"  # "1d" | "1h"

# Trades are never opened on the final bar of a backtest - there would be no
# later bar to exit on.
MAX_HOLD_BARS = 0  # 0 = unlimited


# ============================================================================
# COSTS  (INDIAN EQUITY - VERIFY THESE BEFORE TRUSTING ANY RESULT)
# ============================================================================
# Indian trading costs are not a single percentage, and a backtest that ignores
# them will show a profitable strategy that loses money live. Every rate below
# is per side unless stated, and all of them are configurable precisely because
# brokers change them and SEBI revises them periodically.
#
# CHECK YOUR OWN BROKER'S CONTRACT NOTE. These are defaults for a typical
# discount broker, not gospel.

# Securities Transaction Tax. This is the single biggest cost in Indian
# equities and the one most backtests forget.
STT_INTRADAY_RATE = 0.00025   # 0.025% - BOTH buy and sell
STT_DELIVERY_SELL_RATE = 0.001  # 0.1%  - SELL only

BROKERAGE_RATE = 0.0003      # 0.03% of turnover
# Per-order brokerage cap. 0 means "brokerage is free for this product",
# which is typical for delivery at Indian discount brokers. None would mean
# "no cap" - the two are genuinely different and must not be conflated.
BROKERAGE_CAP_INTRADAY = 20.0
BROKERAGE_CAP_DELIVERY = 0.0

EXCHANGE_CHARGE_RATE = 0.0000297  # NSE transaction charge, ~0.00297%
SEBI_CHARGE_RATE = 0.000001       # Rs 10 per crore = 0.0001%

# Stamp duty is levied on the BUY side only, at different rates by product.
STAMP_DUTY_DELIVERY_BUY_RATE = 0.00015  # 0.015%
STAMP_DUTY_INTRADAY_BUY_RATE = 0.00003   # 0.003%
STAMP_DUTY_SELL_RATE = 0.0              # never charged on sells

GST_RATE = 0.18  # applied to brokerage + exchange + SEBI charges, not to STT

# Slippage. Real fills are never exactly at the signal price. 0.001 = 10 bps.
SLIPPAGE_RATE = 0.001

# Products the engine knows how to charge for.
PRODUCT_INTRADAY = "intraday"
PRODUCT_DELIVERY = "delivery"


# ============================================================================
# RISK
# ============================================================================
MAX_POSITION_PCT = 0.20   # never put more than 20% of capital into one name
MAX_CONCURRENT_POSITIONS = 5
RISK_PER_TRADE_PCT = 0.01  # 1% of capital at risk per trade, used by sizing


# ============================================================================
# DATA PROVIDER
# ============================================================================
# Which MarketDataProvider implementation to use. The analysis engine never
# imports a concrete provider, so changing this string is the only edit needed
# to move the whole project onto a different feed - a broker API, a licensed
# vendor terminal, anything with a real commercial agreement.
DEFAULT_PROVIDER = "yfinance"

# Network behaviour. Short timeouts and few retries on purpose: a trading tool
# that hangs for a minute is worse than one that says "could not reach the
# data source" in three seconds.
PROVIDER_TIMEOUT_SECONDS = 20
PROVIDER_MAX_RETRIES = 2
PROVIDER_RETRY_BACKOFF_SECONDS = 1.5  # multiplied by attempt number

# Bar intervals the engine understands. Anything else is rejected rather than
# silently coerced, because a 1-minute bar and a 1-day bar mean completely
# different things to every indicator in the project.
INTERVALS_SUPPORTED = ("1m", "5m", "15m", "30m", "60m", "1h", "1d", "1wk", "1mo")

# Intraday intervals cannot be backfilled far, and asking yfinance for years of
# 5-minute bars is the fastest way to get rate-limited or to hang a 4 GB
# machine. These caps are enforced by the provider.
MAX_INTRADAY_HISTORY_DAYS = 60
MAX_INTRADAY_INTERVALS = ("1m", "2m", "5m", "15m", "30m", "60m", "1h")


# ============================================================================
# CACHE
# ============================================================================
# TTLs in seconds, by data kind. Chosen to cut API calls without ever showing a
# user a stale price as if it were live.
#
# During an open session a quote is refreshed once a minute at most, and the
# UI never polls faster than that. Historical daily bars barely move, so they
# are held far longer. Fundamentals change only when a company reports, so a
# day is plenty and saves a lot of requests.
CACHE_TTL_QUOTE = 60
CACHE_TTL_HISTORY_DAILY = 3600        # 1 hour
CACHE_TTL_HISTORY_INTRADAY = 300      # 5 minutes
CACHE_TTL_FUNDAMENTALS = 86_400       # 24 hours
CACHE_TTL_MARKET_CONTEXT = 300        # 5 minutes

# ============================================================================
# STOCK UNIVERSE
# ============================================================================
# The official security masters are downloaded on demand and cached locally. They
# change when an exchange admits, suspends or delists a company, which is rare -
# so the file is refreshed by hand rather than on a timer. Fetching it on every
# search or page load would be both rude to the exchange and pointless.
UNIVERSE_FILE = "stock_universe.json"

#: Bumped when the saved universe's shape changes, so a file written by a different
#: build is refused rather than misread.
UNIVERSE_SCHEMA_VERSION = 1

#: How old a saved universe may get before the UI calls it stale. Exchanges change
#: their lists slowly; a master that has not been refreshed in a fortnight is worth
#: flagging, not worth discarding.
UNIVERSE_STALE_DAYS = 14

#: A result window, never the whole universe. Several thousand listings must not be
#: serialised into one response, because the browser would then hold the entire
#: stock directory in memory and in the DOM.
UNIVERSE_SEARCH_LIMIT = 20
UNIVERSE_SEARCH_MAX = 100

#: Seconds to allow one exchange file. Generous, because these are multi-megabyte
#: downloads on a home connection, and a timeout that fires mid-download would
#: discard the whole thing.
UNIVERSE_FETCH_TIMEOUT = 90

# Prune cache files older than this on startup, so `cache/` cannot grow
# without bound on a machine nobody is going to tidy by hand.
CACHE_MAX_AGE_DAYS = 30

# Serve from cache only and never touch the network. Useful on a train, and
# essential for running the test suite without burning API quota.
#   set NEXUS_OFFLINE=1
OFFLINE_MODE = os.getenv("NEXUS_OFFLINE", "0").lower() in ("1", "true", "yes")

# How often the watchlist and portfolio may re-fetch prices when their timer is
# on. Deliberately slow: this is a research tool on a 4 GB laptop, and a
# one-second polling loop spends CPU repainting a table nobody is watching. A
# refresh interval is a cost, not a feature. Overridable, but never below 60s.
WATCHLIST_REFRESH_SECONDS = 60

# Horizon a screen opens on before the user picks one.
DEFAULT_HORIZON = "swing"

# Hard cap on how much price history a single chart request may return. Beyond a
# couple of thousand bars the chart is sub-pixel detail and the payload is a few
# megabytes, which is memory this machine does not have to spare.
MAX_CHART_BARS = 2000


# ============================================================================
# AI LAYER  (remote, explanation only)
# ============================================================================
# WHAT THIS IS FOR
# ----------------
# Turning NEXUS's own findings into plain English. That is the whole job.
#
# WHAT IT IS NOT ALLOWED TO DO
# ----------------------------
# It never computes a number, it never supplies market data, and its output is
# never used as an input to anything. A language model is good at phrasing and
# bad at arithmetic, and a plausible-sounding wrong number is far more dangerous
# than no number at all. The enforcement is structural, not a note in a prompt:
# the model is sent prose only, and `analysis/ai_explainer.py` verifies every
# figure in the reply against the figures NEXUS already computed.
#
# WHY IT IS OFF BY DEFAULT
# ------------------------
# It costs money and it sends a summary of your analysis to a third party.
# Neither should happen because a flag was left on by accident.
#   set NEXUS_AI=1
AI_ENABLED = os.getenv("NEXUS_AI", "0").lower() in ("1", "true", "yes")

# The NAME of the environment variable holding the key, never the key itself.
# The key is read from the environment at call time so it never touches disk, a
# config file, or this repository.
AI_API_KEY_ENV = os.getenv("NEXUS_AI_KEY_ENV", "NEXUS_AI_API_KEY")

# Any OpenAI-compatible /chat/completions endpoint. That covers OpenAI, Groq,
# Together, Fireworks, an enterprise gateway, or a LAN model server such as
# Ollama or LM Studio, which is worth knowing on a machine where a hosted API is
# not an option. Whatever it points at, the model runs in a SEPARATE process -
# NEXUS itself loads no weights and needs no GPU.
AI_BASE_URL = os.getenv("NEXUS_AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
AI_MODEL = os.getenv("NEXUS_AI_MODEL", "gpt-4o-mini")

# Short, because this is a local tool and the analysis next to it is already
# correct without the prose. A user should never wait on a language model to see
# a number NEXUS computed itself.
AI_TIMEOUT_SECONDS = 20

# Both bounded, so a long analysis cannot turn into an unbounded bill. The
# limits are low because the job is a few sentences of explanation.
AI_MAX_OUTPUT_TOKENS = 400
AI_MAX_BRIEF_CHARS = 4000

# Short TTL on cached explanations. Same symbol and horizon within a few minutes
# is the same question, and re-asking should not re-bill.
AI_CACHE_TTL_SECONDS = 900


# ============================================================================
# USER SETTINGS
# ============================================================================
# Every value here can be overridden at startup from `storage/settings.json`,
# written by the Settings screen. The spec is the single source of truth: the
# loader, the validation, the API and the form are all driven from it, so a
# setting cannot exist in one place and not another.
#
# WHY SETTINGS ARE APPLIED AT IMPORT, NOT ON SAVE
# -----------------------------------------------
# Most modules do `from config import SLIPPAGE_RATE`, which captures the value at
# import time. Mutating `cfg.SLIPPAGE_RATE` later would therefore change nothing
# for any of them, and a settings screen that appeared to work while changing
# nothing would be worse than no screen. Applying the overrides here - at import,
# before anything else reads them - is the only place it genuinely takes effect.
#
# The consequence is honest rather than hidden: a change needs a restart, and
# the Settings screen says so on the button.
#
# Each entry maps to the config variable it replaces. Nothing outside this table
# can be set - there is deliberately no arbitrary-override path, because a
# settings file that can write any attribute of this module is a settings file
# that can break the application in ways nobody can diagnose later.
SETTINGS_FILE = Path(__file__).resolve().parent / "storage" / "settings.json"

# Each entry maps to the config variable it replaces. Nothing outside this table
# can be set - there is deliberately no arbitrary-override path, because a
# settings file that can write any attribute of this module is a settings file
# that can break the application in ways nobody can diagnose later.
#
# `scale` exists because some settings are far friendlier to enter as a
# percentage than as a fraction, and getting that conversion wrong is silent:
# `RISK_PER_TRADE_PCT` is a fraction, so a user typing "2" for two percent would
# otherwise have it silently rejected as out of range. Bounds always apply to the
# value AS STORED - the one the user typed - so the help text and the validation
# are talking about the same number.
SETTINGS_SPEC: dict[str, dict] = {
    "auto_refresh_seconds": {
        "target": "WATCHLIST_REFRESH_SECONDS", "kind": int,
        "default": 60, "min": 60, "max": 3600, "scale": 1,
        "label": "Auto-refresh interval",
        "help": ("How often the watchlist and portfolio re-fetch prices when their "
                 "timer is on. The floor is 60 seconds and cannot be lowered: on a "
                 "4 GB laptop a fast loop spends real time repainting a table "
                 "nobody is looking at. Off by default - refresh stays manual."),
    },
    "default_horizon": {
        "target": "DEFAULT_HORIZON", "kind": str,
        "default": "swing", "choices": ("jobbing", "intraday", "swing", "positional", "long_term"),
        "label": "Default horizon",
        "help": "The horizon a screen opens on.",
    },
    "risk_per_trade": {
        "target": "RISK_PER_TRADE_PCT", "kind": float,
        # A FRACTION, stored and displayed as one: 0.02 means 2%.
        #
        # This was `risk_per_trade_percent` with `scale: 0.01`, so the form
        # showed 2, the file held 2, and the config variable ended up 0.02. Two
        # representations for one number, and the Trade Setup screen used a
        # THIRD (a percent field divided by 100 on the way to the API). All three
        # are now the same fraction, end to end.
        #
        # The old key is still accepted on read and migrated, so a settings file
        # written before this change keeps the value the user chose rather than
        # silently reverting to the default.
        "default": 0.02, "min": 0.001, "max": 0.10, "scale": 1,
        "label": "Risk per trade",
        "help": ("A fraction of capital: 0.02 means 2%. Used only for the "
                 "position-size arithmetic on the trade-setup screen. NEXUS holds no "
                 "money and cannot place an order. Above 0.10 the arithmetic stops "
                 "being risk control."),
    },
    "default_capital": {
        "target": "INITIAL_CAPITAL", "kind": float,
        "default": 100_000.0, "min": 10_000.0, "max": 100_000_000.0, "scale": 1,
        "label": "Starting capital (Rs)",
        "help": ("Used for backtests and position sizing. It is your figure, not a "
                 "recommendation of what you should trade with."),
    },
    "ai_enabled": {
        "target": "AI_ENABLED", "kind": bool, "default": False,
        "label": "AI explanations",
        "help": ("Sends a summary of the analysis to the model endpoint below. It "
                 "costs money and sends your analysis to a third party, so it is "
                 "off unless you turn it on. The API key must be in the "
                 "environment variable named below - NEXUS never writes a key to disk."),
    },
    "ai_base_url": {
        "target": "AI_BASE_URL", "kind": str, "default": "https://api.openai.com/v1",
        "label": "Model endpoint",
        "help": ("Any OpenAI-compatible /chat/completions URL. A hosted provider, "
                 "an enterprise gateway, or a model server on your own machine."),
    },
    "ai_model": {
        "target": "AI_MODEL", "kind": str, "default": "gpt-4o-mini",
        "label": "Model name",
        "help": "Whatever your endpoint accepts. NEXUS sends it without validating it.",
    },
    "ai_key_env": {
        "target": "AI_API_KEY_ENV", "kind": str, "default": "NEXUS_AI_API_KEY",
        # Guards against the obvious mistake: a user reading "Key environment
        # variable" and pasting their actual key into the box. Without this the
        # key would be written to disk in plain text - the one thing this whole
        # layer promises never happens. A real variable name is upper-case
        # letters, digits and underscores; a key contains dashes, dots or is far
        # too long, so it is rejected with a message that says what went wrong.
        "pattern": r"^[A-Za-z_][A-Za-z0-9_]{1,63}$",
        "pattern_hint": ("This must be the NAME of the variable, like NEXUS_AI_API_KEY - "
                         "not the key itself. NEXUS never writes a key to disk."),
        "label": "Key environment variable",
        "help": ("The NAME of the variable holding the key, not the key. The value "
                 "itself is never stored, displayed or logged."),
    },
    "offline_mode": {
        "target": "OFFLINE_MODE", "kind": bool, "default": False,
        "label": "Offline mode",
        "help": ("Serve from cache only and never touch the network. Useful on a "
                 "train. This also disables the AI layer, because that is a network "
                 "call too."),
    },
    "max_chart_bars": {
        "target": "MAX_CHART_BARS", "kind": int,
        "default": 2000, "min": 100, "max": 5000, "scale": 1,
        "label": "Maximum bars per chart",
        "help": ("A cap on how much price history one request may return. Past "
                 "roughly two thousand bars the chart is sub-pixel detail and a "
                 "large payload, so raising this rarely helps."),
    },
}

#: setting name -> entry, for reading the settings FILE.
_BY_NAME = dict(SETTINGS_SPEC)

#: config variable -> entry, for deciding what may be written to this module.
_BY_TARGET = {entry["target"]: entry for entry in SETTINGS_SPEC.values()}


def _coerce(name: str, raw):
    """
    Validate one stored value, returning the value to write or None to reject.

    Rejects rather than coerces where coercion would hide a mistake: "yes" is not
    a boolean, and a file saying `"auto_refresh_seconds": "sixty"` has been edited
    by hand and should be reported rather than guessed at.
    """
    spec = _BY_NAME.get(name)
    if spec is None:
        return None
    kind = spec["kind"]

    try:
        if kind is bool:
            # Not `bool(raw)`: that would turn "no" into True and 0 into True.
            if not isinstance(raw, bool):
                return None
            value = raw
        elif kind is int:
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return None
            value = int(raw)
        elif kind is float:
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return None
            value = float(raw)
        else:
            if not isinstance(raw, str):
                return None
            value = raw.strip()
            if not value:
                return None
            pattern = spec.get("pattern")
            if pattern is not None and not re.match(pattern, value):
                return None
    except (TypeError, ValueError):
        return None

    choices = spec.get("choices")
    if choices is not None and value not in choices:
        return None

    low, high = spec.get("min"), spec.get("max")
    if kind is not str and low is not None and not (low <= value <= high):
        return None

    scale = spec.get("scale", 1)
    if kind is bool:
        # Before the scale. `True * 1` is 1, which would silently turn a
        # boolean setting into an integer that happens to be truthy - the kind of
        # bug that works until it does not.
        return value
    return int(value * scale) if kind is int and scale != 1 else value * scale


#: Retired setting name -> (TARGET VARIABLE, multiplier). Read-only migration; the
#: user is told it happened rather than having a value changed in silence.
#:
#: The destination is the config VARIABLE, not the setting name. Those differ -
#: the setting `risk_per_trade` writes `RISK_PER_TRADE_PCT` - and using the setting
#: name here created a brand-new module global that nothing reads, so the
#: migration appeared to work and changed nothing.
#:
#: Defined BEFORE `_load_settings_overrides()` is called at module level, because
#: the loader reads it. Putting it after would be a NameError at import.
_MIGRATED_SETTINGS = {
    "risk_per_trade_percent": ("RISK_PER_TRADE_PCT", 0.01),
}


def _load_settings_overrides() -> tuple[dict, list[str]]:
    """
    Read the settings file and return (overrides, problems).

    Never raises. A settings file that cannot be read or parsed is ignored, and
    the reason is returned so the Settings screen can say what happened instead of
    silently showing defaults as though they were the user's choices.
    """
    import json

    try:
        if not SETTINGS_FILE.exists():
            return {}, []
        # utf-8-sig, not utf-8. Notepad, PowerShell's `Set-Content -Encoding
        # utf8` and Excel all write a BOM by default on Windows, and a plain
        # utf-8 read raises on the first one. That is not an edge case here - it
        # is what happens when a user opens the file to change one number - and it
        # would silently discard every setting they edited.
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {}, [f"The settings file could not be read: {exc}"]

    if not isinstance(raw, dict):
        return {}, ["The settings file is not a JSON object."]

    overrides: dict = {}
    problems: list[str] = []
    for name, value in raw.items():
        spec = _BY_NAME.get(name)
        if spec is None:
            # `risk_per_trade_percent` was a percent with a 0.01 scale; the
            # setting is now a fraction stored as one. Migrating rather than
            # rejecting, so a file written before the change keeps the value the
            # user actually chose instead of silently reverting to the default -
            # and the rewrite means it is only ever done once.
            migrated = _MIGRATED_SETTINGS.get(name)
            if migrated is not None and isinstance(value, (int, float)) \
                    and not isinstance(value, bool):
                overrides[migrated[0]] = float(value) * migrated[1]
                problems.append(
                    f"'{name}' is no longer a setting; it was read as "
                    f"{migrated[0]} = {overrides[migrated[0]]:g}."
                )
                continue
            problems.append(f"'{name}' is not a setting NEXUS knows. Ignored.")
            continue
        coerced = _coerce(name, value)
        if coerced is None:
            problems.append(
                f"'{name}' has an unusable value {value!r}. Ignored."
            )
            continue
        overrides[spec["target"]] = coerced
    return overrides, problems


# The module-level application follows.


_OVERRIDES, SETTINGS_PROBLEMS = _load_settings_overrides()

# Applied last, so anything reading a config value after this import sees the
# user's setting rather than the default.
for _variable, _value in _OVERRIDES.items():
    globals()[_variable] = _value

# The refresh floor is a design constraint, not a preference: the Settings screen
# offers to raise it and cannot offer to lower it. Clamped here so a hand-edited
# file cannot reintroduce the one-second loop the floor exists to prevent.
WATCHLIST_REFRESH_SECONDS = max(60, int(WATCHLIST_REFRESH_SECONDS))

# Kept in sync with the horizons module without importing it, which would be
# circular - horizons imports config.
VALID_HORIZONS = ("jobbing", "intraday", "swing", "positional", "long_term")
if DEFAULT_HORIZON not in VALID_HORIZONS:
    DEFAULT_HORIZON = "swing"


# ============================================================================
# OUTPUT
# ============================================================================
VERBOSE = os.getenv("TRADING_VERBOSE", "1") not in ("0", "false", "False")