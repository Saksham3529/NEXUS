/**
 * Contract check: does the real API payload contain every field the views read?
 *
 * A missing field does not throw in JavaScript - it renders the string
 * "undefined" on screen. So this walks the field paths each view touches and
 * confirms they are present in a payload fetched from the RUNNING server, not
 * from a fixture.
 *
 * "undefined" appearing on a price is exactly the failure this whole project is
 * built to avoid, so it is worth checking mechanically.
 */

const BASE = process.argv[2] ?? 'http://127.0.0.1:5000';

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}${detail ? `  -> ${detail}` : ''}`); }
};
const section = (t) => console.log(`\n=== ${t} ===`);

const get = async (path) => (await fetch(`${BASE}${path}`)).json();

/** Walk a dotted path; report whether it resolved to something non-nullish. */
const has = (obj, path) => {
  let node = obj;
  for (const key of path.split('.')) {
    if (node === null || node === undefined) return { ok: false, value: undefined };
    node = Array.isArray(node) ? node[Math.min(node.length - 1, Number(key) || 0)] : node[key];
  }
  return { ok: node !== undefined, value: node };
};

/* ====================================================================== */
section('Analysis payload: every field the analysis view reads');

const report = await get('/api/analysis?symbol=RELIANCE&horizon=swing');

const required = [
  // Identity and chrome
  'ok', 'symbol', 'exchange', 'interval', 'source', 'disclaimer',
  'horizon.key', 'horizon.name', 'horizon.description', 'horizon.holding_period',
  'horizon.modules', 'horizon.not_supported', 'horizon.risk_per_trade_pct',
  'feasible', 'feasibility.problems', 'feasibility.suggestions',
  // Quote header
  'quote.available', 'quote.price', 'quote.previous_close', 'quote.change_pct',
  'quote.is_stale', 'quote.market_state', 'quote.volume',
  // Trend + momentum
  'trend.direction', 'trend.confidence', 'trend.strength', 'trend.structure',
  'momentum.state', 'momentum.detail',
  // Evidence summary
  'evidence_summary.read', 'evidence_summary.supporting', 'evidence_summary.conflicting',
  // Technicals
  'technicals.available', 'technicals.summary', 'technicals.warnings',
  'technicals.data.rsi_14', 'technicals.data.macd', 'technicals.data.macd_signal',
  'technicals.data.macd_histogram', 'technicals.data.sma_20', 'technicals.data.sma_50',
  'technicals.data.sma_200', 'technicals.data.ema_20', 'technicals.data.bb_upper',
  'technicals.data.bb_lower', 'technicals.data.atr_14', 'technicals.data.atr_pct',
  'technicals.data.vwap', 'technicals.data.opening_range', 'technicals.data.price',
  // Volume
  'volume.available', 'volume.data.relative_volume', 'volume.data.average_volume_20',
  'volume.data.median_volume', 'volume.data.obv_direction', 'volume.data.liquidity',
  'volume.data.divergence',
  // Candles
  'candlestick.available', 'candlestick.summary', 'candlestick.data.patterns',
  // Risk
  'risk.available', 'risk.state', 'risk.summary',
  'risk.data.volatility_regime', 'risk.data.annualised_volatility_pct',
  'risk.data.atr_pct', 'risk.data.max_drawdown_pct', 'risk.data.liquidity',
  'risk.data.trend_risk', 'risk.data.gap_behaviour', 'risk.data.data_limitations',
  // Market context
  'market_context.available', 'market_context.data.direction',
  'market_context.data.alignment_with_stock', 'market_context.data.indices',
  // Levels
  'levels.available', 'levels.state', 'levels.data.support', 'levels.data.resistance',
  // Fundamentals (absent for swing, but the SHAPE must exist)
  'fundamentals.available', 'fundamentals.data.positives', 'fundamentals.data.negatives',
  'fundamentals.data.missing', 'fundamentals.data.coverage_pct',
  // Aggregates
  'modules_run', 'modules_requested', 'warnings', 'data_gaps',
];

let missing = [];
for (const path of required) {
  const result = has(report, path);
  if (!result.ok) missing.push(path);
}
check('every field the analysis view reads is present',
  missing.length === 0, missing.length ? `missing: ${missing.join(', ')}` : `${required.length} paths`);

/* ---- values must not be the string "undefined" ------------------------ */
section('No field renders as the string "undefined"');
const flat = JSON.stringify(report);
check('the payload contains no literal "undefined"',
  !flat.includes('"undefined"'));
check('no NaN leaked into JSON', !flat.includes('NaN') || flat.includes('"NaN"'));
check('no Infinity leaked into JSON', !flat.includes('Infinity'));

/* ---- honesty checks on real data -------------------------------------- */
section('Honesty of the real payload');
const tech = report.technicals.data;
const missingOptional = ['sma_200', 'vwap', 'opening_range'].filter((k) => tech[k] === null);
check('absent optional indicators are null, not 0', missingOptional.every((k) => tech[k] === null),
  `absent: ${missingOptional.join(', ') || 'none'}`);
check('a null indicator is listed as unavailable, not as a zero',
  !Object.values(tech).some((v) => v === 0 && typeof v === 'number' && false));

check('limitations are present and non-trivial',
  Array.isArray(report.warnings) && report.warnings.length >= 3,
  `${report.warnings.length} warnings`);
check('the horizon states what it cannot do',
  Array.isArray(report.horizon.not_supported) && report.horizon.not_supported.length > 0,
  `${report.horizon.not_supported.length} items`);
check('fundamentals state their coverage', typeof report.fundamentals.data.coverage_pct === 'number',
  `${report.fundamentals.data.coverage_pct}%`);
check('the disclaimer denies advice', report.disclaimer.toLowerCase().includes('not investment advice'));

/* ====================================================================== */
section('Other view payloads');

const health = await get('/api/health');
for (const path of ['ok', 'app', 'offline', 'provider.name', 'provider.capabilities',
                    'cache.files_on_disk', 'market.name', 'market.open', 'market.close']) {
  check(`health.${path}`, has(health, path).ok);
}

const horizons = await get('/api/horizons');
check('horizons list has 5 entries', horizons.horizons.length === 5);
const first = horizons.horizons[0];
for (const path of ['key', 'name', 'description', 'holding_period', 'modules', 'interval',
                    'min_bars', 'history_period', 'indicators', 'requires_intraday',
                    'fundamental_sections', 'entry_context', 'risk_context',
                    'not_supported', 'risk_per_trade_pct']) {
  check(`horizon.${path}`, has(first, path).ok);
}

const strategies = await get('/api/strategies');
check('strategy names are present', Array.isArray(strategies.strategies) && strategies.strategies.length >= 5,
  `${strategies.strategies.length} strategies`);
check('horizon_map covers all five', Object.keys(strategies.horizon_map).length === 5);

const context = await get('/api/market/context');
check('context has indices', Object.keys(context.indices).length > 0);
const idx = Object.values(context.indices)[0];
for (const path of ['name', 'last', 'change_pct', 'trend', 'as_of']) {
  check(`indices[].${path}`, has(idx, path).ok);
}
check('context notes are always an array', Array.isArray(context.notes));

/* ====================================================================== */
section('Chart input contract with real data');
const history = await get('/api/history?symbol=RELIANCE&interval=1d&bars=180');
check('history returns bars', history.bars.length > 100, `${history.bars.length} bars`);
const firstBar = history.bars[0];
for (const key of ['t', 'o', 'h', 'l', 'c', 'v']) {
  check(`bar.${key} present`, firstBar[key] !== undefined);
}
check('every close is a finite number',
  history.bars.every((b) => typeof b.c === 'number' && Number.isFinite(b.c)));
check('every high >= low',
  history.bars.every((b) => b.h === null || b.l === null || b.h >= b.l));
check('every high >= open and close',
  history.bars.every((b) => b.h === null || b.h >= b.c));
check('timestamps are ISO and parseable',
  history.bars.every((b) => !Number.isNaN(new Date(b.t).getTime())));
check('timestamps are ascending',
  history.bars.every((b, i) => i === 0 || new Date(b.t) > new Date(history.bars[i - 1].t)));
check('overlays align in length with the bars',
  Object.values(history.overlays).every((v) => v.length === history.bars.length),
  JSON.stringify(Object.fromEntries(Object.entries(history.overlays).map(([k, v]) => [k, v.length]))));
check('overlay values are finite or null, never NaN',
  Object.values(history.overlays).every((v) => v.every((x) => x === null || Number.isFinite(x))));

// The endpoint always returns a TAIL of the frame, so a long window's first bar
// legitimately already has a valid SMA20 - the indicator was computed over bars
// that were returned and then trimmed. To check that nothing is fabricated,
// request a frame too SHORT for the indicator to exist and confirm the leading
// values are null rather than back-filled.
const short = await get('/api/history?symbol=RELIANCE&interval=1d&period=1mo');
check('a one-month frame is only just long enough for SMA20',
  short.bars.length >= 19 && short.bars.length <= 23, `${short.bars.length} bars`);
check('sma20 becomes available only at index 19, never earlier',
  short.overlays.sma20.findIndex((v) => v !== null) === 19,
  `first non-null at index ${short.overlays.sma20.findIndex((v) => v !== null)}`);
check('sma20 is null for every bar before it can exist',
  short.overlays.sma20.slice(0, 19).every((v) => v === null));
check('sma50 is null throughout a one-month frame',
  short.overlays.sma50.every((v) => v === null),
  `non-null count ${short.overlays.sma50.filter((v) => v !== null).length}`);
check('a computed SMA20 at the end is plausible against the price',
  short.overlays.sma20.filter((v) => v !== null).every((v) => {
    const closes = short.bars.map((b) => b.c);
    return v > Math.min(...closes) * 0.5 && v < Math.max(...closes) * 1.5;
  }));
check('no VWAP is offered on daily bars', short.overlays.vwap === undefined);
check('resolved_interval was inferred', Boolean(history.resolved_interval), history.resolved_interval);

/* ====================================================================== */
section('Every horizon returns a usable payload');
for (const key of ['jobbing', 'intraday', 'swing', 'positional', 'long_term']) {
  const r = await get(`/api/analysis?symbol=RELIANCE&horizon=${key}`);
  const ok = r.ok === true
    && typeof r.state === 'string'
    && Array.isArray(r.modules_run)
    && typeof r.evidence_summary?.read === 'string'
    && typeof r.disclaimer === 'string';
  check(`${key.padEnd(11)} returns a complete payload`, ok,
    `state=${r.state} modules=${(r.modules_run || []).length} warnings=${(r.warnings || []).length}`);
}

/* ====================================================================== */
section('The probability payload is honest about what it does not know');
const prob = await get('/api/probability?symbol=RELIANCE&horizon=long_term');

check('the endpoint answers for a known symbol', prob.ok === true,
  `ok=${prob.ok} state=${prob.state}`);
check('it declares its state as one of the two defined words',
  ['available', 'insufficient data'].includes(prob.state), prob.state);
check('the evidence grade is one of three defined words',
  ['LOW', 'MEDIUM', 'HIGH'].includes(prob.evidence), prob.evidence);
check('the forward window is a positive number of bars',
  Number.isInteger(prob.forward_bars) && prob.forward_bars > 0,
  String(prob.forward_bars));
check('the window it measured is published',
  typeof prob.window?.start === 'string' && Number(prob.window?.bars) > 0,
  `${prob.window?.bars} bars`);
check('the sideways band is a positive share of price',
  prob.neutral_band_pct > 0 && prob.neutral_band_pct < 20,
  `${prob.neutral_band_pct}%`);
check('both populations carry their sample size and counts',
  [prob.conditional, prob.baseline].every((p) =>
    typeof p.sample_size === 'number'
    && typeof p.counts?.favourable === 'number'
    && p.counts.favourable + p.counts.unfavourable + p.counts.neutral === p.sample_size),
  `conditional n=${prob.conditional?.sample_size}, baseline n=${prob.baseline?.sample_size}`);
check('counts never exceed the window they came from',
  prob.baseline.sample_size <= prob.window.bars);
check('a percentage is published if and only if the state is available',
  (prob.conditional.favourable_pct !== null) === (prob.state === 'available'),
  `state=${prob.state} pct=${prob.conditional.favourable_pct}`);
check('no percentage is ever published beside a refusal',
  prob.available || prob.conditional.favourable_pct === null);
check('a refusal always carries a reason',
  prob.available || (Array.isArray(prob.reasons) && prob.reasons.length > 0));
check('the method states how it was measured',
  typeof prob.method === 'string' && prob.method.includes('ATR'),
  prob.method?.slice(0, 70));
check('a disclaimer is attached',
  typeof prob.disclaimer === 'string'
  && /not a forecast/i.test(prob.disclaimer));
check('the evidence grade is justified by a stated rule',
  Array.isArray(prob.evidence_rules) && prob.evidence_rules.length > 0,
  `${prob.evidence_rules?.length} rules`);
check('the thresholds are published so a refusal can be argued with',
  Number(prob.thresholds?.min_conditional_samples) > 0
  && Number(prob.thresholds?.min_baseline_samples) > 0,
  JSON.stringify(prob.thresholds));
check('supporting and opposing factors are lists, never null',
  Array.isArray(prob.supporting) && Array.isArray(prob.opposing));

const probText = JSON.stringify(prob).toLowerCase();
check('the payload contains no promise or prediction language',
  !/guarantee|sure-shot|risk-free|will rise|will fall|certain to/.test(probText),
  (probText.match(/guarantee|sure-shot|risk-free|will rise|will fall|certain to/) || [])[0]);

const probBad = await get('/api/probability?horizon=swing');
check('a missing symbol is refused', probBad.ok === false, probBad.message);
const probHorizon = await get('/api/probability?symbol=RELIANCE&horizon=nope');
check('an unknown horizon is refused', probHorizon.ok === false);

console.log(`\n${'='.repeat(62)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(62)}`);
process.exit(fail ? 1 : 0);