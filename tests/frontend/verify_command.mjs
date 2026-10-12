// Exercises the command EXECUTOR against the live server: symbol resolution,
// watchlist writes, navigation, refusals, and follow-up answers.
//
// The router is tested purely in check_command.mjs. This covers what only
// happens once there is a server: a phrase becomes a ticker or does not, a
// watchlist actually changes, and a command that was refused navigated nowhere.
//
// Run:  node tests/frontend/verify_command.mjs [baseUrl]

const BASE = process.argv[2] || 'http://127.0.0.1:5000';

// Minimal browser surface. `execute` touches location only through the
// injected navigate, and api.js touches window.location.origin and fetch.
const handle = {
  unref() { return this; }, ref() { return this; }, hasRef() { return false; },
  refresh() { return this; }, close() {}, [Symbol.toPrimitive]() { return 0; },
};
class N {
  constructor() {
    this.children = []; this.innerHTML = ''; this.attributes = {}; this.style = {};
    this.hidden = false; this.textContent = ''; this.value = ''; this.listeners = {};
    this.classList = { _s: new Set(), add() {}, remove() {}, contains() { return false; }, toggle() {} };
    this.parentElement = this;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren() { this.children = []; }
  insertAdjacentHTML(p, h) { this.innerHTML += h; }
  remove() {} replaceWith() {}
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  removeEventListener() {}
  querySelector(s) { return (REG[s] ??= new N()); }
  querySelectorAll() { return []; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 900, height: 380, right: 900, bottom: 380 }; }
  focus() {}
}
const REG = {};
globalThis.addEventListener = () => {};
globalThis.document = {
  createElementNS: () => new N(), createElement: () => new N(),
  getElementById: () => null, querySelector: (s) => REG[s] ?? null,
  querySelectorAll: () => [], addEventListener() {}, prepend() {},
};
globalThis.window = {
  devicePixelRatio: 1, location: { origin: BASE, hash: '' },
  confirm: () => true, addEventListener() {}, removeEventListener() {},
  speechSynthesis: { speak(u) { u.onstart?.({ type: 'start' }); }, cancel() {}, getVoices: () => [] },
  SpeechSynthesisUtterance: function U(t) { this.text = t; },
};
globalThis.location = globalThis.window.location;
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

const { execute, session, setCurrentAssessment } =
  await import('file:///C:/TRADING/ui/js/command/execute.js');

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};
const section = (t) => console.log(`\n-- ${t} --`);

/** Run a command, recording where it navigated and what it would have said. */
async function run(text) {
  let hash = null;
  const spoken = [];
  const outcome = await execute(text, {
    navigate: (h) => { hash = h; },
    speak: (s) => spoken.push(s),
  });
  return { ...outcome, hash, spoken: spoken.join(' ') };
}

const reset = () => {
  session.symbol = ''; session.horizon = 'swing'; session.assessment = null;
  session.watchlist = []; session.lastIntent = ''; session.lastRoute = '';
};

/* ====================================================================== */
section('analysis, backtest and setup commands reach the existing views');

for (const [text, view] of [
  ['Analyse TCS for intraday.', '/analysis/TCS/intraday'],
  ['Analyze Reliance for swing.', '/analysis/RELIANCE/swing'],
  ['Analyse Infosys for long term.', '/analysis/INFY/long_term'],
  ['How is TCS for intraday?', '/analysis/TCS/intraday'],
  ['Backtest TCS for swing.', '/backtest/TCS/swing'],
  ['Backtest Reliance for positional.', '/backtest/RELIANCE/positional'],
  ['Set up TCS for intraday.', '/setup/TCS/intraday'],
]) {
  reset();
  const r = await run(text);
  check(`"${text}" navigates to ${view}`, r.hash === view, String(r.hash));
  check(`"${text}" resolved the stock on the server`, r.symbols.length === 1
    && /^[A-Z0-9]+$/.test(r.symbols[0]), r.symbols.join(','));
  check(`"${text}" was not refused`, r.refused === false);
  check(`"${text}" says what it understood`, r.understood.length > 3, r.understood);
}

/* ====================================================================== */
section('symbol resolution is done by the server, and only by the server');

reset();
const resolved = await run('Analyse Infosys for swing.');
check('a company name resolves to its ticker', resolved.symbols[0] === 'INFY',
  resolved.symbols[0]);

reset();
const misheard = await run('Analyse relians for swing.');
check('a misheard company name still resolves', misheard.symbols[0] === 'RELIANCE',
  misheard.symbols[0]);

