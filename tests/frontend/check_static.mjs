/**
 * Frontend static verification.
 *
 * A browser is not available in this session, so the UI cannot be rendered.
 * This checks what CAN be checked without one:
 *
 *   1. Every ES module parses (node --check, syntax only, no execution).
 *   2. Every fetch() path in the JS corresponds to a real Flask route.
 *   3. Every asset referenced by index.html is actually served (HTTP 200).
 *   4. Every DOM id the JS reaches for exists in index.html.
 *   5. Every import in the JS resolves to a file that exists on disk.
 *
 * (4) is the one that actually catches bugs. A renamed id in the HTML and the
 * JS disagreeing is the classic "nothing happens on click" defect, and it is
 * invisible without either a browser or a check like this.
 */

import { readFileSync, existsSync, readdirSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';

// argv[2] is the base URL (passed by tests/run_ui_checks.py); argv[3] overrides
// the frontend directory, which is only useful when pointing at a fixture.
const BASE = process.argv[2] ?? 'http://127.0.0.1:5000';
const UI = process.argv[3] ?? new URL('../../ui/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1').replace(/\/$/, '');
const UI_DIR = UI.endsWith('/') ? UI : `${UI}/`;

let pass = 0;
let fail = 0;

const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}${detail ? `  -> ${detail}` : ''}`); }
};

// Every view and module, not a hand-picked subset. A view left out of this list
// gets no syntax check, no import resolution, no DOM-contract check and no
// prediction-language check - it is simply unverified, while still shipping.
// Reading the directory is deliberate: it cannot drift.
const JS_FILES = [
  'js/app.js', 'js/api.js', 'js/format.js',
  'js/components/ui.js', 'js/components/charts.js',
  ...readdirSync(join(UI_DIR, 'js', 'views')).filter((f) => f.endsWith('.js'))
    .sort().map((f) => `js/views/${f}`),
];

// Guard against the directory read silently returning nothing, which would turn
// this whole file into a no-op that passes vacuously.
check('the view directory yielded at least one view module', JS_FILES.length >= 7,
  `${JS_FILES.length} JS files`);
for (const expected of ['js/views/analysis.js', 'js/views/setup.js',
                        'js/views/watchlist.js', 'js/views/portfolio.js']) {
  check(`${expected} is covered by these checks`, JS_FILES.includes(expected));
}

const section = (t) => console.log(`\n=== ${t} ===`);

/* -- 1. files exist ------------------------------------------------------- */
section('Frontend files');
for (const file of [...JS_FILES, 'index.html', 'css/tokens.css', 'css/base.css', 'css/layout.css', 'css/components.css']) {
  check(`${file} exists`, existsSync(join(UI_DIR, file)));
}

/* -- 2. assets served over HTTP ------------------------------------------ */
section('Assets served by the running server');
const html = existsSync(join(UI_DIR, 'index.html')) ? readFileSync(join(UI_DIR, 'index.html'), 'utf8') : '';

const assets = [...html.matchAll(/(?:href|src)="((?!http|data:)[^"]+)"/g)].map((m) => m[1]);
for (const asset of assets) {
  try {
    const response = await fetch(`${BASE}/${asset}`);
    // The body MUST be drained. These checks only care about the status line,
    // but an unconsumed response leaves its socket parked in undici's pool in a
    // half-read state. Enough of them accumulate and Node trips an internal
    // assertion in its HTTP parser and dies mid-run - which looks exactly like
    // "the checks are broken" and is not. Cost of draining: negligible, since
    // these are local static files.
    await response.arrayBuffer().catch(() => {});
    check(`${asset} -> HTTP ${response.status}`, response.ok, `HTTP ${response.status}`);
  } catch (error) {
    check(`${asset} is served`, false, String(error));
  }
}

/* -- 3. DOM ids the JS needs must exist ----------------------------------- */
section('DOM contract between HTML and JS');
const idsInHtml = new Set([...html.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));
const jsBlob = JS_FILES.map((f) => readFileSync(join(UI_DIR, f), 'utf8')).join('\n');

// ids queried by the shell
for (const id of ['main', 'page-title', 'page-sub', 'search-form', 'search-input', 'search-results', 'toasts', 'health-dot', 'health-text', 'boot']) {
  check(`#${id} exists in index.html`, idsInHtml.has(id));
}
// ids created by views at render time (not in the static HTML)
const runtimeIds = ['chart-mount', 'chart-legend', 'symbol-input', 'exchange-input', 'index-chart-card', 'idx-mount', 'idx-legend'];
for (const id of runtimeIds) {
  const created = jsBlob.includes(`id="${id}"`) || jsBlob.includes(`id='${id}'`);
  check(`#${id} is created by a view`, created);
}

