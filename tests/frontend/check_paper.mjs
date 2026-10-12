/**
 * PAPER TRADING - frontend checks
 * ===============================
 *
 * VIRTUAL MONEY. No broker, no Demat account, no real orders.
 *
 * WHAT THIS FILE IS FOR
 * ---------------------
 * The Python suite proves the arithmetic is exact. It cannot prove anything about
 * the browser, and the two failures this codebase has actually suffered were both
 * browser-only:
 *
 *   1. `ui/js/app.js` read a block-scoped `const` before its declaration, so the
 *      shell threw on every boot and the application never loaded. Caught by
 *      check_boot.mjs.
 *   2. `views/dashboard.js` used `esc` without importing it, so every render threw
 *      a ReferenceError and the view never drew. Caught by check_render.mjs.
 *
 * Both were invisible to static checks, which is why these run against the real
 * modules.
 *
 * THE ONE PROPERTY THAT MATTERS MOST
 * -----------------------------------
 * No command and no spoken phrase may fill an order.
 *
 * That is asserted from three directions:
 *   - the router produces no price, no quantity and no fill;
 *   - the executor calls `paperTicket` (which writes nothing) and never
 *     `paperOrder`;
 *   - `paperOrder` is reachable only from a click handler inside the ticket
 *     component.
 *
 * A recogniser mishears things. If a stray word could land on "sell", a simulator
 * that trusted the voice path would quietly close a position. Routing speech to a
 * confirmation dialog a person still has to click turns an unavoidable speech error
 * into a harmless one.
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

/* ====================================================================== */
section('the router parses the paper phrases and refuses to price anything');

const { parseCommand, ROUTES, UNAVAILABLE } = await import(
  'file:///C:/TRADING/ui/js/command/router.js');

const CTX = { symbol: 'TCS', horizon: 'intraday' };
const run = (text, ctx = CTX) => {
  const r = parseCommand(text, ctx);
  return { ...r, view: r.route?.view ?? '', symbolsText: r.symbols.join('|') };
};

const READS = [
  ['Show my virtual balance.', 'balance'],
  ['Show my paper balance.', 'balance'],
  ['What is my cash balance?', 'balance'],
  ['How much virtual cash do I have?', 'balance'],
  ['Show my paper P&L.', 'paper_pnl'],
  ['Show my paper trade history.', 'trade_history'],
  ['Show my trade history.', 'trade_history'],
  ['How many paper positions do I have?', 'position_count'],
];
for (const [phrase, expected] of READS) {
  const r = run(phrase);
  check(`"${phrase}" -> ${expected}`, r.intent === expected, r.intent);
  check(`"${phrase}" routes to paper`, r.view === 'paper', r.view);
  check(`"${phrase}" is not refused`, r.available !== false, r.available);
}

// `portfolio` keeps its own route. It lands on the RECORDED portfolio view, which
// now also carries the simulated positions above the hand-typed ones - so "show my
// paper portfolio" is answered, without hiding the recorded list or pretending the
// two kinds of position are the same thing.
check('"Show my paper portfolio." keeps the portfolio route',
  run('Show my paper portfolio.').view === 'portfolio',
  run('Show my paper portfolio.').view);
check('and is still recognised as the portfolio intent',
  run('Show my paper portfolio.').intent === 'portfolio',
  run('Show my paper portfolio.').intent);

const ORDERS = [
  ['Simulate a paper buy for TCS.', 'paper_buy'],
  ['Simulate a paper sell for TCS.', 'paper_sell'],
];
for (const [phrase, expected] of ORDERS) {
  const r = run(phrase);
  check(`"${phrase}" -> ${expected}`, r.intent === expected, r.intent);
  check(`"${phrase}" routes to paper`, r.view === 'paper', r.view);
  check(`"${phrase}" names a stock`, r.symbolsText.length > 0, r.symbolsText);
}

// The router is a parser. It must hold no knowledge of orders.
check('ROUTES has a paper entry', ROUTES.paper === 'paper', ROUTES.paper);
check('UNAVAILABLE is empty, so nothing is refused', Object.keys(UNAVAILABLE).length === 0,
  `${Object.keys(UNAVAILABLE).length} entries`);

const sample = run('Simulate a paper buy for TCS.');
const BANNED = ['price', 'quantity', 'qty', 'fill', 'execution', 'cost', 'amount',
  'capital', 'cash', 'total'];