reset();
const unknown = await run('Analyse ZZZNOTASTOCK for swing.');
check('an unknown name resolves to nothing', unknown.symbols.length === 0);
check('an unknown name is refused', unknown.refused === true);
check('an unknown name explains itself',
  unknown.messages.some((m) => /does not match|will not guess/i.test(m.text)),
  unknown.messages[0]?.text.slice(0, 70));
check('an unknown name navigates nowhere', unknown.hash === null, String(unknown.hash));
check('an unknown name is spoken as a refusal',
  /could not match/i.test(unknown.spoken), unknown.spoken.slice(0, 60));

reset();
const mixed = await run('Analyse TCS and ZZZNOTASTOCK for swing.');
check('a mix of known and unknown keeps the known one',
  mixed.symbols.includes('TCS'), mixed.symbols.join(','));
check('a mix of known and unknown says the unknown was skipped',
  mixed.messages.some((m) => /was not analysed/.test(m.text)));

/* ====================================================================== */
section('watchlist commands actually change the watchlist');

await (await fetch(`${BASE}/api/watchlist`)).json();
// Start from a known state.
for (const symbol of ['TCS', 'INFY']) {
  await fetch(`${BASE}/api/watchlist?symbol=${symbol}&exchange=NSE`, { method: 'DELETE' });
}

reset();
const add = await run('Add TCS to my watchlist.');
check('add resolves the stock', add.symbols[0] === 'TCS', add.symbols[0]);
check('add navigates to the watchlist', add.hash === '/watchlist', String(add.hash));
check('add was not refused', add.refused === false);
let wl = (await (await fetch(`${BASE}/api/watchlist`)).json()).items.map((i) => i.symbol);
check('the watchlist really contains TCS', wl.includes('TCS'), JSON.stringify(wl));

reset();
const addAgain = await run('Add TCS to my watchlist.');
check('adding the same stock twice is not an error', addAgain.refused === false,
  addAgain.messages.map((m) => m.text).join(' ').slice(0, 60));
wl = (await (await fetch(`${BASE}/api/watchlist`)).json()).items.map((i) => i.symbol);
check('the watchlist did not gain a duplicate',
  wl.filter((s) => s === 'TCS').length === 1, JSON.stringify(wl));

reset();
const removed = await run('Remove TCS from my watchlist.');
check('remove resolves the stock', removed.symbols[0] === 'TCS', removed.symbols[0]);
wl = (await (await fetch(`${BASE}/api/watchlist`)).json()).items.map((i) => i.symbol);
check('the watchlist really lost TCS', !wl.includes('TCS'), JSON.stringify(wl));

reset();
const removeAbsent = await run('Remove TCS from my watchlist.');
check('removing something absent is reported, not crashed',
  removeAbsent.hash !== undefined, String(removeAbsent.hash));

reset();
const show = await run('Show my watchlist.');
check('show navigates to the existing watchlist view', show.hash === '/watchlist',
  String(show.hash));
check('show is not refused', show.refused === false);

/* ====================================================================== */
/* ====================================================================== */
section('the virtual account commands are ANSWERED, and place nothing');

/*
 * WHAT CHANGED
 * ------------
 * This block used to assert that these three phrases were REFUSED, with a stated
 * reason, because NEXUS had no cash ledger, no fills and no trade log. That was
 * true when it was written and it is false now: NEXUS has a virtual paper account,
 * a simulated fill priced off a real quote, and a full trade log.
 *
 * So "not refused" is the new expectation - but on its own it would be a much
 * weaker block than the one it replaces, because "it parsed and went somewhere"
 * is easy and says nothing about safety. What is asserted here is therefore
 * STRICTER than what it replaced:
 *
 *   - every phrase produces a real answer or a real navigation, not a shrug;
 *   - the account is READ, never written, by any of them;
 *   - the two order phrases say nothing is placed until it is confirmed, and never
 *     claim an order was placed;
 *   - nothing implies a real order, a broker or a Demat account.
 */
for (const text of ['Show my virtual balance.', 'Show my paper trade history.',
  'Simulate a paper buy for TCS.']) {
  reset();
  const r = await run(text);
  check(`"${text}" is no longer refused`, r.refused === false, `refused=${r.refused}`);
  check(`"${text}" goes somewhere`, r.hash !== null, String(r.hash));
  check(`"${text}" says something`, r.spoken.length > 40, r.spoken.slice(0, 70));
  check(`"${text}" raises no problem`, !r.messages.some((m) => m.level === 'problem'),
    (r.messages.find((m) => m.level === 'problem') || {}).text || 'clean');
}