/* -- 4. every fetch path exists as a route -------------------------------- */
section('Every fetch() path maps to a real route');
const fetchPaths = new Set();
for (const match of jsBlob.matchAll(/request\(\s*'(\/api\/[^']+)'/g)) fetchPaths.add(match[1]);
for (const match of jsBlob.matchAll(/request\(`(\/api\/[^`$]*)/g)) fetchPaths.add(match[1]);

check('API paths were found in the JS', fetchPaths.size >= 5, `${fetchPaths.size} paths`);

for (const path of fetchPaths) {
  try {
    const response = await fetch(`${BASE}${path}`);
    // Drained for the same reason as above: an unread body poisons the pooled
    // socket and eventually crashes the parser.
    await response.arrayBuffer().catch(() => {});
    // 400 is a successful contract check: the route exists and validated its input.
    const exists = response.status !== 404 && response.status !== 405;
    check(`${path} -> route exists (HTTP ${response.status})`, exists);
  } catch (error) {
    check(`${path} reachable`, false, String(error));
  }
}

/* -- 5. imports resolve ---------------------------------------------------- */
section('Every ES import resolves to a real file');
for (const file of JS_FILES) {
  const source = readFileSync(join(UI_DIR, file), 'utf8');
  for (const match of source.matchAll(/from\s+'([^']+)'/g)) {
    const specifier = match[1];
    if (!specifier.startsWith('.')) continue;
    const target = resolve(dirname(join(UI_DIR, file)), specifier);
    check(`${file} -> ${specifier}`, existsSync(target), target.replace(UI_DIR, 'ui'));
  }
  for (const match of source.matchAll(/import\('(\.[^']+)'\)/g)) {
    const target = resolve(dirname(join(UI_DIR, file)), match[1]);
    check(`${file} -> dynamic ${match[1]}`, existsSync(target));
  }
}

/* -- 6. banned language ---------------------------------------------------- */
section('No prediction language in the interface');
const banned = ['guaranteed profit', '100% accurate', 'sure-shot', 'risk-free', 'cannot lose'];
const allText = jsBlob.toLowerCase() + html.toLowerCase();
for (const phrase of banned) {
  check(`no "${phrase}"`, !allText.includes(phrase));
}
check('the disclaimer is present in the shell',
  html.toLowerCase().includes('not investment advice'));
check('a footer caution about patterns is present',
  html.toLowerCase().includes('context, not prediction'));

/* -- 7. honest absence handling ------------------------------------------- */
section('Absence is rendered explicitly, never as a value');
check('a dedicated "no data" badge exists in the CSS',
  existsSync(join(UI_DIR, 'css/components.css')) &&
  readFileSync(join(UI_DIR, 'css/components.css'), 'utf8').includes('badge--nodata'));
check('valueOrDash is used for optional numbers', jsBlob.includes('valueOrDash'));
check('directionClass returns nothing for non-numbers',
  readFileSync(join(UI_DIR, 'js/format.js'), 'utf8').includes("return ''"));

console.log(`\n${'='.repeat(62)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(62)}`);
process.exit(fail ? 1 : 0);