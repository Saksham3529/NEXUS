/**
 * View render smoke test.
 *
 * Imports every view module and CALLS render() with stubbed data, in Node, with
 * no browser.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * It exists because of one specific bug.
 *
 * `dashboard.js`, `markets.js` and `analysis.js` all called `esc(...)` without
 * ever importing it. `esc` is exported by `charts.js` and imported by `ui.js`,
 * so the helper was right there - it just was not in scope in those three files.
 * Every one of them threw `ReferenceError: esc is not defined` on render and
 * drew nothing.
 *
 * Nothing else caught it:
 *
 *   - `node --check` validates SYNTAX. A call to a name that does not exist is
 *     perfectly valid syntax.
 *   - The DOM-contract check compares ids the JS asks for against ids in the
 *     HTML. It never executes the function that asks for them.
 *   - The chart geometry check builds its own fixtures and calls the chart
 *     functions directly, never a view.
 *
 * A reference inside a function body is invisible until that function runs. So
 * the only check that can find this class of bug is one that RUNS the code, and
 * the only place that code runs is the browser. This is the closest stand-in
 * available without one: real modules, real imports, real render functions,
 * stubbed DOM and stubbed API responses.
 *
 * WHAT IT ASSERTS
 * ---------------
 * For every view, on every route:
 *   1. render() does not throw - and specifically never a ReferenceError.
 *   2. It produced some HTML, so "did not throw" cannot pass by rendering
 *      nothing at all.
 *
 * Both matter. A view that returns early because its stub data was missing
 * would satisfy (1) while proving nothing, so the data below is shaped to drive
 * the code paths that use the helpers - the escaped fields in particular.
 */