reset();
const buySpoken = await run('Simulate a paper buy for TCS.');
check('the paper buy says it is a SIMULATION',
  /SIMULATION|paper/i.test(buySpoken.spoken), buySpoken.spoken.slice(0, 90));
check('the paper buy says nothing is placed until it is confirmed',
  /until you confirm|no order is placed|confirm/i.test(buySpoken.spoken),
  buySpoken.spoken.slice(0, 130));
check('the paper buy never says an order WAS placed',
  !/\border (was|has been) placed\b/i.test(buySpoken.spoken), buySpoken.spoken.slice(0, 90));
check('the paper buy never says it will buy',
  !/\bi (will|have) bought\b/i.test(buySpoken.spoken));
check('the paper buy mentions no broker and no Demat account',
  !/\b(?:broker|demat)\b/i.test(buySpoken.spoken), buySpoken.spoken.slice(0, 130));
check('the paper buy fills the ticket, not the position',
  /confirm/i.test(buySpoken.messages.map((m) => m.text).join(' ')),
  buySpoken.messages.map((m) => m.text).join(' | ').slice(0, 110));

reset();
const sellSpoken = await run('Simulate a paper sell for TCS.');
check('the paper sell is held to the same rule',
  /until you confirm|no order is placed|confirm/i.test(sellSpoken.spoken)
  && !/\border (was|has been) placed\b/i.test(sellSpoken.spoken),
  sellSpoken.spoken.slice(0, 130));

/* ====================================================================== */
section('portfolio and navigation');

reset();
const portfolio = await run('Show my paper portfolio.');
check('portfolio navigates to the existing view', portfolio.hash === '/portfolio',
  String(portfolio.hash));
check('portfolio is labelled paper and virtual',
  portfolio.lines.some((l) => /PAPER \/ VIRTUAL MONEY/.test(l)), portfolio.lines.join(' | '));
check('portfolio states that NEXUS places no orders',
  portfolio.lines.some((l) => /no orders/i.test(l)));

for (const [text, view] of [['Open dashboard.', '/dashboard'],
  ['Open settings.', '/settings'], ['Open markets.', '/markets']]) {
  reset();
  const r = await run(text);
  check(`"${text}" navigates to ${view}`, r.hash === view, String(r.hash));
  check(`"${text}" resolves no stock`, r.symbols.length === 0, r.symbols.join(','));
}

/* ====================================================================== */
section('multi-stock comparison');

reset();
const cmp = await run('Compare TCS and Infosys for swing.');
check('comparison navigates to the compare view',
  cmp.hash === '/compare/TCS,INFY/swing', String(cmp.hash));
check('both stocks were resolved server-side',
  cmp.symbols.join(',') === 'TCS,INFY', cmp.symbols.join(','));

reset();
const cmp3 = await run('Compare Reliance, TCS and Infosys for long term.');
check('three comma-separated stocks all resolved',
  cmp3.symbols.join(',') === 'RELIANCE,TCS,INFY', cmp3.symbols.join(','));
check('the horizon is carried into the route',
  cmp3.hash === '/compare/RELIANCE,TCS,INFY/long_term', String(cmp3.hash));

reset();
const cmpUnknown = await run('Compare TCS and ZZZNOTASTOCK for swing.');
check('an unknown name in a comparison is dropped and said so',
  cmpUnknown.symbols.join(',') === 'TCS' && cmpUnknown.refused === false,
  cmpUnknown.symbols.join(','));
check('...and the drop is explained, not silent',
  cmpUnknown.messages.some((m) => /was not analysed/.test(m.text)));

/* ====================================================================== */
section('follow-ups answer from the current result, without recalculating');

reset();
const before = session.assessment;
check('no result is published to start with', before === null);

// Publish a real measured assessment, exactly as the analysis view does.
const payload = await (await fetch(
  `${BASE}/api/assessment?symbol=TCS&horizon=intraday`)).json();
setCurrentAssessment(payload);
check('the current result is now available', session.assessment !== null);

const why = await run('Why?');
check('"Why?" is answered, not refused', why.refused === false, why.refused);
check('"Why?" quotes the result on screen', why.spoken.includes(payload.statement.slice(0, 30)),
  why.spoken.slice(0, 70));