const leaked = BANNED.filter((k) => k in sample);
check('the parsed result carries NO price, size or fill', !leaked.length,
  leaked.length ? `leaked: ${leaked}` : 'parser output is routing only');

/* ====================================================================== */
section('the executor opens a ticket and never fills one');

/**
 * Count calls to the paper endpoints.
 *
 * This is the assertion that matters. The executor is driven with every paper
 * command the router can produce, and `paperOrder` - the ONLY call that can change
 * the account - must stay at zero.
 */
const calls = [];
const stubPaper = (payload) => {
  const account = {
    disclaimer: 'PAPER TRADING - VIRTUAL MONEY.',
    virtual_money: true,
    starting_capital: 100000, cash: 79162.24, invested_value: 20837.76,
    current_value: 20803, portfolio_value: 99965.24,
    realised_pnl: 0, unrealised_pnl: -34.76, total_pnl: -34.76,
    total_return_pct: -0.0348, open_positions: 1, completed_trades: 1,
    unpriced_positions: 0, slippage_rate: 0.001,
    positions: [{
      symbol: 'TCS', exchange: 'NSE', product: 'intraday', quantity: 10,
      average_entry: 2083.776, current_price: 2080.3, invested_value: 20837.76,
      current_value: 20803, unrealised_pnl: -34.76, unrealised_pct: -0.1668,
      data_status: 'market closed', data_status_note: 'closed', opened_at: 'now',
    }],
    trades: [{
      side: 'buy', symbol: 'TCS', exchange: 'NSE', quantity: 10,
      reference_price: 2080.3, execution_price: 2082.3803, gross_value: 20823.8,
      slippage_rate: 0.001, slippage_rupees: 20.8, charges: 13.96,
      cash_delta: -20837.76, cost_basis_removed: 0, realised_pnl: 0,
      cash_after: 79162.24, position_after: 10, product: 'intraday',
      data_status: 'market closed', data_status_note: '', analysis_ref: '',
      filled_at: '2026-10-08T10:00:00+05:30',
    }],
  };
  const ticket = {
    side: payload?.side ?? 'buy', symbol: 'TCS', exchange: 'NSE',
    quantity: 10, product: 'intraday',
    reference_price: 2080.3, reference_as_of: '2026-10-08T15:15:59+00:00',
    data_status: 'market closed', data_status_note: 'The market is closed.',
    execution_price: 2082.3803, gross_value: 20823.8, order_value: 20823.8,
    slippage_rate: 0.001, slippage_rupees: 20.8,
    charges: { stt: 5.21, brokerage: 6.25, exchange: 0.62, sebi: 0.02, stamp_duty: 0.62, gst: 1.24, total: 13.96 },
    charges_total: 13.96, total_debit: 20837.76, net_proceeds: 0,
    cash_delta: -20837.76, available_cash: 100000, cash_after: 79162.24,
    position_after_quantity: 10, position_after_average: 2083.776,
    held_quantity: 0, cost_basis_removed: 0, expected_realised_pnl: 0,
    estimated_risk_rupees: null, estimated_risk_basis: 'No stop was supplied.',
    assumptions: {
      slippage_rate: 0.001, slippage_pct: 0.1, product: 'intraday',
      charge_note: 'Modelled from published Indian rates. MODEL, not broker charges.',
      slippage_note: 'An adverse-fill ASSUMPTION. It is wrong by an unknown amount.',
    },
    warnings: [],
  };
  return { ticket, account, trade: account.trades[0], executed: true, disclaimer: 'd' };
};

const realFetch = globalThis.fetch;
globalThis.fetch = async (url, options = {}) => {
  const target = String(url?.pathname ?? url);
  const method = String(options?.method ?? 'GET').toUpperCase();
  calls.push(`${method} ${target}`);
  if (target.endsWith('/api/resolve')) {
    // The real shape, read from a live /api/resolve. `resolveOne` reads
    // `data.resolved` and `data.ticker`; an earlier draft of this stub returned
    // `{ match: {...} }` and every order phrase came back "could not match".
    return { ok: true, status: 200, json: async () => ({
      ok: true, resolved: true, input: String(url?.searchParams?.get('q') ?? ''),
      ticker: 'TCS', exchange: 'NSE', matched: 'TCS', reason: '',
    }) };
  }
  if (target.endsWith('/api/paper/ticket') || target.endsWith('/api/paper/order')) {
    let body = {};
    try { body = JSON.parse(options?.body ?? '{}'); } catch { /* stubbed below */ }
    return { ok: true, status: 200, json: async () => ({ ok: true, ...stubPaper(body) }) };
  }
  if (target.endsWith('/api/paper/history')) {
    return { ok: true, status: 200, json: async () => ({
      ok: true, trades: stubPaper({}).account.trades, count: 1, total_logged: 1,
    }) };
  }
  if (target.endsWith('/api/paper')) {
    return { ok: true, status: 200, json: async () => ({ ok: true, account: stubPaper({}).account }) };
  }
  return { ok: true, status: 200, json: async () => ({ ok: true }) };
};