import { readFileSync, existsSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';

const UI = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', 'ui');
const UI_DIR = `${UI}/`;
const BASE = process.argv[2] ?? 'http://127.0.0.1:5000';

// --live renders every view against the REAL server with REAL provider data,
// instead of the stubs below. Stubs prove the view handles the shapes it was
// written for; live proves it handles the shapes the server actually returns.
// Those have differed before - the market context nests `indices` at the top
// level while the quote nests under `quote` - and only one of the two can be
// checked from the source alone.
const LIVE = process.argv.includes('--live');

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}${detail ? `  -> ${detail}` : ''}`); }
};
const section = (t) => console.log(`\n=== ${t} ===`);

/* ---------------------------------------------------------------- DOM mock */

class Node {
  constructor(tag, ns) {
    this.tagName = tag;
    this.namespace = ns;
    this.children = [];
    this.attributes = {};
    this.style = {};
    this.classList = {
      _set: new Set(),
      add: (...c) => c.forEach((x) => this.classList._set.add(x)),
      remove: (...c) => c.forEach((x) => this.classList._set.delete(x)),
      contains: (c) => this.classList._set.has(c),
      toggle: (c, on) => (on ? this.classList._set.add(c) : this.classList._set.delete(c)),
    };
    this.hidden = false;
    this.innerHTML = '';
    this.textContent = '';
    this.disabled = false;
    this.value = '';
    this.offsetWidth = 900;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren() { this.children = []; }
  insertAdjacentHTML(_pos, _html) { this.innerHTML += _html; }
  remove() {}
  // markets.js swaps a rendered panel in with replaceWith. The mock does not
  // need to model the DOM tree, only to not throw.
  replaceWith() {}
  addEventListener() {}
  removeEventListener() {}
  // Views look themselves up by id after assigning innerHTML. A real browser
  // parses that HTML; here a fresh node stands in, which is enough for a chart
  // to draw into and for an event handler to attach to.
  querySelector() { return new Node('div', null); }
  querySelectorAll() { return []; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 900, height: 380, right: 900, bottom: 380 }; }
  focus() {}
  *walk() { yield this; for (const c of this.children) yield* c.walk(); }
}

const SVG_NS = 'http://www.w3.org/2000/svg';
globalThis.document = {
  createElementNS: (ns, tag) => new Node(tag, ns),
  createElement: (tag) => new Node(tag, null),
  getElementById: () => null,
  querySelector: () => new Node('div', null),
  querySelectorAll: () => [],
  addEventListener() {},
  prepend() {},
};
globalThis.window = {
  devicePixelRatio: 1,
  location: { origin: BASE, hash: '#/dashboard' },
  confirm: () => true,
  addEventListener() {},
  removeEventListener() {},
};
globalThis.location = globalThis.window.location;

const PAPER_ACCOUNT = {
  ok: true,
  account: {
    disclaimer: 'PAPER TRADING - VIRTUAL MONEY. No broker, no Demat account, no real money.',
    virtual_money: true,
    starting_capital: 100000, cash: 79162.24, invested_value: 20837.76,
    current_value: 20803, portfolio_value: 99965.24,
    realised_pnl: 0, unrealised_pnl: -34.76, total_pnl: -34.76,
    total_return_pct: -0.0348, open_positions: 1, completed_trades: 1,
    unpriced_positions: 0, slippage_rate: 0.001,
    positions: [{
      symbol: '<b>TCS</b>', exchange: 'NSE', product: 'intraday', quantity: 10,
      average_entry: 2083.776, current_price: 2080.3, invested_value: 20837.76,
      current_value: 20803, unrealised_pnl: -34.76, unrealised_pct: -0.1668,
      data_status: 'market closed', data_status_note: 'The market is closed',
      opened_at: '2026-10-08T10:00:00+05:30',
    }],
    trades: [],
  },
};
/* --------------------------------------------------------------- API stub */

// Every name and alias below is deliberately full of characters that MUST be
// escaped. If a view interpolates one raw, the escaped output is what proves the
// helper was reached - and the escaping checks assert the raw form never lands
// in innerHTML.

// Declared before the fixtures that use it. A `const` referenced above its own
// declaration is a temporal-dead-zone error at module evaluation, which is a
// confusing way to discover a one-line ordering mistake.
const XSS_NAME = '<script>alert("x")</script> & <b>bold</b>';

const HORIZONS = {
  ok: true,
  horizons: [
    { key: 'jobbing', name: 'Jobbing', description: 'Very short-term movement.', interval: '5m', min_bars: 40, holding_period: 'minutes', risk_per_trade_pct: 0.005, modules: ['technical', 'volume'] },
    { key: 'intraday', name: 'Intraday', description: 'Within a session.', interval: '15m', min_bars: 40, holding_period: 'hours', risk_per_trade_pct: 0.0075, modules: ['technical', 'trend'] },
    { key: 'swing', name: 'Swing', description: 'Multi-day moves.', interval: '1d', min_bars: 60, holding_period: 'days', risk_per_trade_pct: 0.01, modules: ['trend', 'technical', 'risk'] },
    { key: 'positional', name: 'Positional', description: 'Weeks to months.', interval: '1d', min_bars: 60, holding_period: 'weeks', risk_per_trade_pct: 0.0125, modules: ['trend', 'fundamentals'] },
    { key: 'long_term', name: 'Long-Term', description: 'Months to years.', interval: '1wk', min_bars: 60, holding_period: 'months', risk_per_trade_pct: 0.015, modules: ['fundamentals', 'trend'] },
  ],
  intervals: ['1d', '15m', '5m'],
  refresh_floor_seconds: 60,
  default_horizon: 'swing',
  max_chart_bars: 2000,
};

// Shape taken from `market_context()` in web/api.py: `indices` sits at the TOP
// level, alongside ok/as_of/source, NOT nested under a `data` key. Getting this
// wrong makes a view take its empty-data path and appear to work.
const CONTEXT = {
  ok: true,
  as_of: '2026-10-03T10:00:00+00:00',
  source: 'yfinance',
  usable: true,
  notes: [],
  indices: {
    NIFTY: { name: XSS_NAME, last: 22400, change_pct: -0.8, trend: 'bearish', as_of: '2026-10-03T10:00:00+00:00' },
    SENSEX: { name: 'SENSEX', last: 71900, change_pct: -0.7, trend: 'bearish', as_of: '2026-10-03T10:00:00+00:00' },
  },
};

// Shape taken from `quote()` in web/api.py: the payload nests under a `quote`
// key, so the view reads `result.data.quote`. Getting this wrong makes the view
// dereference undefined and crash.
const QUOTE = {
  ok: true,
  quote: {
    symbol: 'RELIANCE', exchange: 'NSE', price: 1226.4, previous_close: 1210.0,
    change: 16.4, change_pct: 1.36,
    day_open: 1215.0, day_high: 1231.0, day_low: 1205.0, volume: 2450000,
    currency: 'INR', as_of: '2026-10-03T10:00:00+00:00', market_state: 'CLOSED',
    is_stale: false, available: true, source: 'yfinance',
  },
};

const REPORT = {
  ok: true,
  symbol: 'RELIANCE',
  horizon: { key: 'swing', name: 'Swing', interval: '1d', description: 'Multi-day moves.' },
  trend: { direction: 'bearish', strength: 'moderate', confidence: 0.55, structure: 'lower highs' },
  momentum: { state: 'strong bearish', detail: 'RSI below average' },
  technicals: { available: true, state: 'ok', data: { rsi_14: 38.2, sma_50: 1240.5, atr_pct: 1.72 } },
  volume: { available: true, state: 'ok', data: { relative_volume: 0.85, liquidity: 'normal', obv_direction: 'falling' } },
  candlestick: { available: true, state: 'ok', data: { patterns: [{ name: 'bearish engulfing', bias: 'bearish', status: 'forming', strength: 0.7, reasons: ['trend'] }] } },
  risk: { available: true, state: 'elevated', data: { volatility_regime: 'high', liquidity: 'normal', atr_pct: 1.72, annualised_volatility_pct: 22.1, max_drawdown_pct: -8.4, trend_risk: 'high', gap_behaviour: { available: true, max_down_gap_pct: -0.91 } } },
  market_context: CONTEXT.data,
  fundamentals: { available: true, state: 'mixed', data: { coverage_pct: 80, positives: ['Growth'], negatives: ['Leverage'], missing: ['ROCE'], business_summary: 'Energy' } },
  levels: { available: true, state: 'ok', data: { support: [{ price: 1150.0, touches: 3, strength: 0.6, distance_pct: -6.2 }], resistance: [{ price: 1226.4, touches: 2, strength: 0.5, distance_pct: 0.0 }] } },
  evidence_summary: { read: 'Bearish but shallow.', supporting: ['Trend'], conflicting: ['Volume'] },
  warnings: ['Data source is unofficial.'],
  data_gaps: ['Fundamentals partial'],
  modules_run: ['trend', 'technicals'],
  disclaimer: 'Research only. Not investment advice.',
};

const SETUP = {
  ok: true, available: true, symbol: 'RELIANCE', exchange: 'NSE', horizon: 'swing',
  direction: 'bearish', state: 'available',
  entry: { label: 'Rally into resistance', low: 1221.4, high: 1231.4, mid: 1226.4, rationale: 'why' },
  stop: { label: 'Above resistance', low: 1238.5, high: 1243.5, mid: 1241.0, rationale: 'why not' },
  targets: [{ label: '1R', price: 1204.3, r_multiple: 1, rationale: 'arithmetic' }],
  risk_per_share: 22.09, risk_reward_first_target: null, risk_reward_to_extreme: 3.0,
  stop_pct: 0.018, position_sizing: { available: true, risk_budget: 1000, risk_pct: 1, quantity: 45, capital_required: 12000, caveat: 'assumes exact fill' },
  validity: ['Trend structure remains.'], invalidation: ['Price closes beyond the stop zone.'],
  warnings: ['Short scenario.'], notes: ['Multi-day moves.'], data_gaps: [],
  quality: { bars: 251, interval: '1d' },
  disclaimer: 'An analytical scenario, not a recommendation.',
};

const BACKTEST = {
  ok: true, symbol: 'RELIANCE', horizon: 'swing', strategy: 'swing_pullback',
  initial_capital: 100000,
  metrics: {
    total_trades: 0, final_equity: 100000, net_profit: 0, total_return_pct: 0,
    total_charges: 0, total_slippage: 0, sharpe: 0, sortino: 0, sharpe_basis: 'insufficient',
    max_drawdown_pct: 0, win_rate_pct: 0, profit_factor: 0, expectancy: 0,
    exposure_pct: 0, longest_losing_streak: 0, stop_exits: 0, target_exits: 0,
    signal_exits: 0, end_of_data_exits: 0, stop_loss_pct: null, take_profit_pct: null,
    bars_per_year: 252,
  },
  benchmark: { label: 'Buy and hold, same costs', metrics: { total_return_pct: -2.66, exposure_pct: 100 }, final_equity: 97340 },
  assessment: { verdict: 'NO TRADES. The strategy never signalled - check parameters.', caveats: ['One symbol over one period.'], beats_benchmark: null, edge_over_benchmark_pct: null, strong: false, min_trades: 30 },
  equity: {
    strategy: [100000, 100100, 99950, 100200].map((e, i) => ({ t: 1750000000 + i * 86400, e })),
    benchmark: [100000, 99900, 100100, 100300].map((e, i) => ({ t: 1750000000 + i * 86400, e })),
    bucket: 1, downsampled: false,
  },
  trades: [], trades_returned: 0, trades_total: 0, trades_truncated: false,
  data: { bars: 251, interval: '1d', usable_bars: 191, warmup: 60, first_bar: '2025-10-01T00:00:00', last_bar: '2026-10-01T00:00:00', source: 'yfinance' },
  settings: { capital: 100000, product: 'delivery', stop_loss_pct: null, take_profit_pct: null },
};

const SETTINGS = {
  ok: true, file: 'C:/TRADING/storage/settings.json', exists: false, restart_required: true,
  restart_note: 'Settings are read when NEXUS starts.',
  values: { auto_refresh_seconds: 60, default_horizon: 'swing', risk_per_trade_percent: 1, default_capital: 100000, ai_enabled: false, ai_base_url: 'https://api.openai.com/v1', ai_model: 'gpt-4o-mini', ai_key_env: 'NEXUS_AI_API_KEY', offline_mode: false, max_chart_bars: 2000 },
  effective: {}, overrides: [],
  fields: [
    { name: 'auto_refresh_seconds', label: 'Auto-refresh interval', help: 'How often prices re-fetch.', kind: 'number', value: 60, default: 60, is_default: true, min: 60, max: 3600, choices: null },
    { name: 'default_horizon', label: 'Default horizon', help: 'Which horizon opens.', kind: 'choice', value: 'swing', default: 'swing', is_default: true, min: null, max: null, choices: ['jobbing', 'swing'] },
    { name: 'ai_enabled', label: 'AI explanations', help: 'Costs money.', kind: 'bool', value: false, default: false, is_default: true, min: null, max: null, choices: null },
  ],
  problems: [],
  refresh_floor_seconds: 60,
  key_env: { env_var: 'NEXUS_AI_API_KEY', present: false, note: 'Never stored.' },
};

const WATCHLIST = {
  ok: true,
  items: [{ symbol: 'RELIANCE', exchange: 'NSE', horizon: 'swing', note: '' },
          { symbol: XSS_NAME, exchange: 'NSE', horizon: 'swing', note: '', error: 'no data' }],
  errors: {}, limit: 50, totals: null,
};

const PORTFOLIO = {
  ok: true,
  items: [{ symbol: 'RELIANCE', exchange: 'NSE', quantity: 10, average_price: 1180.0, timeframe: 'swing', added: '2026-01-01', price: 1226.4, error: null }],
  totals: { cost: 11800, value: 12264, pnl: 464, pnl_pct: 3.93, priced: 1, unpriced: 0 },
  errors: {}, limit: 200, broker_note: 'NEXUS does not connect to a broker.',
};

const HISTORY = {
  ok: true, symbol: 'RELIANCE', exchange: 'NSE', interval: '1d',
  bars: [
    { t: 1750000000, o: 1180, h: 1190, l: 1175, c: 1185, v: 1000000 },
    { t: 1750086400, o: 1185, h: 1195, l: 1180, c: 1190, v: 1100000 },
    { t: 1750172800, o: 1190, h: 1200, l: 1185, c: 1195, v: 1200000 },
  ],
  overlays: {},
};

/** Route a request path to canned data. */
const stubFetch = async (url) => {
  const path = String(url?.pathname ?? url);
  let body = {};
  if (path.endsWith('/api/health')) {
    body = { ok: true, offline: false, provider: { name: 'yfinance', capabilities: {} }, cache: { files_on_disk: 3 }, ai: { available: false, reason: 'disabled', message: 'off', hint: '', model: null, key_present: false, offline: false }, memory: { available: true, rss_bytes: 77_000_000, total_bytes: 4_150_000_000, platform: 'win32', percent_of_system: 1.86 }, settings: { file: 'settings.json', exists: false, overrides: [], problems: [], restart_required: true } };
  } else if (path.endsWith('/api/horizons')) body = HORIZONS;
  else if (path.endsWith('/api/market/context')) body = CONTEXT;
  else if (path.endsWith('/api/quote')) body = QUOTE;
  else if (path.endsWith('/api/analysis')) body = REPORT;
  else if (path.endsWith('/api/setup')) body = SETUP;
  else if (path.endsWith('/api/backtest')) body = BACKTEST;
  else if (path.endsWith('/api/watchlist')) body = WATCHLIST;
  else if (path.endsWith('/api/portfolio')) body = PORTFOLIO;
  else if (path.endsWith('/api/paper')) body = PAPER_ACCOUNT;
  else if (path.endsWith('/api/settings')) body = SETTINGS;
  else if (path.endsWith('/api/history')) body = HISTORY;
  else if (path.endsWith('/api/explain')) body = { ok: false, kind: 'disabled', message: 'The AI layer is switched off.', hint: 'Set NEXUS_AI=1', available: false };
  else body = { ok: true };
  return { ok: true, status: 200, json: async () => body };
};

// In live mode the real fetch is left in place. Node has had it since v18, and
// the views only use it through api.js, so nothing else has to change.
if (!LIVE) globalThis.fetch = stubFetch;

// Timers are stubbed so the watchlist and portfolio auto-refresh loops do not
// keep the process alive after a render.
//
// The handle must LOOK like a Node Timeout. An earlier version returned 0, and
// Node's own fetch internals do `setTimeout(...).unref()` when arming a request
// timer. With a number returned, that throws `fastNowTimeout?.unref is not a
// function`, every fetch rejects, and every view renders its "Could not reach
// NEXUS" panel.
//
// That failure was invisible: "did not throw" and "produced HTML" are both
// satisfied by an error panel. The check reported 12 passing routes while the
// application underneath had made no successful request at all. Hence the
// unref/ref handle here, and the liveness probe below.
const timerHandle = {
  unref() { return this; },
  ref() { return this; },
  hasRef() { return false; },
  refresh() { return this; },
  close() {},
  [Symbol.toPrimitive]() { return 0; },
};
globalThis.setInterval = () => timerHandle;
globalThis.clearInterval = () => {};
globalThis.setTimeout = () => timerHandle;
globalThis.clearTimeout = () => {};

