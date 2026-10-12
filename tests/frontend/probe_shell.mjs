// Boots the real application shell and prints what ended up in #main for one or
// more routes, in full. Diagnostic only - `check_boot.mjs` is the regression test.
//
// Routes are comma-separated and driven in order, the way a person clicking
// through the sidebar would.
//
// Run:  node tests/frontend/probe_shell.mjs [baseUrl] [#/a/#/b]

import { installDom, settle } from './dom_mock.mjs';

const BASE = process.argv[2] || 'http://127.0.0.1:5000';
// Routes are separated by `;`, NOT by a comma: a compare route legitimately
// contains commas (`#/compare/TCS,INFY/intraday`), and a comma separator would
// split it into two nonsense routes.
const ROUTES = (process.argv[3] || '#/dashboard')
  .split(';')
  .map((h) => h.trim())
  .filter(Boolean);

const dom = installDom({ origin: BASE, hash: ROUTES[0] });
const { main, navigate } = dom;

const uncaught = [];
process.on('uncaughtException', (e) => uncaught.push(String(e)));
process.on('unhandledRejection', (e) => uncaught.push(String(e)));

// Importing this runs boot(), exactly as a browser would.
await import('file:///C:/TRADING/ui/js/app.js');
await settle();

console.log('='.repeat(74));
console.log('SHELL BOOT PROBE');
console.log('='.repeat(74));

for (const hash of ROUTES) {
  if (hash !== ROUTES[0]) await navigate(hash);
  await settle(120);

  const html = main().innerHTML ?? '';
  const message = /error-panel__title">([^<]*)<\/p>\s*<p>([^<]*)/.exec(html);
  const fatal = /error-panel__title">([^<]*)<\/p>\s*<p>([^<]*)/.exec(html);

  console.log(`\n=== ${hash} ===`);
  console.log(`  chars       : ${html.length}`);
  console.log(`  error panel : ${html.includes('error-panel')}`);
  if (message) {
    console.log(`  title       : ${message[1].trim()}`);
    console.log(`  message     : ${message[2].slice(0, 220)}`);
  }
  if (/could not start/i.test(html)) {
    console.log(`  FATAL       : ${fatal ? fatal[2].slice(0, 200) : ''}`);
  }
  if (process.env.SHOW_HTML) {
    console.log('\n--- #main ---\n');
    console.log(html.slice(0, Number(process.env.SHOW_HTML)));
  }
}

if (uncaught.length) {
  console.log(`\nuncaught: ${uncaught.slice(0, 3).join(' | ')}`);
}
console.log(`\ndone. uncaught errors: ${uncaught.length}`);
process.exit(0);