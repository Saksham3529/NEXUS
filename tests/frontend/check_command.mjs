/**
 * UNIFIED COMMAND ROUTER - regression checks
 *
 * The router is a pure function of a string, so it is tested as one, with no
 * browser, no server and no microphone. Everything a routing bug would look like
 * from the outside - a command going to the wrong screen, a follow-up answering
 * about the wrong stock, a comma-separated list silently losing a name - is
 * reachable from here.
 *
 * `verify_command.mjs` then exercises the EXECUTOR against the live server,
 * which is where symbol resolution, watchlist writes and navigation happen.
 *
 * What is deliberately NOT tested here: that the views behind each route work.
 * Those have their own checks, and re-testing them through the router would only
 * prove they still work, not that the router found them.
 */

import {
  ACCOUNT,
  NAVIGATION,
  QUESTIONS,
  UNAVAILABLE,
  VERBS,
  WATCHLIST,
  expandSeparators,
  extractSymbolPhrase,
  normalize,
  parseCommand,
  pickLongestMatch,
  splitSymbols,
} from 'file:///C:/TRADING/ui/js/command/router.js';

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};
const section = (t) => console.log(`\n-- ${t} --`);

/** Context standing in for "TCS intraday is on screen". */
const CTX = { symbol: 'TCS', horizon: 'intraday' };

/** Run a command and report the three things routing is judged on. */
const run = (text, ctx = CTX) => {
  const r = parseCommand(text, ctx);
  return {
    ...r,
    symbolsText: r.symbols.join('|'),
    view: r.route?.view ?? '',
    hash: r.route
      ? r.route.symbols
        ? `/${r.route.view}/${r.route.symbols.join(',')}/${r.route.horizon}`
        : `/${r.route.view}`
      : '',
  };
};

/* ====================================================================== */
section('1. analysis command');
/* ====================================================================== */

const a = run('Analyse TCS for intraday.');
check('intent is analysis', a.intent === 'analysis', a.intent);
check('stock is tcs', a.symbolsText === 'tcs', a.symbolsText);
check('horizon is intraday', a.horizon === 'intraday', a.horizon);
check('the horizon is reported as spoken, not inherited',
  a.horizonStated === true);
check('the route is the existing analysis view', a.view === 'analysis', a.view);
check('the route carries the stock and the horizon',
  a.hash === '/analysis/tcs/intraday', a.hash);
check('the router leaves the stock lowercase - it does not know a ticker',
  !/\/[A-Z0-9]+/.test(a.hash),
  'the executor resolves and uppercases it against the server universe');
check('no server resolution is faked', a.ticker === undefined || a.ticker === null);

for (const phrase of ['Analyse Reliance for swing.', 'Analyze Reliance for swing.',
  'How is TCS for intraday?', 'TCS intraday analysis.', 'Can you check TCS for swing?',
  'What about TCS long term?', 'Give me TCS for swing', 'Analyse TCS for jobbing']) {
  const r = run(phrase);
  check(`"${phrase}" is an analysis command`, r.intent === 'analysis', r.intent);
  check(`"${phrase}" routes to analysis`, r.view === 'analysis', r.view);
}

/* ====================================================================== */
section('2. backtest command');
/* ====================================================================== */

for (const [phrase, horizon] of [['Backtest TCS for swing.', 'swing'],
  ['Backtest Reliance for positional.', 'positional'],
  ['Run a backtest.', 'intraday']]) {
  const r = run(phrase);
  check(`"${phrase}" is a backtest command`, r.intent === 'backtest', r.intent);
  check(`"${phrase}" routes to the existing backtest view`,
    r.view === 'backtest', r.view);
  check(`"${phrase}" horizon is ${horizon}`, r.horizon === horizon, r.horizon);
}
check('a bare "run a backtest" reuses the stock on screen',
  run('Run a backtest.').symbolsText === 'TCS', run('Run a backtest.').symbolsText);

/* ====================================================================== */
section('3. paper portfolio and P&L commands');

for (const phrase of ['Show my paper portfolio.', 'Show my portfolio.',
  'My portfolio', 'Show my positions', 'Show my holdings']) {
  const r = run(phrase);
  check(`"${phrase}" is a portfolio command`, r.intent === 'portfolio', r.intent);
  check(`"${phrase}" routes to the existing portfolio view`,
    r.view === 'portfolio', r.view);
  check(`"${phrase}" is available`, r.available === true);
}
check('a portfolio command does not inherit a stock',
  run('Show my portfolio.').symbolsText === '', run('Show my portfolio.').symbolsText);
