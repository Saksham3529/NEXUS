"""
FUNDAMENTAL ANALYSIS
====================
Turning a sparse `Fundamentals` object into positives, negatives and - just as
importantly - an honest list of what is missing.

THE RULE THAT SHAPES EVERYTHING HERE
-------------------------------------
Never analyse what is not there. Two rules follow, and both exist because
skipping them produces confident nonsense:

  1. A MISSING METRIC IS NOT A BAD METRIC.
     An absent P/E is not "expensive". A company with no dividend data is not
     "paying no dividend". Only a value that EXISTS can be judged.

  2. NO SINGLE VERDICT WITHOUT A COVERAGE FLOOR.
     TCS came back at 95% field coverage and RELIANCE at 80%, so both can carry
     a verdict. A stock at 20% cannot, whatever the available numbers look like
     - the absence is itself the finding, and saying "financially weak" on a
     fifth of the data would be a fabrication.

THRESHOLDS ARE CONTEXTUAL, NOT UNIVERSAL
----------------------------------------
The comparison sets below are broad bands for Indian large caps, not universal
rules. A bank and an oil refiner have completely different normal debt-to-equity
and margins. The bands are deliberately wide and each finding says what it is
comparing against, so a user can disagree with the threshold rather than being
argued out of the number.

SECTOR-SPECIFIC NORMS COME LATER
--------------------------------
Per-sector thresholds (a bank's D/E of 1.5 is normal, an FMCG company's is not)
need a reliable sector mapping, and this provider's sector field is missing for
several large caps. Rather than guess, this module reports the raw value and
flags that no sector context is available.
"""

from __future__ import annotations

from analysis.base import (
    BEARISH,
    BULLISH,
    INSUFFICIENT_DATA,
    NEUTRAL,
    DataQuality,
    Evidence,
    Finding,
)
from data.models import Fundamentals

# Below this, no verdict is offered at all - only what is there.
COVERAGE_FLOOR_PCT = 40.0

# Above this, the data is genuinely thin for a fundamental view.
THIN_COVERAGE_PCT = 65.0

# Section names, matching the `analyse_*` functions below. A horizon selects a
# subset; None means all of them.
SECTIONS = ("growth", "profitability", "balance_sheet", "valuation", "business")


def _band(value, low, high) -> str:
    """Label a value against a wide band. `low`/`high` are inclusive bounds."""
    if value is None:
        return INSUFFICIENT_DATA
    if value >= low and value <= high:
        return "in a typical band"
    return "above the typical band" if value > high else "below the typical band"


def analyse_growth(f: Fundamentals, result: Evidence) -> None:
    """
    Revenue and profit growth.

    Reported as separate findings because they can diverge badly - revenue up
    with profit down means costs or one-offs, which is a materially different
    situation from both rising.
    """
    if f.revenue_growth_pct.available:
        v = f.revenue_growth_pct.value
        state = "strong" if v >= 15 else "moderate" if v >= 5 else "weak" if v >= 0 else "declining"
        result.add(Finding(
            label="Revenue growth", state=state,
            detail=f"{v:+.1f}% {f.revenue_growth_pct.period or ''}".strip(),
            weight=0.4, supports=BULLISH if v > 0 else BEARISH, confidence=0.6,
            caveat="Trailing twelve months. One strong quarter does not make a trend.",
        ))

    if f.profit_growth_pct.available:
        v = f.profit_growth_pct.value
        state = "strong" if v >= 15 else "moderate" if v >= 5 else "weak" if v >= 0 else "declining"
        result.add(Finding(
            label="Profit growth", state=state,
            detail=f"{v:+.1f}% {f.profit_growth_pct.period or ''}".strip(),
            weight=0.45, supports=BULLISH if v > 0 else BEARISH, confidence=0.6,
            caveat="Earnings growth is noisier than revenue; a single quarter swings it.",
        ))

    # Divergence is the interesting case and is called out on its own.
    if f.revenue_growth_pct.available and f.profit_growth_pct.available:
        rev = f.revenue_growth_pct.value
        profit = f.profit_growth_pct.value
        if rev > 0 and profit < 0:
            result.add(Finding(
                label="Growth divergence", state="revenue up, profit down",
                weight=0.5, supports=BEARISH, confidence=0.65,
                caveat="Costs rising faster than revenue, or a one-off charge. "
                       "Both are worth reading the notes for.",
            ))


