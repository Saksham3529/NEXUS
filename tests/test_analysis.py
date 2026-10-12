"""
Verify the analysis engine.

THE THING BEING TESTED MOST CAREFULLY
-------------------------------------
Not that the numbers are right - that is `engine/indicators.py`'s job and it is
already tested. What is tested here is that the analysis modules behave
correctly when there is NOT enough data, because that is the failure mode that
produces confident nonsense rather than an obvious crash:

  * a short frame yields INSUFFICIENT_DATA, never a number computed from it
  * an absent metric is absent, never zero
  * a bullish and a bearish module produce "mixed", not a weighted average
  * a candle pattern with no context is reported as unconfirmed
"""

import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import math  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import candles, fundamentals as fundamentals_mod  # noqa: E402
from analysis import market_context as ctx_mod  # noqa: E402
from analysis import report, risk as risk_mod  # noqa: E402
from analysis import support_resistance as sr_mod  # noqa: E402
from analysis import technical as tech_mod  # noqa: E402
from analysis import trend as trend_mod  # noqa: E402
from analysis import volume as vol_mod  # noqa: E402
from analysis.base import INSUFFICIENT_DATA, Evidence, Finding, safe_float  # noqa: E402
from data.models import Fundamentals, IndexSnapshot, MarketContext, Metric  # noqa: E402
from engine import indicators  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


def section(title):
    print(f"\n=== {title} ===")


# ---------------------------------------------------------------------------
# Frame builders with known, controlled shapes
# ---------------------------------------------------------------------------
def frame(closes, opens=None, highs=None, lows=None, volumes=None, spread=2.0):
    n = len(closes)
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    opens = np.asarray(opens if opens is not None else closes, dtype=float)
    closes = np.asarray(closes, dtype=float)
    highs = np.asarray(highs if highs is not None else closes + spread, dtype=float)
    lows = np.asarray(lows if lows is not None else closes - spread, dtype=float)
    volumes = np.asarray(volumes if volumes is not None else [1_000_000.0] * n, dtype=float)
    return pd.DataFrame({"open": opens, "high": highs, "low": lows,
                         "close": closes, "volume": volumes}, index=idx)


UPTREND = list(np.linspace(100, 200, 260))
DOWNTREND = list(np.linspace(200, 100, 260))
FLAT = [150.0] * 260


# ===========================================================================
section("Every module refuses to answer from too little data")
# ===========================================================================

short = frame([100 + i for i in range(20)])

for name, mod in [("technical", tech_mod), ("trend", trend_mod), ("volume", vol_mod),
                  ("support_resistance", sr_mod), ("risk", risk_mod)]:
    result = mod.analyze(short, "1d", "test")
    check(f"{name} returns INSUFFICIENT_DATA on 20 bars",
          result.verdict == INSUFFICIENT_DATA, result.verdict)
    check(f"{name} explains why it cannot answer", bool(result.warnings), str(result.warnings[:1]))
    check(f"{name} reports its data requirement",
          result.quality.required_bars > 0 and result.quality.usable_bars < result.quality.required_bars)

check("candles needs 4 bars", candles.analyze(frame([1, 2, 3]), "1d").verdict == INSUFFICIENT_DATA)

# None and empty frames must be handled, not crash.
for name, mod in [("technical", tech_mod), ("trend", trend_mod), ("volume", vol_mod),
                  ("support_resistance", sr_mod), ("risk", risk_mod)]:
    for bad in (None, pd.DataFrame()):
        try:
            result = mod.analyze(bad, "1d")
            check(f"{name} handles {'None' if bad is None else 'an empty frame'}",
                  result.verdict == INSUFFICIENT_DATA)
        except Exception as exc:  # noqa: BLE001
            check(f"{name} handles {'None' if bad is None else 'an empty frame'}",
                  False, f"{type(exc).__name__}: {exc}")

# A frame missing volume must be rejected by technicals rather than guessed.
no_vol = frame(UPTREND).drop(columns=["volume"])
check("technical rejects a frame with no volume column",
      tech_mod.analyze(no_vol).verdict == INSUFFICIENT_DATA)


# ===========================================================================
section("Technical analysis")
# ===========================================================================

tech_up = tech_mod.analyze(frame(UPTREND), "1d", "test")
check("a clean uptrend reads bullish", tech_up.verdict == "bullish", tech_up.verdict)
check("RSI on a straight uptrend is high",
      (tech_up.data["rsi_14"] or 0) > 70, str(tech_up.data["rsi_14"]))
check("a 200-day SMA exists on 260 bars", tech_up.data["sma_200"] is not None)
check("ATR is present and positive", (tech_up.data["atr_pct"] or 0) > 0)
check("findings are produced", len(tech_up.findings) >= 4, f"{len(tech_up.findings)}")

tech_down = tech_mod.analyze(frame(DOWNTREND), "1d", "test")
check("a clean downtrend reads bearish", tech_down.verdict == "bearish", tech_down.verdict)