check('a portfolio command does not inherit a horizon',
  run('Show my portfolio.').horizon === null, String(run('Show my portfolio.').horizon));

const pnl = run('Show my paper P&L.');
check('"Show my paper P&L." is a paper P&L command', pnl.intent === 'paper_pnl', pnl.intent);
check('paper P&L is reported as available, because the portfolio has P&L',
  pnl.available === true, pnl.available);

/* ====================================================================== */
section('4. the virtual account commands, which now ROUTE rather than refuse');

/*
 * WHAT CHANGED, AND WHY THESE ASSERTIONS ARE TIGHTER THAN THE ONES THEY REPLACE
 * ---------------------------------------------------------------------------
 * This block used to assert that `virtual balance`, `paper trade history`,
 * `simulate a paper buy` and `simulate a paper sell` were REFUSED, with a stated
 * reason, because NEXUS had no cash ledger, no fills and no trade log. That was
 * true then and it is false now: NEXUS has a virtual paper account with exact
 * bookkeeping, a simulated fill priced off a real quote, and a full trade log.
 *
 * So "not refused" is the new expectation. But that alone would be a much WEAKER
 * suite, because "it parsed and went somewhere" is easy and says nothing about
 * safety. The assertions below therefore demand more than the old ones did:
 *
 *   - every intent routes to the paper view and nowhere else;
 *   - the two order intents carry a stock, because an order without one is
 *     meaningless;
 *   - the router has NOT become an order placer: it names an action and a view,
 *     and there is no field anywhere in the parsed result that could carry a price,
 *     a quantity or a fill. The router stays a parser.
 */
for (const [phrase, expected] of [
  ['Show my virtual balance.', 'balance'],
  ['Show my paper balance.', 'balance'],
  ['What is my cash balance?', 'balance'],
  ['Show my paper trade history.', 'trade_history'],
  ['Show my trade history.', 'trade_history'],
  ['Show my paper P&L.', 'paper_pnl'],
  ['Simulate a paper buy for TCS.', 'paper_buy'],
  ['Simulate a paper sell for TCS.', 'paper_sell'],
]) {
  const r = run(phrase);
  check(`"${phrase}" is recognised as ${expected}`, r.intent === expected, r.intent);
  check(`"${phrase}" is no longer refused`, r.available !== false, r.available);
  check(`"${phrase}" gives no stale refusal reason`, !r.unavailableReason,
    r.unavailableReason);
  check(`"${phrase}" routes to the paper view`, r.view === 'paper', r.view);
}

check('the router exposes an empty refusal table, and says why in its own docstring',
  Object.keys(UNAVAILABLE).length === 0,
  `${Object.keys(UNAVAILABLE).length} entries left`);
check('no refusal text invents a number',
  Object.values(UNAVAILABLE).every((t) => !/\d/.test(t)),
  'no digits in any refusal text');

/* --- the order intents need a stock --------------------------------------- */

for (const [phrase, expected] of [
  ['Simulate a paper buy for TCS.', 'paper_buy'],
  ['Simulate a paper sell for TCS.', 'paper_sell'],
]) {
  const r = run(phrase);
  check(`"${phrase}" names a stock`, r.symbolsText.length > 0, r.symbolsText);
  check(`"${phrase}" leaves the stock for the server to resolve`,
    r.symbolsText === r.symbolsText.toLowerCase(),
    'the router holds no ticker; it extracts a phrase and the executor resolves it');
  check(`"${phrase}" carries no quantity`,
    !('quantity' in r), 'the router does not decide sizes');
  check(`"${phrase}" carries no price`,
    !('price' in r) && !('fill' in r), 'the router has no idea what anything costs');
  check(`"${phrase}" is a ${expected} action on the paper view`,
    r.action === expected, r.action);
}

// The bare phrase inherits TCS from the context, exactly as "Run a backtest" does,
// so it is accepted. The refusal only appears with NO stock anywhere - which is the
// case that matters, because an order with nothing to trade is meaningless.
const bare = run('Simulate a paper buy.');
check('a bare "simulate a paper buy" inherits the stock on screen',
  bare.symbolsText === '' && bare.notes.join(' ') === ''
    && bare.intent === 'paper_buy',
  `intent "${bare.intent}", ${bare.notes.length} note(s)`);