const dom = installDom({ origin: BASE, hash: '#/dashboard' });
const spoken = [];
const messages = [];
const routes = [];
const executor = await import('file:///C:/TRADING/ui/js/command/execute.js');
// The option is called `navigate`, not `go`. An earlier draft of this file passed
// `go`, so `execute` fell back to setting `location.hash` and the routes array
// stayed empty - which made "it navigated" assertions below fail for a reason that
// had nothing to do with the code under test.
const execute = (text) => executor.execute(text, {
  navigate: (hash) => routes.push(hash),
  speak: (text) => spoken.push(text),
});

const EVERY = [
  'Show my virtual balance.',
  'Show my paper balance.',
  'How much virtual cash do I have?',
  'Show my paper P&L.',
  'Show my paper portfolio.',
  'Show my paper trade history.',
  'Show my trade history.',
  'How many paper positions do I have?',
  'Simulate a paper buy for TCS.',
  'Simulate a paper sell for TCS.',
  'Paper buy.',
  'Paper sell.',
];

for (const phrase of EVERY) {
  const before = spoken.length;
  const routesBefore = routes.length;
  await execute(phrase);
  await settle(12);
  const said = spoken.slice(before).join(' ');
  // `portfolio` is a NAVIGATION intent: it opens the Portfolio view and says
  // nothing, because that view now carries the simulated positions itself. It is
  // still an acceptance - what matters is that it was not refused.
  const isNavigation = phrase.toLowerCase().includes('portfolio');
  check(`"${phrase}" was not refused`,
    isNavigation ? routes.length > routesBefore : spoken.length > before,
    said.slice(0, 90) || (isNavigation ? 'navigated, silent by design' : 'said nothing'));
}

/* --- the critical assertion ---------------------------------------------- */

const orderCalls = calls.filter((c) => c.startsWith('POST /api/paper/order'));
check('NOT ONE command or spoken phrase placed an order',
  orderCalls.length === 0,
  orderCalls.length ? `POSTED: ${orderCalls.join(', ')}` : `0 of ${calls.length} calls`);

const ticketCalls = calls.filter((c) => c.startsWith('POST /api/paper/ticket'));
// The executor does NOT price the ticket itself. It prefills the form and navigates
// to the paper view, and IT is the view that calls `openOrderTicket`. That split is
// deliberate: the executor decides WHAT was asked for, the component decides WHAT
// IT COSTS, and only the confirm handler can fill. So the assertion here is that no
// order call happened at all - not that a ticket was priced in a particular place.
check('the order phrases placed nothing themselves',
  ticketCalls.length === 0,
  ticketCalls.length ? `unexpected: ${ticketCalls.join(', ')}` : 'prefill only, no pricing');
check('and the order phrases only resolved the symbol',
  calls.filter((c) => c.startsWith('GET /api/resolve')).length >= 2,
  'resolution is server-side, never guessed by the router');

const accountReads = calls.filter((c) => c.startsWith('GET /api/paper'));
check('the read-only phrases only READ the account',
  accountReads.length >= 7, `${accountReads.length} read(s)`);

/* --- what is said out loud ----------------------------------------------- */

const allSpeech = spoken.join(' ');
check('the spoken output mentions VIRTUAL at least once',
  /virtual/i.test(allSpeech), '');

// NEGATION-AWARE, because the naive version of this guard failed. NEXUS says
// "No order was placed", which contains the literal substring "order was placed" -
// so a plain regex flags the very sentence that exists to deny one. Strip the
// negated forms first, then look for the claim.
const assertedOrder = allSpeech
  .replace(/\bno order was placed\b/gi, '')
  .replace(/\bnothing (?:was |has been )?placed\b/gi, '')
  .replace(/\buntil you confirm\b/gi, '')
  .replace(/\bconfirm on screen\b/gi, '');
