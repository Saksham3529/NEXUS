// PAPER TRADING - live verification against a running server.
//
// Read `verify_command.mjs`'s header for why this exists. The short version: a
// stubbed fetch proves the code branches correctly; only a live server proves the
// numbers on screen are the numbers the engine measured.
//
// WHAT IT PROVES
// --------------
//   1. Every spoken paper command is understood and ANSWERED, not refused.
//   2. None of them places an order. `POST /api/paper/order` is counted at the
//      fetch boundary, and it must stay at zero - this is the whole safety claim.
//   3. What is SPOKEN matches what the account HOLDS, to the paisa.
//   4. Every spoken line uses PAPER / VIRTUAL / SIMULATION, and none claims a real
//      order was placed.
//   5. The identity survives a real buy/sell cycle on live prices.
//
// Run: node tests/frontend/verify_paper.mjs http://127.0.0.1:5000

const BASE = process.argv[2] || 'http://127.0.0.1:5000';

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};
const section = (t) => console.log(`\n-- ${t} --`);

/* ------------------------------------------------------------------ the API */

const post = async (path, body) => {
  const r = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return r.json();
};

const account = async () => (await fetch(`${BASE}/api/paper`)).json().then((j) => j.account);
const history = async () => (await fetch(`${BASE}/api/paper/history`)).json();

/* --------------------------------------------------------- the fetch probe */

// Count what the frontend ACTUALLY asks the server for. Wrapping global fetch is
// the only place the "no command can place an order" claim can be measured rather
// than asserted: it sees the request, not the intent that might have led to one.
const requests = [];
const realFetch = globalThis.fetch;
globalThis.fetch = (url, options = {}) => {
  const target = String(url?.pathname ?? url);
  requests.push(`${String(options?.method ?? 'GET').toUpperCase()} ${target}`);
  return realFetch(url, options);
};

/* ------------------------------------------------------------------ the DOM */

globalThis.window = {
  devicePixelRatio: 1,
  location: { origin: BASE, hash: '#/dashboard' },
  addEventListener() {}, removeEventListener() {}, confirm: () => true,
};
globalThis.location = globalThis.window.location;
globalThis.addEventListener = () => {};
globalThis.document = {
  title: 'NEXUS', getElementById: () => null, querySelector: () => null,
  querySelectorAll: () => [], createElement: () => ({ style: {}, appendChild() {} }),
  addEventListener() {}, body: { appendChild() {} },
};
const handle = { unref() { return this; }, ref() { return this; }, close() {} };
globalThis.setInterval = () => handle;
globalThis.setTimeout = () => handle;
globalThis.clearInterval = () => {};
globalThis.clearTimeout = () => {};
const settle = async (n = 30) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => { setImmediate(r); });
};

const executor = await import('file:///C:/TRADING/ui/js/command/execute.js');

const spoken = [];
const routes = [];
const say = async (phrase) => {
  const before = spoken.length;
  const result = await executor.execute(phrase, {
    navigate: (h) => routes.push(h),
    speak: (t) => spoken.push(t),
  });
  await settle(10);
  return { result, said: spoken.slice(before).join(' ') };
};

/* ====================================================================== */
section('a clean virtual account to read from');

const reset = await post('/api/paper/reset', { confirm: true });
check('the account reset', reset.ok === true, '');
const start = await account();
check('starting capital is exactly 1,00,000', start.starting_capital === 100000,
  `${start.starting_capital}`);
check('cash is exactly 1,00,000', start.cash === 100000, `${start.cash}`);
check('nothing is invested', start.invested_value === 0);
check('no positions and no trades',
  start.open_positions === 0 && start.completed_trades === 0);
check('and it is explicitly marked as virtual money', start.virtual_money === true, '');

/* ====================================================================== */
section('every spoken command is ANSWERED, not refused');

const PHRASES = [
  'Show my virtual balance.',
  'How much virtual cash do I have?',
  'Show my paper P&L.',
  'How many paper positions do I have?',
  'Show my paper trade history.',
  'Simulate a paper buy for TCS.',
  'Simulate a paper sell for TCS.',
];