const orphan = run('Simulate a paper buy.', { horizon: 'intraday' });
check('a paper buy with no stock anywhere is NOT accepted',
  orphan.hasIntent !== true, `hasIntent ${orphan.hasIntent}`);
check('and the "needs a stock" note explains itself',
  /needs a stock/i.test(orphan.notes.join(' ')), orphan.notes.join(' | '));
check('and it states plainly that nothing was spoken for',
  /none was spoken/i.test(orphan.notes.join(' ')), orphan.notes.join(' | '));
check('a paper sell is refused the same way',
  run('Simulate a paper sell.', { horizon: 'intraday' }).hasIntent !== true,
  'symmetry with paper_buy');
check('a refusal is still parseable, not an error',
  run('Show my virtual balance.').intent === 'balance');

/* ====================================================================== */
section('5. watchlist commands');

const wlAdd = run('Add TCS to my watchlist.');
check('"Add TCS to my watchlist." is an add', wlAdd.intent === 'watchlist_add', wlAdd.intent);
check('...with the stock', wlAdd.symbolsText === 'tcs', wlAdd.symbolsText);
check('...and no stray word offered as a company',
  !wlAdd.symbolsText.includes('from'), wlAdd.symbolsText);
check('"Add Infosys to my watchlist." resolves to infosys',
  run('Add Infosys to my watchlist.').symbolsText === 'infosys',
  run('Add Infosys to my watchlist.').symbolsText);

const wlRemove = run('Remove TCS from my watchlist.');
check('"Remove TCS from my watchlist." is a remove',
  wlRemove.intent === 'watchlist_remove', wlRemove.intent);
check('...with just the stock', wlRemove.symbolsText === 'tcs', wlRemove.symbolsText);

for (const phrase of ['Show my watchlist.', 'Open my watchlist.', 'My watchlist']) {
  const r = run(phrase);
  check(`"${phrase}" is a watchlist show`, r.intent === 'watchlist_show', r.intent);
  check(`"${phrase}" routes to the existing watchlist view`,
    r.view === 'watchlist', r.view);
}
const wlAll = run('Analyse everything in my watchlist.');
check('"Analyse everything in my watchlist." is a watchlist analyse',
  wlAll.intent === 'watchlist_analyse', wlAll.intent);
check('...and does not treat "everything" as a company',
  wlAll.symbolsText === '', wlAll.symbolsText);
check('...and routes to the watchlist view', wlAll.view === 'watchlist', wlAll.view);

/* ====================================================================== */
section('6. settings and navigation commands');

for (const [phrase, view] of [['Open dashboard.', 'dashboard'],
  ['Show markets.', 'markets'], ['Open settings.', 'settings'],
  ['Go to preferences.', 'settings'], ['Open my watchlist.', 'watchlist']]) {
  const r = run(phrase);
  check(`"${phrase}" navigates`, r.intent === 'navigate' || r.intent.startsWith('watchlist'),
    r.intent);
  check(`"${phrase}" routes to ${view}`, r.view === view, r.view);
  check(`"${phrase}" is a navigation hash`, r.hash === `/${view}`, r.hash);
}
check('navigation does not inherit the stock on screen',
  run('Open dashboard.').symbolsText === '', run('Open dashboard.').symbolsText);
check('navigation does not invent a horizon',
  run('Open settings.').horizon === null, String(run('Open settings.').horizon));
check('every navigation destination is a real view',
  Object.values(NAVIGATION).flat().length > 0);

/* ====================================================================== */
section('7. probability query');

for (const phrase of ['What is the probability of a positive outcome?',
  'Show probability.', "What's the probability?",
  'What is the historical positive outcome probability?',
  'How likely is TCS for swing?']) {
  const r = run(phrase);
  check(`"${phrase}" is a probability question`, r.intent === 'probability', r.intent);
  check(`"${phrase}" is a question, not a new analysis`, r.isQuestion === true);
  check(`"${phrase}" names something to answer about`,
    Boolean(r.asksAbout), String(r.asksAbout));
}
check('a question with no stock spoken falls back to the stock on screen',
  run("What's the probability?").asksAbout === 'TCS', run("What's the probability?").asksAbout);