def analyse_profitability(f: Fundamentals, result: Evidence) -> None:
    if f.net_margin_pct.available:
        v = f.net_margin_pct.value
        result.add(Finding(
            label="Net margin", state=_band(v, 5, 25),
            detail=f"{v:.1f}%",
            weight=0.35, supports=BULLISH if v >= 10 else BEARISH if v < 3 else None,
            confidence=0.6,
            caveat="Margins vary enormously by sector. No sector norm is applied here.",
        ))

    if f.operating_margin_pct.available:
        v = f.operating_margin_pct.value
        result.add(Finding(
            label="Operating margin", state=_band(v, 8, 30),
            detail=f"{v:.1f}%",
            weight=0.3, supports=BULLISH if v >= 15 else BEARISH if v < 5 else None,
            confidence=0.6,
            caveat="More stable than net margin, since it sits above interest and tax.",
        ))

    if f.roe_pct.available:
        v = f.roe_pct.value
        result.add(Finding(
            label="ROE", state=_band(v, 10, 30),
            detail=f"{v:.1f}%",
            weight=0.5, supports=BULLISH if v >= 15 else BEARISH if v < 8 else None,
            confidence=0.65,
            caveat="Distorted by leverage. A high ROE on heavy debt is not good news.",
        ))
    else:
        result.add(Finding(
            label="ROE", state=INSUFFICIENT_DATA,
            weight=0.4, supports=None, confidence=0.0,
            caveat="Not supplied by the source. Not estimated.",
        ))

    # ROCE stays explicitly unavailable rather than being borrowed from ROA.
    if not f.roce_pct.available:
        result.warnings.append(
            "ROCE is not available from this source and is deliberately not estimated from "
            "ROA. The two use different denominators."
        )


def analyse_balance_sheet(f: Fundamentals, result: Evidence) -> None:
    if f.debt_to_equity.available:
        v = f.debt_to_equity.value
        # Wide bands, because a bank's D/E of 1.5 is unremarkable while an FMCG
        # company's would be alarming. Sector norms are not applied.
        result.add(Finding(
            label="Debt / equity", state=_band(v, 0.3, 1.5),
            detail=f"{v:.2f}",
            weight=0.45, supports=BULLISH if v <= 0.5 else BEARISH if v > 2.0 else None,
            confidence=0.6,
            caveat="Meaningless without sector context - banks carry structural leverage "
                   "that would alarm any other industry.",
        ))

    if f.total_debt.available:
        result.add(Finding(
            label="Total debt", state="reported",
            detail=f"Rs {f.total_debt.value:,.0f}",
            weight=0.2, supports=None, confidence=0.5,
        ))

    for name, label in (("operating_cash_flow", "Operating cash flow"),
                        ("free_cash_flow", "Free cash flow")):
        metric = getattr(f, name)
        if metric.available:
            result.add(Finding(
                label=label, state="positive" if metric.value > 0 else "negative",
                detail=f"Rs {metric.value:,.0f}",
                weight=0.4, supports=BULLISH if metric.value > 0 else BEARISH, confidence=0.6,
                caveat="Cash generation is the hardest number to sustain.",
            ))


def analyse_valuation(f: Fundamentals, result: Evidence) -> None:
    if f.pe_ratio.available:
        v = f.pe_ratio.value
        if v <= 0:
            result.add(Finding(
                label="P/E", state="not meaningful",
                detail=f"{v:.1f} - the company is loss-making",
                weight=0.4, supports=BEARISH, confidence=0.7,
                caveat="A negative or near-zero P/E carries no valuation information.",
            ))
        else:
            result.add(Finding(
                label="P/E", state=_band(v, 10, 30),
                detail=f"{v:.1f}",
                weight=0.4, supports=BEARISH if v > 35 else BULLISH if v < 15 else None,
                confidence=0.45,
                caveat="No sector comparison and no historical range. A P/E of 20 is cheap "
                       "for one sector and expensive for another.",
            ))

    if f.pb_ratio.available:
        v = f.pb_ratio.value
        result.add(Finding(
            label="P/B", state=_band(v, 1, 4),
            detail=f"{v:.2f}",
            weight=0.3, supports=BULLISH if v < 1.5 else BEARISH if v > 5 else None,
            confidence=0.4,
            caveat="Only meaningful against book value quality, which is not assessed here.",
        ))

    if f.dividend_yield_pct.available:
        v = f.dividend_yield_pct.value
        result.add(Finding(
            label="Dividend yield", state=f"{v:.2f}%",
            weight=0.2, supports=None, confidence=0.5,
            caveat="A yield is not free money - it reflects a share price that has fallen too.",
        ))


def analyse_business(f: Fundamentals, result: Evidence) -> None:
    """Descriptive context. Presence, not judgement."""
    for name, label in (("sector", "Sector"), ("industry", "Industry")):
        metric = getattr(f, name)
        if metric.available:
            result.add(Finding(
                label=label, state=str(metric.value),
                weight=0.15, supports=None, confidence=0.9,
            ))

    if f.long_business_summary.available:
        result.data["business_summary"] = f.long_business_summary.value

    if f.sector.available and not f.roce_pct.available:
        result.warnings.append(
            f"Sector ({f.sector.value}) is known but sector-specific thresholds are not "
            "applied, because ROCE - the ratio that most needs them - is unavailable."
        )