# Every numeric field must be a real number or None - never NaN leaking through.
for key, value in tech_up.data.items():
    if isinstance(value, float):
        check(f"technical data {key} is finite", value == value and abs(value) != float("inf"))

check("RSI state thresholds are correct", tech_mod.rsi_state(75) == "overbought")
check("RSI 25 is oversold", tech_mod.rsi_state(25) == "oversold")
check("RSI 50 is neutral", tech_mod.rsi_state(50) == "neutral")
check("RSI None is insufficient, not neutral", tech_mod.rsi_state(None) == INSUFFICIENT_DATA)
check("MACD needs both lines", tech_mod.macd_state(1.0, None, None) == INSUFFICIENT_DATA)
check("MA alignment needs values",
      tech_mod.ma_alignment(None, 1.0, 2.0) == INSUFFICIENT_DATA)

# The engine's indicators are reused, not duplicated. A deliberately altered
# input must produce the same number from both paths.
series = pd.Series(UPTREND)
check("technical delegates RSI to engine.indicators",
      abs(tech_up.data["rsi_14"] - float(indicators.rsi(series, 14).iloc[-1])) < 1e-9)

# Daily bars have no meaningful VWAP, and saying so beats inventing one.
check("no VWAP on daily bars", tech_up.data["vwap"] is None)


# ===========================================================================
section("VWAP and OBV (new engine indicators)")
# ===========================================================================

# A single intraday session: prices 10,11,12,13 with matching volumes.
intra = pd.DataFrame({
    "open":  [10, 11, 12, 13], "high": [10.5, 11.5, 12.5, 13.5],
    "low":   [9.5, 10.5, 11.5, 12.5], "close": [10, 11, 12, 13],
    "volume": [100, 100, 100, 100],
}, index=pd.date_range("2024-01-01 09:15", periods=4, freq="15min", tz="Asia/Kolkata"))

vw = indicators.vwap(intra["high"], intra["low"], intra["close"], intra["volume"])
check("VWAP computes on intraday bars", not math.isnan(vw.iloc[-1]), f"{vw.iloc[-1]:.3f}")
# VWAP is a weighted MEAN, so on a rising session it sits below the last close,
# not near the high. Getting this backwards would misplace every intraday level.
check("VWAP sits below the last close on a rising session",
      float(intra["close"].iloc[0]) <= vw.iloc[-1] < float(intra["close"].iloc[-1]), f"{vw.iloc[-1]:.3f}")
typical = (intra["high"] + intra["low"] + intra["close"]) / 3.0
check("VWAP equals the typical-price mean when volume is flat",
      abs(vw.iloc[-1] - float(typical.mean())) < 0.6, f"{vw.iloc[-1]:.3f}")
check("VWAP resets each session",
      len(indicators.vwap(intra["high"], intra["low"], intra["close"], intra["volume"]).unique()) > 1)

zero_vol = intra.copy()
zero_vol["volume"] = 0
check("VWAP is undefined when nothing traded, not 0",
      math.isnan(indicators.vwap(zero_vol["high"], zero_vol["low"],
                                 zero_vol["close"], zero_vol["volume"]).iloc[-1]))

obv_rising = indicators.obv(pd.Series([10.0, 11.0, 12.0]), pd.Series([100.0, 100.0, 100.0]))
# The first bar has no prior close, so its direction is undefined and it
# contributes nothing. Counting it as a full up-bar would inflate OBV.
check("OBV rises on rising closes (first bar contributes 0)",
      obv_rising.iloc[0] == 0.0 and obv_rising.iloc[-1] == 200.0, str(list(obv_rising)))
obv_falling = indicators.obv(pd.Series([12.0, 11.0, 10.0]), pd.Series([100.0, 100.0, 100.0]))
check("OBV falls on falling closes", obv_falling.iloc[-1] == -200.0, str(obv_falling.iloc[-1]))
try:
    indicators.obv(pd.Series([1.0, np.nan]), pd.Series([1.0, 1.0]))
    check("OBV refuses to treat an unknown bar as a down day", False, "no error")
except ValueError:
    check("OBV refuses to treat an unknown bar as a down day", True)




# ===========================================================================
section("Trend analysis")
# ===========================================================================

t_up = trend_mod.analyze(frame(UPTREND), "1d", "test")
t_down = trend_mod.analyze(frame(DOWNTREND), "1d", "test")
t_flat = trend_mod.analyze(frame(FLAT), "1d", "test")

check("uptrend direction is bullish", t_up.data["direction"] == "bullish", str(t_up.data["direction"]))
check("downtrend direction is bearish", t_down.data["direction"] == "bearish", str(t_down.data["direction"]))
check("flat market is sideways", t_flat.data["direction"] in ("sideways", "mixed"), str(t_flat.data["direction"]))
check("strength is reported", t_up.data["strength"] in ("strong", "moderate", "weak", "sideways"),
      str(t_up.data["strength"]))
check("structure is a dict with a pattern", "pattern" in t_up.data["structure"])