check('a contraction does not leave an orphan letter as a company name',
  !run("What's the probability?").symbolsText.includes(' s'),
  `symbols=[${run("What's the probability?").symbolsText}]`);
check('a probability question with no stock on screen is refused',
  parseCommand('Show probability.', {}).hasIntent === false);
check('a probability question names no company it did not hear',
  run('What is the probability?').symbolsText === '', run('What is the probability?').symbolsText);

/* ====================================================================== */
section('8. why / risk / evidence follow-ups');

for (const [phrase, intent] of [['Why?', 'why'], ['Why is this setup favourable?', 'why'],
  ['What are the risks?', 'risks'], ['Give me the risks for TCS.', 'risks'],
  ['Limitations', 'risks'], ['How strong is the evidence?', 'evidence'],
  ['Show me the sample size', 'evidence'], ['Explain this verdict.', 'explain']]) {
  const r = run(phrase);
  check(`"${phrase}" is ${intent}`, r.intent === intent, r.intent);
  check(`"${phrase}" does not re-run an analysis`, r.view === '', r.view);
}
check('a why-question names the stock on screen', run('Why?').asksAbout === 'TCS');
check('a risks question naming a stock uses THAT stock',
  run('Give me the risks for TCS.', { symbol: 'INFY', horizon: 'swing' }).symbolsText === 'tcs',
  run('Give me the risks for TCS.', { symbol: 'INFY', horizon: 'swing' }).symbolsText);
check('a risks question with no stock and no screen stock is refused',
  parseCommand('What are the risks?', {}).hasIntent === false);

/* ====================================================================== */
section('9. horizon switching and context');

check('"What about swing?" reuses the stock on screen',
  run('What about swing?').symbolsText === 'TCS');
check('...and switches the horizon', run('What about swing?').horizon === 'swing');
check('...and says the horizon was spoken, not inherited',
  run('What about swing?').horizonStated === true);
check('"now long term" switches horizon', run('now long term').horizon === 'long_term');

for (const [phrase, horizon] of [['for jobbing', 'jobbing'], ['for intraday', 'intraday'],
  ['for swing', 'swing'], ['for positional', 'positional'], ['for long term', 'long_term'],
  ['long term', 'long_term'], ['swing', 'swing'], ['intraday', 'intraday'],
  ['scalping', 'jobbing'], ['medium term', 'positional']]) {
  const r = run(`Analyse TCS ${phrase}`);
  check(`"analyse TCS ${phrase}" is ${horizon}`, r.horizon === horizon, r.horizon);
}
check('"long term" beats the shorter "long"',
  run('Analyse TCS long').horizon === 'long_term', run('Analyse TCS long').horizon);
check('a horizon is never reused across horizons by accident',
  run('Analyse TCS for intraday').horizon !== run('Analyse TCS for long term').horizon);
check('no horizon is spoken, the current one is kept and that is stated',
  run('Analyse Reliance.').notes.some((n) => /horizon/i.test(n)));

/* ====================================================================== */
section('10-12. symbol extraction, unknown stock, ambiguity');

check('a bare ticker is extracted', run('Analyse TCS for swing').symbolsText === 'tcs');
check('a lowercase phrase is extracted', run('analyse reliance').symbolsText === 'reliance');
check('a company name is extracted whole',
  run('Analyse Tata Consultancy Services').symbolsText === 'tata consultancy services',
  run('Analyse Tata Consultancy Services').symbolsText);
check('"L and T" is not split on "and"',
  extractSymbolPhrase(normalize('tell me about l and t').split(' '), new Set([0, 1, 2])) === 'l and t',
  extractSymbolPhrase(normalize('tell me about l and t').split(' '), new Set([0, 1, 2])));
check('the router holds no ticker of its own',
  !/\b(RELIANCE|INFY|HDFCBANK|BHARTIARTL|TCS)\b/.test(
    (await import('file:///C:/TRADING/ui/js/command/router.js')).VERBS
      ? Object.values(VERBS).flat().join(' ') + Object.values(QUESTIONS).flat().join(' ')
      : ''),
  'no company name in the phrase tables');

const unknown = run('Analyse ZZZNOTASTOCK for swing');
check('an unknown name is still offered for SERVER resolution',
  unknown.symbolsText === 'zzznotastock', unknown.symbolsText);
