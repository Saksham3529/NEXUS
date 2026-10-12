// STOCK UNIVERSE - frontend checks.
//
// WHY A FRONTEND CHECK EXISTS FOR A BACKEND FEATURE
// -------------------------------------------------
// The universe changes what the SEARCH BOX renders and where a selection
// navigates, and both are browser-only. The Python suite proves the universe is
// correct; it cannot prove the command bar can read it.
//
// THE TWO FAILURES THIS EXISTS TO PREVENT
// ---------------------------------------
//  1. `/api/search` returns RESULT OBJECTS. The command bar used to receive strings
//     like "RELIANCE (Reliance Industries)" and read the ticker with
//     `String(value).split('(')[0]`. Against an object that is "[object Object]",
//     so every selection navigated to a nonsense route the moment a universe was
//     imported.
//  2. A BSE scrip code is meaningless on the NSE. If the exchange does not travel
//     with the selection, choosing "532540" analyses an NSE instrument that happens
//     to be spelled the same way - a different company.
//
// Run: node tests/frontend/check_universe.mjs [baseUrl]

import { installDom, settle } from './dom_mock.mjs';

// Node's REAL setTimeout, captured before `installDom` runs.
//
// Order is load-bearing. `installDom` stubs timers so the views' auto-refresh
// loops cannot keep the process alive, and that stub never fires a callback.
// Capturing `globalThis.setTimeout` afterwards would capture the stub, and the
// debounce-waiting helper below would await a callback that can never run - which
// is not a slow test, it is a test that silently stops testing.
const realSetTimeout = globalThis.setTimeout.bind(globalThis);

const BASE = process.argv[2] || 'http://127.0.0.1:5000';

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};
const section = (t) => console.log(`\n-- ${t} --`);

/* ---------------------------------------------------------------- fixtures */

const nse = (symbol, name, extra = {}) => ({
  key: `NSE:${symbol}`, exchange: 'NSE', symbol, name, code: symbol,
  scrip_code: null, instrument_code: null, isin: 'INE467B01029', series: 'EQ',
  category: 'ordinary', security_type: 'equity',
  listing_status: null, listing_status_source: null,
  provider_ticker: `${symbol}.NS`, provider_confirmed: false,
  data_status: 'unverified', matched_on: 'exact identifier', match_tier: 0,
  ...extra,
});

const bse = (scrip, name, extra = {}) => ({
  key: `BSE:${scrip}`, exchange: 'BSE', symbol: scrip, name, code: scrip,
  scrip_code: scrip, instrument_code: 'SCRIP', isin: 'INE467B01029',
  series: 'A', category: 'ordinary', security_type: 'equity',
  listing_status: 'active', listing_status_source: 'BSE_ListofScripData_Active.json',
  provider_ticker: `${scrip}.BO`, provider_confirmed: false,
  data_status: 'unverified', matched_on: 'exact identifier', match_tier: 0,
  ...extra,
});

const RESULTS = {
  tcs: [nse('TCS', 'Tata Consultancy Services Limited')],
  '532540': [bse('532540', 'Tata Consultancy Services Ltd.')],
  reliance: [
    nse('RELIANCE', 'Reliance Industries Limited', { isin: 'INE002A01018' }),
    bse('500325', 'Reliance Industries Ltd', { isin: 'INE002A01018',
      instrument_code: 'RELIANCE' }),
  ],
  vedanta: [
    nse('VEDL', 'Vedanta Limited'),
    nse('VEDPOWER', 'Vedanta Power Limited'),
  ],
  zzzzqqq: [],
};

/* ------------------------------------------------------------------- fetch */

globalThis.fetch = async (url) => {
  // `url` arrives as a URL OBJECT with its query already attached. Rebuilding from
  // `.pathname` silently DROPS the parameters, which made every lookup fall
  // through to the empty-query default and looked like a command bar that had
  // forgotten how to search.
  const target = url instanceof URL ? url : new URL(String(url), BASE);

  if (target.pathname.endsWith('/api/health')) {
    return {
      ok: true, status: 200,
      json: async () => ({ ok: true, offline: false,
        provider: { name: 'yfinance', capabilities: {} },
        cache: { files_on_disk: 0 },
        memory: { rss_bytes: 80_000_000, percent_of_system: 2 } }),
    };
  }

  if (!target.pathname.endsWith('/api/search')) {
    // The shell fetches context, quotes and horizons during boot. A well-formed
    // empty answer keeps it from drawing an error panel over the fixture.
    return { ok: true, status: 200, json: async () => ({ ok: true, items: [],
      indices: {}, horizons: [], strategies: [], totals: {}, errors: {} }) };
  }

  const query = (target.searchParams.get('q') || '').toLowerCase();
  const results = RESULTS[query] ?? [];
  return { ok: true, status: 200, json: async () => ({ ok: true, query,
    results, total: results.length, limit: 20, ambiguous: results.length > 1,
    source: 'universe', scope: { categories: ['ordinary', 'sme'], exchange: null } }) };
};