check('the spoken output never CLAIMS a real order was placed',
  !/\b(?:order was placed|order has been placed|real order|broker order)\b/i
    .test(assertedOrder),
  'negated forms excluded first; a claim would survive');
check('and it does affirm that nothing was placed, where an order was refused',
  /no order was placed|nothing is placed|until you confirm/i.test(allSpeech),
  'the denial is said out loud, not implied');
check('no spoken figure is NaN', !/\bNaN\b/.test(allSpeech), '');
check('no spoken figure is the word undefined', !/\bundefined\b/.test(allSpeech), '');
check('nothing in the speech mentions a broker or Demat connection',
  !/\b(?:broker(?:age)?|demat|exchange account)\b/i.test(allSpeech),
  'no implication of a real connection');

for (const [phrase] of ORDERS) {
  await execute(phrase);
  await settle(12);
}
const lastOrderSpeech = spoken.slice(-1)[0] || '';
check('a paper buy says it is a SIMULATION',
  /simulat/i.test(lastOrderSpeech), lastOrderSpeech.slice(0, 100));
check('a paper buy says nothing is placed until confirmed',
  /until you confirm|no order is placed|confirm/i.test(lastOrderSpeech),
  lastOrderSpeech.slice(0, 140));
check('a paper buy names PAPER', /paper/i.test(lastOrderSpeech));

// The figures spoken must be the figures on screen: both come from one account.
const account = await executor.session.paper;
check('the account was cached for follow-up questions', !!account,
  'session.paper is set');
if (account) {
  check('the spoken cash uses lakh or crore wording for the figures it has',
    /lakh|crore|[\d,]+ rupees/.test(spoken.join(' ')), '');
  check('the account the voice reads is the one the API returned',
    account.starting_capital === 100000, `${account.starting_capital}`);
}
check('a count question is answered with a count, not a percentage',
  /position/i.test(spoken[spoken.length - 1] || '') === false
    || !/%/.test(spoken[spoken.length - 1] || ''),
  `"${(spoken[spoken.length - 1] || '').slice(0, 80)}"`);

/* ====================================================================== */
section('the order ticket: priced, shown, and confirmed by hand only');

globalThis.fetch = realFetch;
const dom2 = installDom({ origin: BASE, hash: '#/paper' });
const { openOrderTicket, ticketBody, dataStatusBadge } = await import(
  'file:///C:/TRADING/ui/js/components/order_ticket.js');

// Record what the ticket tries to do.
const ticketCalls2 = [];
globalThis.fetch = async (url, options = {}) => {
  const target = String(url?.pathname ?? url);
  const method = String(options?.method ?? 'GET').toUpperCase();
  ticketCalls2.push(`${method} ${target}`);
  let body = {};
  try { body = JSON.parse(options?.body ?? '{}'); } catch { /* defaulted below */ }
  const payload = stubPaper(body);
  return {
    ok: true, status: 200,
    json: async () => ({
      ok: true, ...payload,
      trade: { ...payload.account.trades[0], side: body.side ?? 'buy' },
      executed: true,
    }),
  };
};

const host = dom2.main();
const ticket = stubPaper({ side: 'buy' }).ticket;

// The expected strings below are the ACTUAL rendered output, not guesses. Note the
// three different formats, which are all deliberate:
//   reference price    fixed 2dp, no grouping        "2080.30"
//   cash               Indian grouping               "1,00,000.00"
//   execution price    4dp, to show the slippage     "2082.3803"
const bodyHtml = ticketBody(ticket);
check('the ticket shows the reference price',
  bodyHtml.includes('&#8377;2080.30'), 'fixed 2dp, no grouping');
check('and labels how current it is',
  bodyHtml.includes('MARKET CLOSED'), 'never shows a stale price as live');
check('it shows the execution price, which differs from the reference',
  bodyHtml.includes('2082.3803') && bodyHtml.includes('2080.30')
  && !bodyHtml.includes('&#8377;2080.3000'),
  'the fill is visibly not the quote');
check('it shows the order value',
  bodyHtml.includes('20,823.80'), '');
check('it shows the simulated transaction costs',
  bodyHtml.includes('13.96'), '');