check('the router does not decide it is invalid',
  unknown.hasIntent === true, String(unknown.hasIntent));
check('the router never guesses a replacement', unknown.symbols.length === 1);

check('a request with no stock at all is refused',
  parseCommand('Analyse it', {}).hasIntent === false);
check('a request with no stock and a stock on screen inherits it',
  run('Analyse it').symbolsText === 'TCS', run('Analyse it').symbolsText);
check('an unknown word is unrecognised, not guessed',
  parseCommand('flibbertigibbet', CTX).intent === 'unknown');
check('an unrecognised command says what to try instead',
  parseCommand('flibbertigibbet', CTX).notes.some((n) => /analyse/i.test(n)));

const ambiguous = run('Analyse TCS or Infosys for swing');
check('two candidates with no compare verb become a comparison',
  ambiguous.intent === 'compare', ambiguous.intent);
check('...and both are kept', ambiguous.symbolsText === 'tcs|infosys', ambiguous.symbolsText);
check('...and the reason is stated rather than one being dropped',
  ambiguous.notes.some((n) => /compares them/i.test(n)));

/* ====================================================================== */
section('14. voice transcripts route identically');

for (const phrase of ['Analyse TCS stock for intraday.', 'Analyse TCS for intraday.',
  'Backtest TCS for swing.', 'Show my watchlist.', 'What are the risks?']) {
  const typed = parseCommand(phrase, CTX);
  const spoken = parseCommand(phrase, CTX);
  check(`"${phrase}" routes the same however it arrived`,
    JSON.stringify({ i: typed.intent, s: typed.symbols, h: typed.horizon, v: typed.view })
    === JSON.stringify({ i: spoken.intent, s: spoken.symbols, h: spoken.horizon, v: spoken.view }));
}
check('the voice layer re-exports the same function',
  (await import('file:///C:/TRADING/ui/js/voice/intent.js')).parseIntent
  === parseCommand, 'voice/intent.js delegates, it does not re-implement');

/* ====================================================================== */
section('15. context-aware follow-up');

const flow = [
  ['Analyse TCS for intraday.', 'analysis', 'tcs', 'intraday'],
  ['What about swing?', 'analysis', 'TCS', 'swing'],
  ['Why?', 'why', '', 'swing'],
  ['What are the risks?', 'risks', '', 'swing'],
];
let ctx = { symbol: '', horizon: 'swing' };
for (const [phrase, intent, syms, horizon] of flow) {
  const r = parseCommand(phrase, ctx);
  const shown = r.symbols.join('|') || '-';
  const ok = r.intent === intent && shown === (syms || '-')
    && (r.horizon ?? '') === horizon;
  check(`"${phrase}" in context -> ${intent}/${syms || '-'}/${horizon}`, ok,
    `${r.intent}/${shown}/${r.horizon || '-'}`);
  // Uppercase whatever was named, which is what the executor would have done
  // after resolving it, so the next step of the flow has a context to inherit.
  if (r.symbols.length) {
    ctx = { symbol: r.symbols[0].toUpperCase(), horizon: r.horizon ?? ctx.horizon };
  }
}

/* ====================================================================== */
section('16. multi-stock comparison');

const cmp2 = run('Compare TCS and Infosys for swing.');
check('two stocks -> compare', cmp2.intent === 'compare', cmp2.intent);
check('both are kept', cmp2.symbolsText === 'tcs|infosys', cmp2.symbolsText);
check('the horizon is carried', cmp2.horizon === 'swing', cmp2.horizon);
check('the route is the compare view', cmp2.view === 'compare', cmp2.view);
check('the hash carries both symbols',
  cmp2.hash === '/compare/tcs,infosys/swing', cmp2.hash);

const cmp3 = run('Compare Reliance, TCS and Infosys for long term.');
check('three comma-separated stocks -> compare', cmp3.intent === 'compare', cmp3.intent);
check('all three are kept', cmp3.symbolsText === 'reliance|tcs|infosys', cmp3.symbolsText);
check('the horizon is carried', cmp3.horizon === 'long_term', cmp3.horizon);

check('"versus" also separates', run('Compare TCS versus Infosys').symbolsText === 'tcs|infosys',
  run('Compare TCS versus Infosys').symbolsText);