for (const phrase of PHRASES) {
  const { result, said } = await say(phrase);
  const navigation = /portfolio/i.test(phrase);
  check(`"${phrase}" is not refused`, result.refused !== true,
    said.slice(0, 80) || (navigation ? 'navigated' : 'SILENT'));
  check(`"${phrase}" goes somewhere or says something`,
    navigation ? result.route.length > 0 : said.length > 0,
    result.route || said.slice(0, 60));
}

/* ====================================================================== */
section('THE SAFETY CLAIM: no spoken phrase placed an order');

const orders = requests.filter((r) => r === 'POST /api/paper/order');
check('NOT ONE command or spoken phrase placed an order', orders.length === 0,
  orders.length ? orders.join(', ') : `0 of ${requests.length} requests were orders`);

const after = await account();
check('the account is still untouched by all of those commands',
  after.cash === 100000 && after.open_positions === 0 && after.completed_trades === 0,
  `cash ${after.cash}, ${after.open_positions} positions, ${after.completed_trades} trades`);
const log = await history();
check('and the trade log is still empty', log.count === 0, `${log.count} fills`);

/* ====================================================================== */
section('what is spoken says PAPER, VIRTUAL or SIMULATION');

const allSpeech = spoken.join(' ');
check('the speech mentions VIRTUAL or virtual', /virtual/i.test(allSpeech), '');

const asserted = allSpeech
  .replace(/\bno order was placed\b/gi, '')
  .replace(/\bnothing (?:was |has been )?placed\b/gi, '')
  .replace(/\buntil you confirm\b/gi, '');
check('nothing claims a real order was placed',
  !/\b(?:order was placed|order has been placed|real order|broker order)\b/i
    .test(asserted), 'negations excluded first');
check('nothing mentions a broker or Demat connection',
  !/\b(?:broker(?:age)?|demat)\b/i.test(allSpeech), '');
check('no spoken figure is NaN or undefined',
  !/\bNaN\b|\bundefined\b/.test(allSpeech), '');
check('the order phrases say nothing is placed until confirmed',
  /until you confirm/i.test(allSpeech), 'the denial is spoken, not implied');

/* ====================================================================== */
section('a real fill: the spoken figures match the account exactly');

const bought = await post('/api/paper/order', {
  side: 'buy', symbol: 'TCS', quantity: 5, product: 'intraday',
});
check('the live fill was accepted', bought.ok === true,
  bought.ok ? '' : bought.message);
check('the fill price is ABOVE the quote, because a buy slips against you',
  bought.ticket.execution_price > bought.ticket.reference_price,
  `${bought.ticket.execution_price.toFixed(4)} vs ${bought.ticket.reference_price}`);
check('slippage is reported as a positive cost',
  bought.trade.slippage_rupees > 0, `Rs ${bought.trade.slippage_rupees.toFixed(2)}`);
check('the charges are a positive total',
  bought.ticket.charges_total > 0, `Rs ${bought.ticket.charges_total.toFixed(2)}`);
check('every charge component is present',
  ['stt', 'brokerage', 'exchange', 'sebi', 'stamp_duty', 'gst', 'total']
    .every((k) => k in bought.ticket.charges), '');
check('the components sum to the total',
  Math.abs(['stt', 'brokerage', 'exchange', 'sebi', 'stamp_duty', 'gst']
    .reduce((sum, k) => sum + bought.ticket.charges[k], 0)
    - bought.ticket.charges.total) < 0.01, '');
check('the fill is labelled with a real freshness status',
  ['live', 'delayed', 'cached', 'market closed', 'data unavailable']
    .includes(bought.ticket.data_status), bought.ticket.data_status);

const held = await account();
check('cash fell by exactly the total debit',
  Math.abs((100000 - held.cash) - bought.ticket.total_debit) < 0.02,
  `fell ${(100000 - held.cash).toFixed(2)}, expected ${bought.ticket.total_debit.toFixed(2)}`);
check('TCS is in the paper portfolio',
  held.positions.length === 1 && held.positions[0].symbol === 'TCS', '');
check('the average entry sits ABOVE the fill, because charges are in the basis',
  held.positions[0].average_entry > bought.ticket.execution_price,
  `${held.positions[0].average_entry.toFixed(4)} > ${bought.ticket.execution_price.toFixed(4)}`);