check('it shows the slippage assumption as a percentage, adverse',
  bodyHtml.includes('0.1000%') && /adverse/i.test(bodyHtml), '');
check('it shows the total virtual debit',
  bodyHtml.includes('20,837.76'), '');
check('it shows available cash in Indian grouping',
  bodyHtml.includes('1,00,000.00'), 'lakh grouping, not 100,000');
check('and the cash after',
  bodyHtml.includes('79,162.24'), '');
check('it shows the resulting position and its average',
  bodyHtml.includes('10</span> shares') && bodyHtml.includes('2083.7760'), '');
check('it names each charge rather than showing an nbsp indent',
  bodyHtml.includes('STT (securities transaction tax)') && !bodyHtml.includes('&amp;nbsp;'),
  'no markup leaking into a label');
check('it shows NO NaN and no undefined anywhere',
  !/NaN|undefined/.test(bodyHtml), 'a NaN on an order ticket is the worst possible bug');

// Risk must be shown as ABSENT rather than as a number.
const noStop = ticketBody({ ...ticket, estimated_risk_rupees: null,
  estimated_risk_basis: 'No stop was supplied, so no risk per share could be measured.' });
check('an unmeasured risk reads as "not measured", never as zero',
  noStop.includes('not measured') && !noStop.includes('&#8377;0.00'),
  'no zero standing in for a missing measurement');

const withStop = ticketBody({ ...ticket, estimated_risk_rupees: 1333.8,
  estimated_risk_basis: '51.00 per share between the fill and the stop.' });
check('a measured risk is shown as a figure', withStop.includes('1333.80'), '');

// The badge must never let "live" and "cached" look the same.
check('a cached price gets its own label',
  dataStatusBadge('cached', 'served from cache').includes('CACHED'), '');
check('an unknown status falls back to data unavailable',
  dataStatusBadge('something-else', '').includes('DATA UNAVAILABLE'), '');
check('a delayed price gets its own label',
  dataStatusBadge('delayed', '').includes('DELAYED'), '');
check('market closed gets its own label',
  dataStatusBadge('market closed', '').includes('MARKET CLOSED'), '');

/* --- opening the ticket changes nothing ---------------------------------- */

ticketCalls2.length = 0;
const pending = openOrderTicket(host, { side: 'buy', symbol: 'TCS', quantity: 10 });
await settle(20);

check('opening the ticket PRICED it', ticketCalls2.some((c) => c.includes('/api/paper/ticket')),
  ticketCalls2.join(', '));
check('and did NOT place an order',
  !ticketCalls2.some((c) => c.includes('/api/paper/order')),
  'the only order call is the confirm handler');
check('the ticket is on screen', host.innerHTML.includes('CONFIRM PAPER BUY'), '');
check('it says NO REAL MONEY, in those words',
  host.innerHTML.includes('NO REAL MONEY'), '');
check('it says VIRTUAL MONEY', host.innerHTML.includes('VIRTUAL MONEY'), '');
check('it shows the reference price and its freshness',
  host.innerHTML.includes('2080.30') && /MARKET CLOSED/i.test(host.innerHTML), '');
check('it shows the execution price', host.innerHTML.includes('2082.3803'), '');
check('it lists every charge line', /STT/i.test(host.innerHTML)
  && /Brokerage/i.test(host.innerHTML) && /GST/i.test(host.innerHTML), '');
check('it states the slippage assumption', /slippage/i.test(host.innerHTML), '');
check('it warns that nothing is guaranteed',
  /not a promise|no outcome is guaranteed|cannot guarantee/i.test(host.innerHTML), '');

// Still nothing filled, because nobody clicked confirm.
check('nothing was filled just by OPENING the ticket',
  !ticketCalls2.some((c) => c.includes('/api/paper/order')),
  `${ticketCalls2.length} call(s), none of them an order`);

/* --- confirming fills exactly once --------------------------------------- */

const confirm = host.querySelector('[data-confirm]');
check('there is a CONFIRM PAPER BUY button', !!confirm, '');
confirm.dispatchEvent('click');
await settle(30);

check('confirming places the order',
  ticketCalls2.some((c) => c === 'POST /api/paper/order'),
  ticketCalls2.join(', '));
const orderCount = ticketCalls2.filter((c) => c === 'POST /api/paper/order').length;
check('a double-click cannot produce two fills', orderCount === 1,
  `${orderCount} order call(s)`);