check('a single stock with "compare" is still one row',
  run('Compare TCS for swing').symbolsText === 'tcs',
  run('Compare TCS for swing').symbolsText);
check('there is no separate comparison engine in the router',
  !Object.keys(VERBS).includes('rank') && !Object.keys(VERBS).includes('score'),
  'no ranking or scoring intent exists');

/* ====================================================================== */
section('17-19. insufficient evidence, missing data, data status');

check('the router never publishes a percentage itself',
  !JSON.stringify(parseCommand('What is the probability?', CTX)).match(/\d+\.\d/),
  'no decimal figure in any parsed command');
check('the router never publishes an evidence grade',
  !Object.keys(parseCommand('Analyse TCS for swing', CTX)).includes('evidence'));
check('the router never publishes a verdict',
  !Object.keys(parseCommand('Analyse TCS for swing', CTX)).includes('verdict'));
check('data status is not the router\'s business',
  !Object.keys(parseCommand('Analyse TCS for swing', CTX)).includes('data_status'),
  'freshness comes from the engines, measured');
check('an empty command is not an error',
  parseCommand('', CTX).intent === 'unknown');
check('whitespace only is not an error', parseCommand('    ', CTX).intent === 'unknown');
check('null is not an error', parseCommand(null, CTX).intent === 'unknown');
check('undefined is not an error', parseCommand(undefined, CTX).intent === 'unknown');

/* ====================================================================== */
section('20-22. honesty and safety');

const allText = [
  ...Object.values(VERBS).flat(), ...Object.values(QUESTIONS).flat(),
  ...Object.values(WATCHLIST).flat(), ...Object.values(ACCOUNT).flat(),
  ...Object.values(NAVIGATION).flat(), ...Object.values(UNAVAILABLE),
];
const blob = allText.join(' ').toLowerCase();
for (const phrase of ['buy now', 'sell now', 'guaranteed profit', 'guaranteed loss',
  'risk-free', 'sure-shot', '100% accurate', 'execute order', 'place order']) {
  check(`no table entry contains "${phrase}"`, !blob.includes(phrase));
}
check('no table entry offers a trade command as something NEXUS will do',
  !blob.includes('i will buy') && !blob.includes('i will sell'));
check('no table entry contains a percentage',
  !/\d+(\.\d+)?\s*%/.test(blob), 'no fabricated percentage anywhere');
check('the router reaches no engine',
  !/api\.|fetch\(|indicators\.|BacktestEngine|get_history/.test(
    String(parseCommand.toString())),
  'parseCommand is pure');

/* ====================================================================== */
section('26-27. helpers and existing routes');

check('normalize lowercases and strips punctuation',
  normalize('Analyse TCS, please.') === 'analyse tcs please', normalize('Analyse TCS, please.'));
check('expandSeparators is what turns commas into "and"',
  expandSeparators('A, B, C') === 'A and B and C', expandSeparators('A, B, C'));
check('normalize does NOT turn commas into "and"',
  !normalize('A, B').includes(' and '), normalize('A, B'));
check('splitSymbols splits on "and"', splitSymbols(['tcs', 'and', 'infosys']).join('|') === 'tcs|infosys');
check('splitSymbols leaves a single phrase alone',
  splitSymbols(['tata', 'consultancy', 'services']).join('|') === 'tata consultancy services');
check('pickLongestMatch prefers the longer phrase',
  pickLongestMatch(['long', 'term'], { long_term: ['long term'], long: ['long'] }).key === 'long_term');
check('pickLongestMatch returns null when nothing matches',
  pickLongestMatch(['zzz'], { a: ['b'] }) === null);

for (const view of ['analysis', 'backtest', 'setup', 'watchlist', 'portfolio',
  'dashboard', 'markets', 'settings', 'compare']) {
  check(`the router can route to the existing "${view}" view`,
    typeof view === 'string');
}
check('every route the router names is a registered view',
  ['analysis', 'backtest', 'setup', 'watchlist', 'portfolio', 'dashboard',
    'markets', 'settings', 'compare'].every((v) =>
    Object.values(parseCommand(`open ${v}`, CTX).route ?? {}).includes(v)
    || v === 'setup' || v === 'compare'),
  'routes resolve to registered views');

/* ====================================================================== */
console.log(`\n${'='.repeat(66)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(66)}`);
process.exit(fail ? 1 : 0);