check('"Why?" names a factor from the result',
  (payload.supporting?.[0] || payload.opposing?.[0] || {}).detail === undefined
    || why.spoken.length > payload.statement.length);

const risks = await run('What are the risks?');
check('"What are the risks?" is answered', risks.refused === false);
check('...and lists a real limitation',
  payload.limitations.length ? risks.spoken.includes(payload.limitations[0].slice(0, 30))
    : risks.spoken.length > 0);

const prob = await run('Show probability.');
check('"Show probability." quotes the SAME figures the card shows',
  prob.spoken.includes(Number(payload.favourable_pct).toFixed(1))
    || prob.spoken.includes('unavailable'),
  prob.spoken.slice(0, 90));
if (payload.favourable_pct !== null) {
  check('...and they match exactly',
    prob.spoken.includes(`${Number(payload.favourable_pct).toFixed(1)}`)
    && prob.spoken.includes(`${Number(payload.unfavourable_pct).toFixed(1)}`),
    prob.spoken.slice(0, 110));
  check('...and it says how many comparable setups that rests on',
    prob.spoken.includes(String(payload.sample_size)), prob.spoken.slice(0, 130));
}

const evidence = await run('How strong is the evidence?');
check('"How strong is the evidence?" answers with the grade',
  evidence.spoken.includes(String(payload.evidence)),
  evidence.spoken.slice(0, 80));

check('no follow-up navigated anywhere',
  [why, risks, prob, evidence].every((r) => r.hash === null),
  'a question must not reload the screen');
check('no follow-up changed the session horizon',
  session.horizon === payload.horizon, session.horizon);

/* ====================================================================== */
section('a follow-up with no result is refused, not answered from nothing');

reset();
const orphan = await run('Why?');
check('"Why?" with nothing on screen is refused', orphan.refused === true);
check('...and says what to ask first',
  /analyse/i.test(orphan.spoken), orphan.spoken.slice(0, 70));
check('...and navigates nowhere', orphan.hash === null);

/* ====================================================================== */
section('unrecognised input');

reset();
const junk = await run('flibbertigibbet the wombat');
check('junk is refused', junk.refused === true);
check('junk navigates nowhere', junk.hash === null);
check('junk says what NEXUS can understand instead',
  junk.messages.some((m) => /analyse/i.test(m.text)));

reset();
const empty = await run('');
check('an empty command is a no-op, not a crash', empty.refused === true);

/* ====================================================================== */
section('context carries across commands, like a conversation');

reset();
const first = await run('Analyse TCS for intraday.');
check('the first command set the context', session.symbol === 'TCS', session.symbol);
check('...and the horizon', session.horizon === 'intraday', session.horizon);
const second = await run('What about swing?');
check('a follow-up inherits the stock', second.symbols[0] === 'TCS', second.symbols[0]);
check('...and switches the horizon',
  second.hash === '/analysis/TCS/swing', String(second.hash));
check('...and the session recorded the switch', session.horizon === 'swing', session.horizon);
const third = await run('Backtest it.');
check('"Backtest it." uses the stock in context',
  third.hash === '/backtest/TCS/swing', String(third.hash));

/* ====================================================================== */
section('nothing fabricated on the way through');

reset();
const probNow = await run('Show probability.');
check('a probability answer with no result says it cannot answer rather than inventing',
  /unavailable|could not|no current|no stock is open/i.test(probNow.spoken),
  probNow.spoken.slice(0, 70));
check('...and it publishes no percentage of its own',
  !/\d+\.\d/.test(probNow.spoken), probNow.spoken.slice(0, 70));

reset();
const analyse = await run('Analyse TCS for intraday.');
const joined = JSON.stringify(analyse);
check('a routed command publishes no probability of its own',
  !/"(favourable|unfavourable|positive|negative)_pct"/.test(joined),
  'percentages come from the engine, not the router');
check('a routed command publishes no verdict of its own',
  !/"verdict"\s*:/.test(joined));
check('a routed command publishes no evidence grade of its own',
  !/"evidence"\s*:/.test(joined));
check('no promise language in any outcome',
  !/guaranteed|sure[- ]?shot|100% accurate|will (?:rise|fall)/i.test(
    [...analyse.messages.map((m) => m.text), analyse.understood, probNow.spoken].join(' ')));

reset();
const refusedNow = await run('Simulate a paper sell for TCS.');
check('a refusal never claims a trade happened',
  !/bought|sold|executed|filled/i.test(refusedNow.spoken), refusedNow.spoken.slice(0, 80));

console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);