def analyse(
    fundamentals: Fundamentals | None,
    sections: tuple[str, ...] | None = None,
) -> Evidence:
    """
    Full fundamental reading.

    Args:
        fundamentals: a Fundamentals object from any provider. None yields
                       INSUFFICIENT_DATA, not an exception.
        sections:     which sections to compute, from
                       `analysis.horizons.SECTIONS`. None means all of them.

                       This exists so a horizon can be specific. The long-term
                       horizon reads valuation and business quality first; a
                       positional read wants growth and balance sheet. Running
                       every section every time would waste the work and bury
                       what actually matters at that horizon.

    Returns:
        An `Evidence` whose `data` always includes `positives`, `negatives` and
        `missing` - the three lists the UI renders separately. `missing` is
        always populated when data is incomplete, so the user can see the gap
        rather than infer it from an absence.
    """
    result = Evidence(module="fundamentals")

    if fundamentals is None:
        result.verdict = INSUFFICIENT_DATA
        result.summary = INSUFFICIENT_DATA
        result.warnings.append(
            "No fundamental data was supplied. Fundamental analysis is unavailable, not neutral."
        )
        result.data = {"positives": [], "negatives": [], "missing": [], "coverage_pct": 0.0}
        result.quality = DataQuality(bars=0, usable_bars=0, required_bars=1)
        return result

    coverage = fundamentals.coverage_pct()
    available = fundamentals.available_fields()
    missing = fundamentals.missing_fields()

    result.quality = DataQuality(
        bars=len(available), usable_bars=len(available),
        required_bars=max(1, int(len(available) + len(missing)) * (COVERAGE_FLOOR_PCT / 100)),
        interval="annual", source=fundamentals.source,
        notes=[f"{coverage:.0f}% of fields available"],
    )
    result.data = {
        "coverage_pct": round(coverage, 1),
        "available_fields": available,
        "missing_fields": missing,
        "positives": [],
        "negatives": [],
        "missing": missing,
        "symbol": fundamentals.symbol,
        "sector": fundamentals.value_of("sector"),
        "sections_computed": list(sections) if sections else list(SECTIONS),
    }

    # Map section names onto the analyse functions, so an unknown name is
    # ignored rather than crashing a request from a UI selector.
    runners = {
        "growth": analyse_growth,
        "profitability": analyse_profitability,
        "balance_sheet": analyse_balance_sheet,
        "valuation": analyse_valuation,
        "business": analyse_business,
    }
    if sections is None:
        wanted = list(SECTIONS)
    else:
        wanted = [s for s in sections if s in runners]
        unknown = [s for s in sections if s not in runners]
        if unknown:
            result.warnings.append(
                f"Ignored unknown fundamental section(s): {', '.join(unknown)}."
            )
    selected = [(name, runners[name]) for name in wanted]
    if not selected:
        result.warnings.append("No valid fundamental sections were requested.")
        result.verdict = INSUFFICIENT_DATA
        result.summary = INSUFFICIENT_DATA
        return result

    if coverage < COVERAGE_FLOOR_PCT:
        result.verdict = INSUFFICIENT_DATA
        result.summary = (
            f"Fundamentals {INSUFFICIENT_DATA} - only {coverage:.0f}% of fields available. "
            f"Missing: {', '.join(missing[:8])}."
        )
        result.warnings.append(
            f"Only {coverage:.0f}% of fundamental fields are available, below the "
            f"{COVERAGE_FLOOR_PCT:.0f}% needed for a verdict. What follows is a list of "
            "isolated figures, not an assessment of the company."
        )
        # Findings still produced - they are individually true even if the
        # overall picture cannot be judged. Growth divergence in particular is
        # a fact about two specific numbers, so withholding it because other
        # fields are absent would be withholding something we actually know.
        for _name, run in selected:
            run(fundamentals, result)
        _split(result)
        return result

    if coverage < THIN_COVERAGE_PCT:
        result.warnings.append(
            f"Fundamental coverage is {coverage:.0f}% - usable, but conclusions are held "
            "loosely. Missing fields are listed below."
        )

    for _name, run in selected:
        run(fundamentals, result)

    _split(result)

    bullish = len(result.supporting(BULLISH))
    bearish = len(result.supporting(BEARISH))
    result.verdict = BULLISH if bullish > bearish else BEARISH if bearish > bullish else NEUTRAL
    result.summary = (
        f"Fundamentals {result.verdict} over {', '.join(result.data['sections_computed'])}. "
        f"{bullish} supporting, {bearish} adverse, {len(missing)} field(s) unavailable "
        f"({coverage:.0f}% coverage)."
    )
    return result


def _split(result: Evidence) -> None:
    """
    Separate findings into positives and negatives.

    Split by `supports`, not by sentiment. A finding that is neither (a net
    margin inside its band) appears in neither list, because it genuinely does
    not push the conclusion either way - padding the positives with neutral
    readings is how a "4 positives" badge appears on a mediocre company.
    """
    for finding in result.findings:
        if finding.supports == BULLISH:
            result.data.setdefault("positives", []).append(finding.label)
        elif finding.supports == BEARISH:
            result.data.setdefault("negatives", []).append(finding.label)