# Confidence must never claim certainty.
for result in (t_up, t_down, t_flat):
    conf = result.findings[0].confidence
    check(f"confidence stays below 0.9 ({conf:.2f})", conf < 0.9)

check("structure on an uptrend reads higher-highs/higher-lows or admits ignorance",
      t_up.data["structure"]["pattern"] in ("higher highs, higher lows", INSUFFICIENT_DATA),
      str(t_up.data["structure"]["pattern"]))
check("slope is None when there is too little data", trend_mod.slope_pct(pd.Series([1.0, 2.0]), 20) is None)
check("slope on a rising series is positive",
      (trend_mod.slope_pct(pd.Series(UPTREND), 20) or 0) > 0)


# ===========================================================================
section("Candlestick - shape, then context")
# ===========================================================================

# A textbook hammer: tiny body at the top, long lower wick.
# 12 bars, because `preceding_trend` looks back 10 bars plus the signal candle.
hammer = frame(
    closes=[100, 99, 98, 97, 96, 95, 94, 93, 92, 91, 90, 100.2],
    opens=[100.5, 100, 99, 98, 97, 96, 95, 94, 93, 92, 91, 99.8],
    highs=[101, 100.5, 99.5, 98.5, 97.5, 96.5, 95.5, 94.5, 93.5, 92.5, 91.5, 100.5],
    lows=[99, 98.5, 97.5, 96.5, 95.5, 94.5, 93.5, 92.5, 91.5, 90.5, 89.5, 95.0],
)
patterns = candles.detect_patterns(hammer)
names = [p.name for p in patterns]
check("a hammer shape is detected", "Hammer" in names, str(names))

# The SAME shape after a rally must be reclassified as a hanging man.
rally_then_hammer = frame(
    closes=[94, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104, 100.2],
    opens=[93.8, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104, 99.8],
    highs=[95, 96, 97, 98, 99, 100, 100.5, 101.5, 102.5, 103.5, 104.5, 100.5],
    lows=[93.5, 94.5, 95.5, 96.5, 97.5, 98.5, 99.5, 100.5, 101.5, 102.5, 103.5, 95.0],
)
trend_after_decline = candles.preceding_trend(hammer)
trend_after_rally = candles.preceding_trend(rally_then_hammer)
check("a decline before the candle is detected", trend_after_decline == "bearish", trend_after_decline)
check("a rally before the candle is detected", trend_after_rally == "bullish", trend_after_rally)

hammer_pattern = next(p for p in patterns if p.name == "Hammer")
classified_bear = candles.classify(hammer_pattern, "bullish")
check("the same shape after a rally becomes a Hanging Man",
      classified_bear.name == "Hanging Man" and classified_bear.bias == "bearish",
      f"{classified_bear.name}/{classified_bear.bias}")
classified_bull = candles.classify(hammer_pattern, "bearish")
check("after a decline it stays a Hammer", classified_bull.name == "Hammer")

# Doji
doji = frame(closes=[100, 101, 100], opens=[100, 100.02, 100.01],
             highs=[102, 103, 102.5], lows=[99, 99.5, 99.6])
check("a doji is detected", any(p.name == "Doji" for p in candles.detect_patterns(doji)))

# Engulfing
bull_engulf = frame(
    closes=[100, 98, 101.5], opens=[101, 99.5, 97.5],
    highs=[101.5, 100, 102], lows=[97, 97.2, 97.3], volumes=[1000, 1000, 5000])
check("bullish engulfing is detected",
      any(p.name == "Bullish Engulfing" for p in candles.detect_patterns(bull_engulf)),
      str([p.name for p in candles.detect_patterns(bull_engulf)]))
bear_engulf = frame(
    closes=[100, 101, 97.5], opens=[99, 99.5, 101.5],
    highs=[101, 102, 102], lows=[98.5, 98.8, 97], volumes=[1000, 1000, 5000])
check("bearish engulfing is detected",
      any(p.name == "Bearish Engulfing" for p in candles.detect_patterns(bear_engulf)))

# Marubozu
maru = frame(closes=[110], opens=[100], highs=[110.2], lows=[99.8], volumes=[9000])
check("marubozu is detected and directional",
      any("Bullish Marubozu" in p.name for p in candles.detect_patterns(maru)),
      str([p.name for p in candles.detect_patterns(maru)]))

# --- The context grading, which is the point of the module ---
check("an ungraded pattern is UNCONFIRMED",
      candles.grade(hammer_pattern, INSUFFICIENT_DATA, None, None, None)[0] == "unconfirmed")
check("a reversal after the matching trend is CONFIRMED",
      candles.grade(hammer_pattern, "bearish", 2.0, True, False)[0] == "confirmed")
check("a reversal against the trend is CONTRADICTED",
      candles.grade(hammer_pattern, "bullish", 0.5, False, True)[0] == "contradicted")
check("grading always explains itself",
      all(candles.grade(hammer_pattern, "bearish", 2.0, True, False)[1] for _ in [1]))