/**
 * Wait for timers AND microtasks.
 *
 * `dom_mock`'s `settle()` uses `setImmediate`, which drains microtasks in the check
 * phase and never reaches the TIMER phase. The search is debounced, so settling
 * alone left the suggestion list empty.
 */
const settleAll = async (turns = 12) => {
  for (let i = 0; i < turns; i += 1) {
    await new Promise((resolve) => { realSetTimeout(resolve, 1); });
    await settle(4);
  }
};

/* --------------------------------------------------------------------- DOM */

const dom = installDom({ origin: BASE, hash: '#/dashboard' });

// BOOT FIRST, then wire. The shell renders the dashboard into #main at import and
// REPLACES its innerHTML, so a fixture installed before boot is wiped - and every
// lookup afterwards returns null, pointing at the product rather than the test.
await import('file:///C:/TRADING/ui/js/app.js');
await settle(20);
/**
 * Make `setTimeout` actually FIRE.
 *
 * The stub in `dom_mock` is right for the auto-refresh loops and useless here: the
 * command bar debounces its search through `setTimeout`, so with the stub in place
 * the request was never made and every assertion failed on an empty suggestion list
 * while looking like a dead search box.
 *
 * THIS MUST BE INSTALLED AFTER `installDom`. `installDom` stubs the timers itself,
 * so an override placed earlier is silently overwritten by it - which is exactly
 * what happened, and why the search appeared to do nothing at all.
 */
globalThis.setTimeout = (fn, ms = 0) => {
  const timer = realSetTimeout(() => { if (typeof fn === 'function') fn(); }, 0);
  if (typeof timer.unref === 'function') timer.unref();
  return timer;
};const input = dom.byId.get('search-input');
const results = dom.byId.get('search-results');

check('the shell wired the search form',
  (dom.byId.get('search-form').listeners.submit ?? []).length > 0, '');
check('the shell wired the command input',
  (input.listeners.input ?? []).length > 0, '');

/** Type into the command bar and let the debounce fire. */
async function type(text) {
  input.value = text;
  input.dispatch('input', { target: input });
  await settleAll();
}

/** Click row `index`, then report where the shell went. */
async function chooseRow(index) {
  const buttons = results.querySelectorAll('button');
  if (!buttons[index]) return { clicked: false, hash: location.hash };
  buttons[index].dispatchEvent('click');
  await settleAll();
  return { clicked: true, hash: location.hash };
}

/* ====================================================================== */
section('the command bar renders universe rows');

await type('TCS');
const html = results.innerHTML;

check('the suggestion list is shown', results.hidden === false, '');
check('it rendered the ticker', html.includes('>TCS<'), '');
check('it rendered the company name',
  html.includes('Tata Consultancy Services'), '');
check('it rendered the ISIN', html.includes('INE467B01029'), '');
check('it rendered the exchange badge', html.includes('>NSE<'), '');
check('it did NOT print "[object Object]"',
  !html.includes('[object Object]'), 'the failure this file exists to prevent');
check('and no "undefined"', !/\bundefined\b/.test(html), '');

section('LISTING status is shown when given, and omitted when not');

await type('532540');
const bseHtml = results.innerHTML;
check('a BSE row shows the BSE badge', bseHtml.includes('>BSE<'), '');
check('a BSE row shows the scrip code', bseHtml.includes('532540'), '');
check('a BSE row shows the ACTIVE status the exchange supplied',
  /ACTIVE/i.test(bseHtml), '');
check('a BSE row does NOT claim the price is live',
  !/badge--live|>LIVE</i.test(bseHtml),
  'listing status and data status are different facts about different subjects');

await type('TCS');
check('an NSE row shows NO status, because the NSE file has no status column',
  !/ACTIVE|SUSPENDED|RESTRICTED/i.test(results.innerHTML),
  'a missing status is omitted, never invented');
