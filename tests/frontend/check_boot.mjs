/**
 * SHELL BOOT - the regression test for a crash that every other check missed.
 *
 * WHAT HAPPENED
 * -------------
 * `ui/js/app.js` had a temporal dead zone violation: `wireSearch()` read the
 * local `const close` before its declaration was evaluated. Every call to
 * `wireSearch()` therefore threw
 *
 *     ReferenceError: Cannot access 'close' before initialization
 *
 * `boot()` calls `wireSearch()` first thing, and `boot().catch(...)` rendered
 * "NEXUS could not start" with the error text. The application did not load at
 * all - no dashboard, no navigation, nothing.
 *
 * WHY NOTHING CAUGHT IT
 * ---------------------
 * Because nothing ever BOOTED the shell.
 *
 *   - `check_render.mjs` imports view modules and calls `render()` directly.
 *   - `live_view_dump.py` does the same, in Node, against a live server.
 *   - `check_static.mjs` greps source text.
 *
 * All three can pass perfectly while `app.js` - the one module that wires
 * everything together at startup - throws on its very first line of real work.
 * A browser is the only thing that runs `boot()`, and no automated check was
 * running one. That is the gap this file closes.
 *
 * WHAT IT DOES
 * -------------
 * It imports `app.js`, which EVALUATES it and runs the real `boot()` against a
 * DOM built from the ids `index.html` actually declares, then drives the real
 * router through every sidebar route asserting that no error panel appears.
 *
 * This is an evaluation, not a grep. Putting the two lines back the way they
 * were makes this file fail, which is the entire point of it.
 */

import { installDom, settle } from './dom_mock.mjs';

const BASE = process.argv[2] || 'http://127.0.0.1:5000';

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};
const section = (t) => console.log(`\n-- ${t} --`);

const dom = installDom({ origin: BASE, hash: '#/dashboard' });
const { byId, main, navigate, documentListeners, windowListeners } = dom;

const uncaught = [];
process.on('uncaughtException', (e) => uncaught.push(String(e)));
process.on('unhandledRejection', (e) => uncaught.push(String(e)));

/* ====================================================================== */
section('the shell evaluates and boots');

let bootError = null;
try {
  // Importing this RUNS boot(). That is the point of this file.
  await import('file:///C:/TRADING/ui/js/app.js');
  await settle();
} catch (error) {
  bootError = error;
}

check('app.js evaluates and boots without throwing', bootError === null,
  bootError ? String(bootError).slice(0, 140) : 'boot() completed');

const bootHtml = main().innerHTML ?? '';

check('no uncaught error escaped the boot',
  uncaught.filter((e) => !/Not implemented/.test(e)).length === 0,
  uncaught.slice(0, 2).join(' | '));
check('the boot catch handler did NOT render "could not start"',
  !/could not start/i.test(bootHtml),
  /could not start/i.test(bootHtml) ? bootHtml.slice(0, 140) : 'no fatal panel');
check('the boot catch handler did NOT render an error panel',
  !bootHtml.includes('error-panel'),
  bootHtml.includes('error-panel') ? bootHtml.slice(0, 140) : 'no error panel');
check('boot did not leave the fatal placeholder from index.html in place',
  !bootHtml.includes('id="boot"'),
  'the loading placeholder was replaced');

/* ====================================================================== */
section('the specific defect: a temporal dead zone on `close`');

/**
 * Reproduce the failure mode in isolation, so the test states WHY the ordering
 * matters rather than only checking that things work now.
 *
 * `var published` is declared first on purpose. Without it the assignment target
 * is the thing that throws - "published is not defined" - which is a different
 * error and would prove nothing about `close`.
 */
function readBeforeDeclaration() {
  var published;                    // eslint-disable-line no-var
  published = close;                // read before declaration - the original bug
  const close = () => 'hidden';
  return published;
}

let tdzMessage = '';
try {
  readBeforeDeclaration();
} catch (error) {
  tdzMessage = String(error);
}
check('reading a block-scoped const before its declaration throws that ReferenceError',
  /Cannot access 'close' before initialization/.test(tdzMessage),
  tdzMessage.slice(0, 90) || 'no throw');

check('the shipped shell does NOT do that',
  bootError === null && !/could not start/i.test(bootHtml),
  'wireSearch() read `close` only after its declaration was evaluated');

/* ====================================================================== */
section('the command bar is wired, which is what the TDZ broke');

check('the shell found the search input',
  (byId.get('search-input').listeners.keydown ?? []).length > 0,
  `${(byId.get('search-input').listeners.keydown ?? []).length} keydown listeners`);
check('the shell found and wired the search form',
  (byId.get('search-form').listeners.submit ?? []).length > 0,
  `${(byId.get('search-form').listeners.submit ?? []).length} submit listeners`);
check('the suggestion list exists and starts hidden, as index.html declares it',
  byId.get('search-results') !== undefined && byId.get('search-results').hidden === true);
check('the outside-click dismissal was attached',
  (documentListeners.get('click') ?? []).length > 0, 'click listener on document');

/* ====================================================================== */
section('the router is live and every sidebar route renders');

check('the shell registered a hashchange handler',
  (windowListeners.get('hashchange') ?? []).length > 0,
  'navigation is wired');

const ROUTES = [
  ['#/dashboard', 'Dashboard'],
  ['#/markets', 'Markets'],
  ['#/analysis/TCS/intraday', 'Stock Analysis'],
  ['#/setup/TCS/intraday', 'Trade Setup'],
  ['#/backtest/TCS/intraday', 'Backtesting'],
  ['#/compare/TCS,INFY/intraday', 'Compare'],
  ['#/watchlist', 'Watchlist'],
  ['#/portfolio', 'Portfolio'],
  ['#/paper', 'Paper Trading'],
  ['#/settings', 'Settings'],
];

const seen = new Map();

for (const [hash, name] of ROUTES) {
  let threw = null;
  try {
    await navigate(hash);
  } catch (error) {
    threw = error;
  }
  const html = main().innerHTML ?? '';
  seen.set(name, html);

  check(`${name.padEnd(15)} routes without throwing`, threw === null,
    threw ? String(threw).slice(0, 110) : 'ok');
  check(`${name.padEnd(15)} rendered real content`, html.length > 150,
    `${html.length} chars`);
  check(`${name.padEnd(15)} has NO error panel`, !html.includes('error-panel'),
    html.includes('error-panel')
      ? (/<p>([^<]{0,140})/.exec(html) ?? [, 'error panel'])[1]
      : 'clean');
  check(`${name.padEnd(15)} has no "could not start"`,
    !/could not start/i.test(html), 'clean');
}

/* ====================================================================== */
section('the same route reached twice, which the shell must survive');

await navigate('#/dashboard');
const first = main().innerHTML ?? '';
await navigate('#/analysis/TCS/intraday');
await navigate('#/dashboard');
const second = main().innerHTML ?? '';
check('revisiting a view re-renders it', second.length > 150 && !second.includes('error-panel'),
  `${second.length} chars`);
check('the repeated render produced the same output as the first',
  first.replace(/\d/g, '') === second.replace(/\d/g, ''),
  'stable across a round trip');

/* ====================================================================== */
section('nothing anywhere in the shell reads a binding before it is ready');

check('no error panel on the final route', !main().innerHTML.includes('error-panel'),
  main().innerHTML.slice(0, 70));
check('no uncaught errors accumulated across nine routes',
  uncaught.length === 0, uncaught.slice(0, 2).join(' | '));
check('no route produced a "could not load the view" fatal',
  ![...seen.values()].some((h) => /Could not load/i.test(h)),
  'every view module loaded');

console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);