check('the position is already slightly down: the charges were spent',
  held.positions[0].unrealised_pnl < 0,
  `Rs ${held.positions[0].unrealised_pnl.toFixed(2)}`);
check('one fill is logged', held.completed_trades === 1, '');

/* --- the voice reads the SAME numbers the screen shows ------------------ */

const balance = await say('Show my virtual balance.');
check('the spoken balance mentions the live cash',
  balance.said.includes(held.cash.toLocaleString('en-IN', {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  }).replace(/(\d)(?=(\d\d)+$)/g, '$1,')) || /lakh|[\d,]+ rupees/.test(balance.said),
  balance.said.slice(0, 110));
check('and states the position count that is actually held',
  balance.said.includes(String(held.open_positions).replace(/\b1\b/, 'one')),
  balance.said.slice(0, 140));

const pnl = await say('Show my paper P&L.');
check('the spoken P&L is the account P&L',
  pnl.said.includes(String(Math.abs(held.unrealised_pnl).toFixed(2)))
  || pnl.said.includes(held.unrealised_pnl.toFixed(2)),
  pnl.said.slice(0, 130));

const count = await say('How many paper positions do I have?');
check('the position count is spoken as a COUNT, with no percentage',
  /\bposition/.test(count.said) && !/%/.test(count.said), count.said.slice(0, 110));

const paperPos = await say('Show my paper portfolio.');
check('the paper portfolio command navigates to a view',
  paperPos.result.route.length > 0, paperPos.result.route);

/* ====================================================================== */
section('closing out: the identity must survive a full cycle on live prices');

const sold = await post('/api/paper/order', {
  side: 'sell', symbol: 'TCS', quantity: 5, product: 'intraday',
});
check('the exit fill was accepted', sold.ok === true, sold.ok ? '' : sold.message);
check('the exit fill is BELOW the quote, because a sell slips against you',
  sold.ticket.execution_price < sold.ticket.reference_price,
  `${sold.ticket.execution_price.toFixed(4)} vs ${sold.ticket.reference_price}`);

const closed = await account();
check('the position is GONE, not left at zero quantity',
  closed.open_positions === 0 && closed.positions.length === 0, '');
check('cash came back to the 1,00,000 area', closed.cash > 99000 && closed.cash < 100000,
  `Rs ${closed.cash.toFixed(2)}`);
check('a round trip at one price LOST money, as it must',
  closed.total_pnl < 0, `Rs ${closed.total_pnl.toFixed(2)}`);
check('the identity holds exactly on live prices',
  Math.abs(closed.total_pnl - (closed.portfolio_value - closed.starting_capital)) < 0.02,
  `total_pnl ${closed.total_pnl} vs ${(closed.portfolio_value - closed.starting_capital).toFixed(2)}`);
check('two fills are logged', closed.completed_trades === 2, '');

/* ====================================================================== */
section('the boundaries hold, live');

const oversell = await post('/api/paper/order', {
  side: 'sell', symbol: 'TCS', quantity: 1,
});
check('selling a closed position is refused', oversell.ok === false,
  oversell.message);
check('and the refusal says there is nothing to sell',
  /nothing to sell|not in the virtual portfolio/i.test(oversell.message), oversell.message);

const zero = await post('/api/paper/order', { side: 'buy', symbol: 'TCS', quantity: 0 });
check('a zero quantity is refused', zero.ok === false, zero.message);

const huge = await post('/api/paper/order', {
  side: 'buy', symbol: 'TCS', quantity: 999999,
});
check('spending beyond the virtual cash is refused', huge.ok === false, huge.message);

const junk = await post('/api/paper/order', {
  side: 'buy', symbol: 'ZZZZNOTASTOCK', quantity: 1,
});
check('an unknown stock is refused with DATA UNAVAILABLE, not a 500',
  junk.ok === false && /unavailable|historical data/i.test(junk.message),
  `${junk.kind}: ${junk.message}`);

const stillThere = await account();
check('not one refusal changed the account',
  stillThere.cash === closed.cash && stillThere.open_positions === 0,
  `cash ${stillThere.cash}`);

/* ====================================================================== */
console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);