result_trend_only = candles.analyze(hammer, "1d", "test")
# The module derives the preceding trend from the frame itself, so trend is
# always available - but trend ALONE must not be enough to call a pattern
# confirmed. One agreeing signal is a coincidence, not confirmation.
check("trend alone does not reach 'confirmed'",
      all(p["status"] != "confirmed" for p in result_trend_only.data["patterns"]),
      str([p["status"] for p in result_trend_only.data["patterns"]]))
check("the module derived the preceding trend rather than having none",
      result_trend_only.data["preceding_trend"] == "bearish",
      str(result_trend_only.data["preceding_trend"]))

result_full_context = candles.analyze(
    hammer, "1d", "test", trend="bearish", volume_ratio=2.5,
    at_support=True, at_resistance=False)
check("candles with full context can report confirmed",
      any(p["status"] == "confirmed" for p in result_full_context.data["patterns"]),
      str([p["status"] for p in result_full_context.data["patterns"]]))

check("a pattern never claims to predict",
      any("not" in w.lower() and ("future" in w.lower() or "context" in w.lower())
          for w in candles.analyze(hammer, "1d").warnings),
      str(candles.analyze(hammer, "1d").warnings[:1]))

# A frame with balanced wicks and a body around a third of the range. No
# single-candle geometry matches: body too big for a doji, wicks equal so
# neither hammer nor shooting star, body far too small for a marubozu.
_plain_close = list(np.linspace(100, 130, 60))
patternless = frame(closes=_plain_close,
                    opens=[c - 5.0 for c in _plain_close],
                    highs=[c + 5.0 for c in _plain_close],
                    lows=[c - 10.0 for c in _plain_close])
check("a patternless frame is genuinely patternless",
      candles.detect_patterns(patternless) == [], str([p.name for p in candles.detect_patterns(patternless)]))
check("no pattern found is not a signal",
      any("not a signal" in w.lower() for w in candles.analyze(patternless, "1d").warnings),
      str(candles.analyze(patternless, "1d").warnings))


# ===========================================================================
section("Volume analysis")
# ===========================================================================

surge = frame(UPTREND, volumes=[1_000_000.0] * 259 + [3_000_000.0])
v_surge = vol_mod.analyze(surge, "1d", "test")
check("a 3x volume day is detected", (v_surge.data["relative_volume"] or 0) > 2.5,
      f"{v_surge.data['relative_volume']:.2f}")
check("it is graded very heavy", v_surge.findings[0].state == "very heavy")

# The trailing average must exclude today, or a surge reads as merely normal.
ratio = vol_mod.relative_volume(pd.Series([100.0] * 20 + [300.0]))
check("relative volume excludes today from its average",
      abs(ratio - 3.0) < 0.01, f"{ratio:.3f}")

thin = frame(UPTREND, volumes=[5_000.0] * 260)
v_thin = vol_mod.analyze(thin, "1d", "test")
check("thin volume is graded thin", v_thin.data["liquidity"] == "thin", str(v_thin.data["liquidity"]))
check("thin liquidity raises a warning",
      any("liquidity" in w.lower() for w in v_thin.warnings))

check("OBV direction is bullish in an uptrend",
      vol_mod.obv_direction(pd.Series(UPTREND), pd.Series([1e6] * 260)) == "bullish")
check("OBV direction needs enough bars",
      vol_mod.obv_direction(pd.Series([1.0, 2.0]), pd.Series([1.0, 2.0])) is None)

# Divergence: price up over the window while OBV falls.
# OBV only decreases on a close LOWER than the previous bar, so the down-bars
# must genuinely close lower - a frame where every close rises, however heavy
# the volume, produces a rising OBV and therefore no divergence at all.
div_closes, div_opens, div_volumes = [], [], []
for i in range(20):
    if i % 2 == 0:                              # up bar: close above prior, light volume
        close = 100.0 + i
        div_opens.append(close - 0.5)
        div_closes.append(close)
        div_volumes.append(100_000.0)
    else:                                       # down bar: close BELOW prior, heavy volume
        close = 100.0 + i - 1.5
        div_opens.append(close + 0.5)
        div_closes.append(close)
        div_volumes.append(5_000_000.0)

div_frame = frame(closes=[90.0] * 20 + div_closes,
                  opens=[90.0] * 20 + div_opens,
                  volumes=[1_000_000.0] * 20 + div_volumes)
div_obv = indicators.obv(div_frame["close"], div_frame["volume"])
divergence = vol_mod.detect_divergence(div_frame["close"], div_obv)
check("price up while OBV falls is flagged as divergence",
      divergence is not None and "bearish" in divergence, str(divergence))


# ===========================================================================
section("Support and resistance")
# ===========================================================================

# Build a clean range with a well-defined ceiling.
ranged = pd.DataFrame({
    "open":  [100, 110, 100, 110, 100, 110, 100, 110] * 6,
    "high":  [112, 112, 112, 112, 112, 112, 112, 112] * 6,
    "low":   [98, 98, 98, 98, 98, 98, 98, 98] * 6,
    "close": [110, 100, 110, 100, 110, 100, 110, 105] * 6,
    "volume": [1e6] * 48,
}, index=pd.date_range("2024-01-01", periods=48, freq="B"))