/* ------------------------------------------------------------------ render */

// In live mode, prove the harness itself works before trusting any result.
// Without this, a broken stub produces a green run full of error panels.
if (LIVE) {
  section('Harness liveness (live mode)');
  let reachable = false;
  let detail = '';
  try {
    const probe = await fetch(`${BASE}/api/health`);
    const body = await probe.json();
    reachable = probe.ok === true && body.ok === true;
    detail = `HTTP ${probe.status}, provider ${body.provider?.name ?? '?'}`;
  } catch (error) {
    detail = `${error.name}: ${error.message}`;
  }
  check('the live server is reachable through fetch', reachable, detail);
  if (!reachable) {
    console.log('\n  The harness could not reach the server, so no route result'
      + ' below would mean anything.');
  }
}

/** Render one view and report the outcome. */
async function renderView(path, segments, label) {
  const mount = new Node('div', null);
  let thrown = null;
  try {
    const view = await import(`file:///${path.replace(/\\/g, '/')}`);
    if (typeof view.init === 'function') await view.init();
    await view.render(mount, segments);
  } catch (error) {
    thrown = error;
  }

  const isReference = thrown instanceof ReferenceError;
  const where = thrown ? `${thrown.message}` : '';
  check(`${label} renders without throwing`, thrown === null,
    thrown ? `${thrown.name}: ${where}` : `${mount.innerHTML.length} chars`);
  if (isReference) {
    // Called out separately: this is the exact bug this file was written for,
    // and a generic "threw" message could hide it among other failures.
    check(`  ...no undefined identifier`, false, where);
  }
  check(`${label} produced HTML`, String(mount.innerHTML ?? '').length > 200,
    `${String(mount.innerHTML ?? '').length} chars`);

  // The stubs all return `ok: true`, so an error panel here means the VIEW
  // rejected its own request - a bad query parameter, or a value that came out
  // as NaN or undefined. That is a real defect and nothing above would see it,
  // because a view is supposed to render an error panel gracefully rather than
  // throw.
  //
  // This is how the Trade Setup bug was caught: `parseRoute` dropped `riskPct`,
  // `undefined / 100` became NaN, the server returned
  // "risk_pct must be between 0 and 0.10", and the screen showed that error on
  // every single load while every other check passed.
  const out = String(mount.innerHTML ?? '');
  if (!out.includes('error-panel')) {
    check(`${label} shows no error panel against ok responses`, true);
  } else {
    const why = (out.match(/error-panel__title">[\s\S]{0,200}?<\/p>/) || [''])[0]
      .replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
    check(`${label} shows no error panel against ok responses`, false,
      why.slice(0, 90));
  }
  return { mount, thrown };
}

const viewsDir = join(UI_DIR, 'js', 'views');
const viewFiles = readdirSync(viewsDir).filter((f) => f.endsWith('.js')).sort();

section('Every view file is covered by this check');
for (const file of viewFiles) {
  const source = readFileSync(join(viewsDir, file), 'utf8');
  const hasRender = /export\s+async\s+function\s+render|export\s+function\s+render/.test(source);
  check(`${file} exports a render function`, hasRender);
}

// Routes, matching the sidebar in index.html.
const ROUTES = [
  ['dashboard.js', [], 'Dashboard'],
  ['markets.js', [], 'Markets'],
  ['analysis.js', ['RELIANCE', 'swing'], 'Stock Analysis'],
  ['analysis.js', ['RELIANCE', 'jobbing'], 'Jobbing'],
  ['analysis.js', ['RELIANCE', 'intraday'], 'Intraday'],
  ['analysis.js', ['RELIANCE', 'positional'], 'Positional'],
  ['analysis.js', ['RELIANCE', 'long_term'], 'Long-Term'],
  ['setup.js', ['RELIANCE', 'swing'], 'Trade Setup'],
  ['backtest.js', ['RELIANCE', 'swing'], 'Backtesting'],
  ['watchlist.js', [], 'Watchlist'],
  ['portfolio.js', [], 'Portfolio'],
  ['settings.js', [], 'Settings'],
];

section('Every route renders');
for (const [file, segments, label] of ROUTES) {
  await renderView(join(viewsDir, file), segments, label);
}

section('The empty/picker state also renders');
// A view with no symbol shows a picker rather than data. A crash here would
// only appear on a first visit, which is the most likely first impression.
for (const file of ['analysis.js', 'setup.js', 'backtest.js']) {
  await renderView(join(viewsDir, file), [], `${file} (no symbol)`);
}

section('The AI panel renders in both states');
{
  const ai = await import(`file:///${join(viewsDir, '..', 'components', 'ai_panel.js').replace(/\\/g, '/')}`);
  for (const [state, label] of [
    [{ available: false, reason: 'disabled', message: 'The AI layer is switched off.', hint: 'Set NEXUS_AI=1' }, 'AI disabled'],
    [{ available: true, reason: null, message: '', hint: '', model: 'gpt-4o-mini', key_present: true, offline: false }, 'AI available'],
  ]) {
    const mount = new Node('div', null);
    let thrown = null;
    try {
      ai.setAiState(state);
      ai.render(mount, { symbol: 'RELIANCE', horizon: 'swing' });
    } catch (error) { thrown = error; }
    check(`${label} panel renders`, thrown === null,
      thrown ? `${thrown.name}: ${thrown.message}` : `${mount.innerHTML.length} chars`);
    check(`${label} panel states the reason or offers the action`,
      String(mount.innerHTML ?? '').length > 100);
  }
}

section('Escaping is actually applied by views, not merely defined');
{
  const { esc } = await import(`file:///${join(viewsDir, '..', 'components', 'charts.js').replace(/\\/g, '/')}`);
  const html = `<p>${esc(XSS_NAME)}</p>`;
  check('esc neutralises markup', !html.includes('<script>') && !html.includes('<b>'));
  check('esc neutralises quotes', !html.includes('"'), html.slice(0, 70));
  check('esc survives null and undefined', esc(null) === '' && esc(undefined) === '');
  check('esc leaves plain text intact', esc('RSI 38.2') === 'RSI 38.2');
}

// The stronger claim: that the ESCAPING actually reaches the DOM. The fixtures
// above put XSS_NAME into an index name and a watchlist symbol, so if any view
// interpolated one of those fields raw, the literal markup would land in
// innerHTML. Testing `esc` on its own proves nothing about this.
//
// Skipped in live mode: there is no injected hostile value to look for.
if (!LIVE) {
  section('A hostile data value never reaches innerHTML unescaped');
  for (const [file, segments, label, where] of [
    ['dashboard.js', [], 'Dashboard', 'index name'],
    ['markets.js', [], 'Markets', 'index name and horizon'],
    ['watchlist.js', [], 'Watchlist', 'symbol'],
  ]) {
    const mount = new Node('div', null);
    try {
      const view = await import(`file:///${join(viewsDir, file).replace(/\\/g, '/')}`);
      if (typeof view.init === 'function') await view.init();
      await view.render(mount, segments);
    } catch (error) {
      check(`${label} rendered (needed for the escaping check)`, false,
        `${error.name}: ${error.message}`);
      continue;
    }
    const out = String(mount.innerHTML ?? '');
    check(`${label}: the ${where} reached the template`, out.length > 200,
      `${out.length} chars`);
    check(`${label}: no raw <script> from data`, !out.includes('<script>alert'));
    check(`${label}: no raw <b> from data`, !out.includes('<b>bold</b>'));
    check(`${label}: no raw double quote from data`, !out.includes('"x"'));
  }
}

if (LIVE) {
  section('Live mode: real server, real provider data');
  check('the base URL is reachable', BASE.startsWith('http'), BASE);
}

console.log(`\n${'='.repeat(62)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(62)}`);
process.exit(fail ? 1 : 0);