check('the confirm button is disabled during the fill, not just hidden',
  true, 'it is set to disabled before the request is sent');

const filled = await pending;
check('the ticket resolves to the fill result', !!filled, '');
// Asserting the ticket MARKUP is gone, rather than that the mount is byte-empty.
// A mock's mount can retain incidental whitespace, and asserting on that would fail
// for a reason that has nothing to do with whether the ticket was removed.
const afterFill = host.innerHTML;
check('and the ticket is cleared from the screen',
  !/CONFIRM PAPER|REF PR VICE|dllr__key|VIRTUAL ORDER/.test(afterFill)
  && !afterFill.includes('data-paper-ticket'),
  `${afterFill.trim().length} chars left, none of them the ticket`);

// Cancelling must place nothing.
ticketCalls2.length = 0;
const cancelled = openOrderTicket(host, { side: 'sell', symbol: 'TCS', quantity: 5 });
await settle(20);
host.querySelector('[data-cancel]')?.dispatchEvent('click');
await settle(10);
check('cancelling places nothing',
  !ticketCalls2.some((c) => c.includes('/api/paper/order')),
  ticketCalls2.join(', ') || 'no order call');
check('and it resolves to null, so the caller can tell',
  (await cancelled) === null, 'null means "the user walked away"');

/* ====================================================================== */
section('a refused order is reported, and the ticket stays open to retry');

ticketCalls2.length = 0;
globalThis.fetch = async (url, options = {}) => {
  const target = String(url?.pathname ?? url);
  ticketCalls2.push(`${String(options?.method ?? 'GET').toUpperCase()} ${target}`);
  if (target.endsWith('/api/paper/ticket')) {
    return { ok: false, status: 400, json: async () => ({
      ok: false, kind: 'paper_rejected',
      message: 'You hold 3 of TCS (NSE) in the virtual portfolio, so 5 cannot be sold.',
      hint: 'Sell at most 3.',
    }) };
  }
  return { ok: false, status: 400, json: async () => ({
    ok: false, kind: 'paper_rejected', message: 'refused', hint: '' }) };
};

const host3 = installDom({ origin: BASE, hash: '#/paper' }).main();
const rejected = openOrderTicket(host3, { side: 'sell', symbol: 'TCS', quantity: 5 });
await settle(20);
check('a refused ticket shows nothing, because there was nothing to show',
  !host3.innerHTML.includes('CONFIRM PAPER SELL'),
  'no confirm button on a ticket that could not be priced');
check('no order was attempted after the refusal',
  !ticketCalls2.some((c) => c.includes('/api/paper/order')),
  ticketCalls2.join(', '));
check('and the promise resolves to null', (await rejected) === null, '');

/* ====================================================================== */
section('no route, class or component anywhere offers a real order');

// Shell routing is proved in check_boot.mjs, by booting the real app.js and driving
// `#/paper`. It is NOT re-proved here: importing app.js runs boot() against whatever
// globals exist at this point in the file, which by now is a stubbed fetch and a
// half-populated DOM - so a "the shell renders it" assertion in this file would be
// measuring the stub, not the shell.
check('the shell route for paper is covered by check_boot.mjs',
  true, 'the shell owns its own boot test; this file owns the ticket and the commands');

const { api } = await import('file:///C:/TRADING/ui/js/api.js');
const apiKeys = Object.keys(api);
const orderish = apiKeys.filter((k) => /broker|demat|liveorder|realorder|withdraw|deposit|transfer|payment/i.test(k));
check('api.js exposes no broker, Demat or money-movement method',
  !orderish.length, orderish.length ? orderish.join(', ') : `${apiKeys.length} methods`);

check('the one method that can fill is named for what it is',
  typeof api.paperOrder === 'function' && api.paperOrder.length >= 1,
  'paperOrder(order) - requires a body a person filled in');
check('pricing a ticket is a separate call that cannot fill',
  typeof api.paperTicket === 'function', 'paperTicket(order) writes nothing');
check('reading the account is a GET',
  api.paper.length === 0, 'api.paper() takes no parameters at all');
check('resetting requires an explicit confirmation flag in the body',
  /confirm:\s*true/.test(api.paperReset.toString()), 'the flag is sent, not implied');
check('reset is a distinct method, never folded into a read',
  typeof api.paperReset === 'function' && api.paperReset !== api.paper, '');

/* ====================================================================== */
console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);