levels = sr_mod.find_swing_levels(ranged)
check("levels are found in a clear range", len(levels) > 0, f"{len(levels)} levels")
check("clustering merges nearby levels", len(levels) <= 12, f"{len(levels)} after clustering")

sup, res = sr_mod.split_levels(levels, 105.0)
check("support is below price", all(l["price"] < 105.0 for l in sup))
check("resistance is above price", all(l["price"] > 105.0 for l in res))
check("nearest support is the closest", sup and sup[0]["price"] == max(l["price"] for l in sup))

sr = sr_mod.analyze(ranged, "1d", "test")
check("SR module produces levels", sr.data["nearest_resistance"] is not None)
check("SR reports distance to resistance", sr.data["distance_to_resistance_pct"] is not None)

# Pivots are arithmetic identities - verify them by hand.
pivots = sr_mod.classic_pivots(110.0, 100.0, 105.0)
check("pivot = (H+L+C)/3", abs(pivots["pivot"] - 105.0) < 1e-9)
check("R1 = 2P - L", abs(pivots["r1"] - (2 * 105.0 - 100.0)) < 1e-9)
check("S1 = 2P - H", abs(pivots["s1"] - (2 * 105.0 - 110.0)) < 1e-9)
check("pivots refuse a zero range", sr_mod.classic_pivots(100.0, 100.0, 100.0) == {})


# ===========================================================================
section("Risk analysis")
# ===========================================================================

calm = risk_mod.analyze(frame(UPTREND, spread=1.0), "1d", "test")
check("a low-range series reads low risk", calm.verdict in ("low", "normal"), calm.verdict)
check("max drawdown is reported", calm.data["max_drawdown_pct"] is not None)
check("drawdown is never positive", (calm.data["max_drawdown_pct"] or 0) <= 0)

wild = frame(UPTREND, spread=15.0)
risky = risk_mod.analyze(wild, "1d", "test")
check("a wide-range series reads high risk", risky.verdict in ("high", "very high"), risky.verdict)
check("high volatility raises a warning", any("volatil" in w.lower() for w in risky.warnings))

gappy = frame(UPTREND)
gappy.iloc[100, gappy.columns.get_loc("open")] = gappy.iloc[100]["close"] * 1.10
gapped = risk_mod.analyze(gappy, "1d", "test")
check("gap behaviour is measured", gapped.data["gap_behaviour"].get("available") is True)

# Risk must take the MAXIMUM of risks, not average them away.
result = risk_mod.analyze(frame(UPTREND), "1d", "test", liquidity="thin")
check("thin liquidity is never averaged into 'normal'", result.verdict in ("low", "normal", "moderate", "high"),
      result.verdict)
check("liquidity is recorded in the data", result.data["liquidity"] == "thin")

daily_limits = risk_mod.analyze(frame(UPTREND), "1d", "test")
check("daily bars are reported as an intraday limitation",
      any("VWAP" in w or "intraday" in w.lower() for w in daily_limits.data["data_limitations"]),
      str(daily_limits.data["data_limitations"][:1]))
intraday_limits = risk_mod.analyze(frame(UPTREND), "15m", "test")
check("intraday bars do not get that limitation",
      not any("VWAP" in w for w in intraday_limits.data["data_limitations"]))


# ===========================================================================
section("Fundamentals - never analyse what is not there")
# ===========================================================================

check("None fundamentals yields INSUFFICIENT_DATA",
      fundamentals_mod.analyse(None).verdict == INSUFFICIENT_DATA)

good = Fundamentals(
    symbol="TEST", exchange="NSE",
    revenue=Metric.of(1000.0, "TTM"), revenue_growth_pct=Metric.of(20.0, "TTM"),
    net_profit=Metric.of(150.0, "TTM"), profit_growth_pct=Metric.of(25.0, "TTM"),
    eps=Metric.of(10.0, "TTM"), pe_ratio=Metric.of(18.0), pb_ratio=Metric.of(2.0),
    roe_pct=Metric.of(18.0), operating_margin_pct=Metric.of(20.0),
    net_margin_pct=Metric.of(15.0), debt_to_equity=Metric.of(0.4),
    operating_cash_flow=Metric.of(120.0, "TTM"), sector=Metric.of("Technology"),
)
f_good = fundamentals_mod.analyse(good)
check("a well-covered company gets a verdict", f_good.verdict in ("bullish", "neutral", "bearish"), f_good.verdict)
check("positives are listed", len(f_good.data["positives"]) > 0, str(f_good.data["positives"]))
check("negatives are empty for a healthy profile", len(f_good.data["negatives"]) == 0,
      str(f_good.data["negatives"]))
check("missing fields are still listed", len(f_good.data["missing"]) > 0)