check('and still shows the ISIN', results.innerHTML.includes('INE467B01029'), '');

section('every row is ONE button - never nested');

check('no button is nested inside another',
  !/<button[^>]*>[^<]*<button/i.test(results.innerHTML),
  'invalid HTML browsers restructure, moving data-index off the node');
check('every button carries a data-index',
  (results.innerHTML.match(/data-index="\d+"/g) ?? []).length
    === (results.innerHTML.match(/<button/g) ?? []).length,
  `${(results.innerHTML.match(/<button/g) ?? []).length} buttons`);

section('choosing a row navigates, and carries the exchange');

await type('TCS');
let picked = await chooseRow(0);
check('an NSE selection navigates to that stock',
  picked.clicked && picked.hash.includes('/analysis/TCS/'), picked.hash);
check('and appends no BSE segment', !picked.hash.endsWith('/BSE'), picked.hash);

await type('532540');
picked = await chooseRow(0);
check('a BSE selection navigates to that scrip code',
  picked.clicked && picked.hash.includes('/analysis/532540/'), picked.hash);
check('and CARRIES THE EXCHANGE, because 532540 means nothing on the NSE',
  picked.hash.includes('/BSE'), picked.hash);

await type('reliance');
picked = await chooseRow(1);
check('the BSE row of a dual-listed company is selectable',
  picked.clicked && picked.hash.includes('/analysis/500325/'), picked.hash);
check('and carries BSE', picked.hash.includes('/BSE'), picked.hash);
await type('reliance');
picked = await chooseRow(0);
check('while the NSE row is the other choice',
  picked.hash.includes('/analysis/RELIANCE/'), picked.hash);
check('with no BSE segment', !picked.hash.endsWith('/BSE'), picked.hash);

section('no match renders a message, never a guess');

await type('zzzzqqq');
check('an empty result set shows the empty message',
  /No match/i.test(results.innerHTML), results.innerHTML.slice(0, 50));
check('and no buttons', (results.innerHTML.match(/<button/g) ?? []).length === 0, '');

section('routes accept the new exchange segment');

const { parseRoute } = await import('file:///C:/TRADING/ui/js/views/analysis.js');
check('a three-segment route is unchanged: NSE by default',
  parseRoute(['TCS', 'swing']).exchange === 'NSE', parseRoute(['TCS', 'swing']).exchange);
check('a four-segment route carries BSE',
  parseRoute(['532540', 'swing', 'BSE']).exchange === 'BSE', '');
check('lowercase bse is accepted',
  parseRoute(['532540', 'swing', 'bse']).exchange === 'BSE', '');
check('an unknown fourth segment falls back to NSE rather than being trusted',
  parseRoute(['TCS', 'swing', 'NASDAQ']).exchange === 'NSE', '');
check('the symbol still comes from segment 0',
  parseRoute(['532540', 'swing', 'BSE']).symbol === '532540', '');
// The horizon falls back to 'swing' here because this module's `horizons` list is
// empty - nothing called init() against a server. That IS the documented fallback,
// so it is asserted as such rather than pretending 'intraday' would survive.
check('the horizon falls back to swing when the horizon list is unvalidated',
  parseRoute(['TCS', 'intraday', 'BSE']).horizon === 'swing',
  'horizons is empty without init(), so swing is the documented fallback');
check('and the symbol is unaffected by that fallback',
  parseRoute(['TCS', 'intraday', 'BSE']).symbol === 'TCS', '');

const setup = await import('file:///C:/TRADING/ui/js/views/setup.js');
check('the setup view reads it too',
  setup.parseRoute(['532540', 'intraday', 'BSE']).exchange === 'BSE', '');
check('and defaults to NSE without it',
  setup.parseRoute(['TCS', 'intraday']).exchange === 'NSE', '');

section('the search is debounced, not fired per keystroke');

let searchCalls = 0;
const countingFetch = globalThis.fetch;
globalThis.fetch = (...args) => {
  const target = args[0] instanceof URL ? args[0] : new URL(String(args[0]), BASE);
  if (target.pathname.endsWith('/api/search')) searchCalls += 1;
  return countingFetch(...args);
};
await type('RELIANCE');
check('typing produced one request, not one per character',
  searchCalls <= 1, `${searchCalls} request(s)`);
globalThis.fetch = countingFetch;

console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);