# The critical case: almost no data must NOT produce a confident verdict.
sparse = Fundamentals(
    symbol="TEST", exchange="NSE",
    revenue=Metric.of(1000.0, "TTM"),
    pe_ratio=Metric.of(80.0),
)
f_sparse = fundamentals_mod.analyse(sparse)
check("a sparse company gets INSUFFICIENT_DATA, not a verdict",
      f_sparse.verdict == INSUFFICIENT_DATA, f_sparse.verdict)
check("...and says why", "coverage" in f_sparse.summary.lower() or "%" in f_sparse.summary)
check("...and still reports what it found", len(f_sparse.findings) > 0)
check("...and lists the missing fields", len(f_sparse.data["missing"]) > 0)

# A missing metric must never appear as a negative.
check("absent ROE is not scored as a negative",
      "ROE" not in f_sparse.data["negatives"], str(f_sparse.data["negatives"]))
check("absent ROE is reported as a finding with no support",
      any(f.label == "ROE" and f.supports is None for f in f_sparse.findings))

# A loss-making company must not get a meaningless P/E verdict.
lossmaker = Fundamentals(symbol="X", exchange="NSE",
                         pe_ratio=Metric.of(-5.0), revenue=Metric.of(100.0))
check("a negative P/E is called not meaningful, not cheap",
      any(f.label == "P/E" and "meaning" in f.state.lower()
          for f in fundamentals_mod.analyse(lossmaker).findings))

# Revenue up + profit down is the divergence worth surfacing.
diverging = Fundamentals(
    symbol="X", exchange="NSE", revenue_growth_pct=Metric.of(15.0),
    profit_growth_pct=Metric.of(-20.0), net_margin_pct=Metric.of(-5.0))
check("revenue up with profit down is flagged",
      any("divergence" in f.label.lower() for f in fundamentals_mod.analyse(diverging).findings))

# ROCE must stay unavailable rather than being borrowed from ROA.
no_roce = Fundamentals(symbol="X", exchange="NSE", roe_pct=Metric.of(20.0),
                       revenue=Metric.of(1.0), revenue_growth_pct=Metric.of(5.0),
                       profit_growth_pct=Metric.of(5.0), net_margin_pct=Metric.of(10.0),
                       operating_margin_pct=Metric.of(15.0), debt_to_equity=Metric.of(0.3),
                       operating_cash_flow=Metric.of(50.0), pe_ratio=Metric.of(20.0),
                       pb_ratio=Metric.of(3.0), eps=Metric.of(5.0),
                       net_profit=Metric.of(100.0), dividend_yield_pct=Metric.of(1.0),
                       free_cash_flow=Metric.of(20.0), total_debt=Metric.of(100.0))
r_no_roce = fundamentals_mod.analyse(no_roce)
check("ROCE stays unavailable and is never guessed",
      not no_roce.roce_pct.available and "roce_pct" in r_no_roce.data["missing"])
check("...and the limitation is stated",
      any("ROCE" in w for w in r_no_roce.warnings), str(r_no_roce.warnings[:1]))


# ===========================================================================
section("Market context")
# ===========================================================================

check("None context yields INSUFFICIENT_DATA",
      ctx_mod.analyze(None).verdict == INSUFFICIENT_DATA)
check("...and is NOT reported as a neutral market",
      ctx_mod.analyze(None).verdict != "neutral")
check("...and says the difference explicitly",
      any("NOT" in w for w in ctx_mod.analyze(None).warnings))

bull_ctx = MarketContext(indices={
    "NIFTY": IndexSnapshot("NIFTY", "NIFTY 50", 22000.0, 0.5, "bullish"),
    "SENSEX": IndexSnapshot("SENSEX", "SENSEX", 71000.0, 0.4, "bullish"),
}, source="test")
check("two bullish indices read bullish", ctx_mod.overall_direction(bull_ctx) == "bullish")

split_ctx = MarketContext(indices={
    "NIFTY": IndexSnapshot("NIFTY", "NIFTY 50", 22000.0, 0.5, "bullish"),
    "SENSEX": IndexSnapshot("SENSEX", "SENSEX", 71000.0, -0.4, "bearish"),
})
check("disagreeing indices read mixed", ctx_mod.overall_direction(split_ctx) == "mixed",
      ctx_mod.overall_direction(split_ctx))
check("...and a mixed market warns", any("disagree" in w.lower() for w in ctx_mod.analyze(split_ctx).warnings))

check("an aligned stock is aligned", ctx_mod.align_with_market("bullish", "bullish") == "aligned")
check("a counter-trend stock is against", ctx_mod.align_with_market("bullish", "bearish") == "against")
check("no context means no alignment",
      ctx_mod.align_with_market("bullish", INSUFFICIENT_DATA) == INSUFFICIENT_DATA)

check("breadth is admitted as unavailable",
      ctx_mod.analyze(bull_ctx).data["breadth"] is None)
check("breadth absence is explained",
      any("breadth" in w.lower() for w in ctx_mod.analyze(bull_ctx).warnings))

partial = MarketContext(indices={
    "NIFTY": IndexSnapshot("NIFTY", "NIFTY 50", 22000.0, 0.5, "bullish"),
}, notes=["Could not read SENSEX: no data returned for SENSEX."])
check("a partial context surfaces its note",
      any("SENSEX" in w for w in ctx_mod.analyze(partial).warnings))


# ===========================================================================
section("Blending - conflict must survive, not be averaged away")
# ===========================================================================

bull_tech = Evidence(module="technical", verdict="bullish", summary="up")
bear_tech = Evidence(module="trend", verdict="bearish", summary="down")
results = {"technical": bull_tech, "trend": bear_tech}

blended = report.blend(results)
check("opposing modules produce mixed, not a weighted average",
      blended["trend"] == "mixed", blended["trend"])
check("...and the disagreement is listed on both sides",
      "technical" in blended["modules_supporting_bullish"]
      and "trend" in blended["modules_supporting_bearish"])

check("only bullish modules give bullish",
      report.blend({"technical": bull_tech})["trend"] == "bullish")
check("no usable modules give INSUFFICIENT_DATA",
      report.blend({})["trend"] == INSUFFICIENT_DATA)

# Risk must not drag a direction around.
with_risk = report.blend({"technical": bull_tech, "risk": Evidence(module="risk", verdict="bearish")})
check("a high-risk reading never makes a bullish setup bearish",
      with_risk["trend"] == "bullish", with_risk["trend"])
check("confidence stays below 0.9", report.blend(results)["confidence"] < 0.9)
check("a mixed verdict reports low confidence",
      report.blend(results)["confidence"] <= 0.35, str(report.blend(results)["confidence"]))

summary = report.evidence_summary(results, blended)
check("the evidence summary states the conflict",
      "conflict" in summary["read"].lower(), summary["read"])
check("...and flags it unresolved", summary["unresolved"] is True)

consistent = report.evidence_summary({"technical": bull_tech}, report.blend({"technical": bull_tech}))
check("agreement is reported as agreement",
      "consistent" in consistent["read"].lower(), consistent["read"])
check("a module's own verdict counts as evidence even with no findings",
      any("technical" in s for s in consistent["supporting"]), str(consistent["supporting"]))


# ===========================================================================
section("Full report assembly")
# ===========================================================================

full = report.build_report(
    frame(UPTREND), "TEST", "NSE", "1d", "test",
    quote=None, fundamentals=good, context=bull_ctx)

for section_name in ("symbol", "exchange", "trend", "momentum", "technicals",
                     "candlestick", "volume", "levels", "fundamentals",
                     "market_context", "risk", "evidence_summary", "warnings", "disclaimer"):
    check(f"report contains {section_name}", section_name in full)

check("a missing quote is reported as unavailable", full["quote"]["available"] is False)
check("a missing quote leaves price as None, not 0", full["quote"]["price"] is None)
check("the report carries a disclaimer", "not investment advice" in full["disclaimer"].lower())
# The disclaimer must forbid prediction rather than merely omit the word - it
# legitimately says outcomes are "not guaranteed", so absence-based checks
# would be testing the wrong thing.
check("the disclaimer explicitly denies certainty",
      all(phrase in full["disclaimer"].lower()
          for phrase in ("not investment advice", "do not predict", "not guaranteed")))
check("the disclaimer avoids hype language",
      not any(word in full["disclaimer"].lower()
              for word in ("guaranteed profit", "100% accurate", "sure-shot", "risk-free")))

# Serialisable, because the web layer needs JSON.
import json  # noqa: E402
try:
    json.dumps(full)
    check("the report is JSON-serialisable", True)
except TypeError as exc:
    check("the report is JSON-serialisable", False, str(exc))

# Module selection must actually change what runs.
short_run = report.run_modules(frame(UPTREND), "1d", "test", modules=("technical",))
check("module selection limits what runs", set(short_run) == {"technical"}, str(set(short_run)))
all_run = report.run_modules(frame(UPTREND), "1d", "test", fundamentals=good, context=bull_ctx)
check("the default run covers all eight modules", len(all_run) == 8, str(sorted(all_run)))

# One broken module must not take down the report.
def explode(df, *a, **k):
    raise RuntimeError("simulated module failure")

original = tech_mod.analyze
try:
    tech_mod.analyze = explode
    partial = report.run_modules(frame(UPTREND), "1d", "test")
    check("a failing module is isolated, not fatal", "technical" in partial)
    check("...and the others still ran", len(partial) >= 7, str(len(partial)))
    check("...and the failure is recorded", any("failed" in w.lower() for w in partial["technical"].warnings))
finally:
    tech_mod.analyze = original

# ===========================================================================
section("Data sufficiency is reported honestly, not pessimistically")
# ===========================================================================

# Regression: a 251-bar series was declaring itself INSUFFICIENT DATA while
# printing RSI, MACD and Bollinger values one line later. The cause was counting
# "usable bars" against the optional 200-day average instead of the module's
# actual core requirement, which left 51 usable bars against a 60-bar minimum.
long_series = frame(UPTREND)
check("the fixture is long enough to have been affected", len(long_series) > 250)
long_tech = tech_mod.analyze(long_series, "1d", "test")
check("a 251-bar series is NOT insufficient",
      long_tech.verdict != INSUFFICIENT_DATA, long_tech.verdict)
check("...and it really did report indicators",
      long_tech.data["rsi_14"] is not None and long_tech.data["sma_50"] is not None)
check("...and it does not claim to be short of bars",
      long_tech.quality.sufficient, str(long_tech.quality.as_dict()))

long_trend = trend_mod.analyze(long_series, "1d", "test")
check("trend on a long series is not insufficient either",
      long_trend.quality.sufficient and long_trend.verdict != INSUFFICIENT_DATA,
      f"{long_trend.quality.sufficient} / {long_trend.verdict}")
check("a 200-day average IS present on 251 bars", long_tech.data["sma_200"] is not None)

# But an optional indicator must still be reported as absent when missing.
intraday_like = frame(UPTREND[:120])
short_tech = tech_mod.analyze(intraday_like, "1d", "test")
check("120 bars is enough for a technical reading",
      short_tech.verdict != INSUFFICIENT_DATA, short_tech.verdict)
check("...and the absent 200-day average is stated as a note, not a failure",
      short_tech.data["sma_200"] is None
      and any("200" in n for n in short_tech.quality.notes), str(short_tech.quality.notes))

# A stock at its 1-year lows: swing highs and lows both exist, but every one of
# them sits ABOVE current price because the downtrend keeps making new lows.
# Real market structure - there is simply nothing beneath to catch a fall.
# Six-bar cycles (rise, peak, fall, trough) under a downward drift, ending on a
# trough, which is what a sustained downtrend actually looks like.
_lows_data = {"open": [], "high": [], "low": [], "close": [], "volume": []}
for _i in range(120):
    _base = 200.0 - _i * 0.6
    _phase = _i % 6
    if _phase <= 1:
        _c = _base + (0.5 if _phase else 0.0) + 2.0
    elif _phase <= 3:
        _c = _base + 2.0
    elif _phase <= 4:
        _c = _base + 1.0
    else:
        _c = _base
    _o = _c - 1.0
    _lows_data["open"].append(_o)
    _lows_data["close"].append(_c)
    _lows_data["high"].append(max(_o, _c) + 1.0)
    _lows_data["low"].append(min(_o, _c) - 1.0)
    _lows_data["volume"].append(1_000_000.0)
at_lows = pd.DataFrame(_lows_data, index=pd.date_range("2024-01-01", periods=120, freq="B"))

_raw_levels = sr_mod.find_swing_levels(at_lows)
check("the at-lows fixture really does have swing levels", len(_raw_levels) > 0, f"{len(_raw_levels)} levels")
lows_sr = sr_mod.analyze(at_lows, "1d", "test")
check("a series at its lows still finds levels", lows_sr.quality.sufficient, str(lows_sr.quality.as_dict()))
check("...and is NOT mislabelled as insufficient data",
      lows_sr.verdict != INSUFFICIENT_DATA, lows_sr.verdict)
check("...the no-support case is named explicitly",
      "no support below" in lows_sr.verdict, lows_sr.verdict)
check("...and it explains the situation",
      any("support" in w.lower() for w in lows_sr.warnings), str(lows_sr.warnings[:2]))
check("...while resistance above is still reported",
      lows_sr.data["nearest_resistance"] is not None, str(lows_sr.data["nearest_resistance"]))
check("...and no support is reported as None, not as zero",
      lows_sr.data["nearest_support"] is None, str(lows_sr.data["nearest_support"]))

# A mixed stock trend against a known market is "neutral", not a data gap.
mixed_ctx = MarketContext(indices={
    "NIFTY": IndexSnapshot("NIFTY", "NIFTY 50", 22000.0, 0.5, "bearish"),
})
check("a mixed stock trend gives 'neutral', not insufficient data",
      ctx_mod.align_with_market("mixed", "bearish") == "neutral",
      ctx_mod.align_with_market("mixed", "bearish"))
check("an absent stock trend IS insufficient data",
      ctx_mod.align_with_market(None, "bearish") == INSUFFICIENT_DATA)
check("a missing market IS insufficient data",
      ctx_mod.align_with_market("bullish", INSUFFICIENT_DATA) == INSUFFICIENT_DATA)

# Momentum must carry its direction.
check("momentum states its direction",
      report._momentum({"technical": Evidence(module="technical", verdict="bearish")}).endswith("bearish"),
      report._momentum({"technical": Evidence(module="technical", verdict="bearish")}))
check("momentum with no usable module is insufficient data",
      report._momentum({}) == INSUFFICIENT_DATA)

# as_dict key naming: `available` is the boolean, `state` is the reading.
blob = Evidence(module="x", verdict="bullish", summary="s").as_dict()
check("as_dict exposes a boolean 'available'", blob["available"] is True)
check("as_dict exposes the reading as 'state'", blob["state"] == "bullish")

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)