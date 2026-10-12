/**
 * NEXUS COMMAND EXECUTOR
 * =======================
 *
 * Takes what the router understood and makes it happen, using only the engines
 * that already exist.
 *
 * THE ONLY PLACE SYMBOLS ARE RESOLVED
 * -----------------------------------
 * Every candidate phrase goes through `api.resolve`, which checks it against
 * `config.DEFAULT_UNIVERSE` on the server. There is no client-side ticker list,
 * no fuzzy matching and no fallback to "the closest name". A phrase that does
 * not resolve produces a refusal naming what is supported, and nothing runs.
 *
 * Nothing here computes anything. `analysis`, `backtest`, `setup` and `portfolio`
 * are reached by navigating to the route their own views already read. The
 * command layer's entire job is to decide *which* existing screen, and to hand it
 * a symbol the server has already vouched for.
 *
 * WHAT IT WILL NOT RUN
 * --------------------
 * `balance`, `trade_history`, `paper_buy` and `paper_sell` are parsed and then
 * refused, because NEXUS has no cash ledger, no fills and no order log. Mapping
 * them onto the portfolio screen would answer a different question while
 * appearing to comply, which is worse than saying no. The refusal text is on the
 * router and is stated in full on screen and aloud.
 *
 * WHY COMPARISONS ARE CAPPED
 * --------------------------
 * `compare` asks the server once per stock. A watchlist can hold 20 symbols and
 * a careless command would then queue 20 sequential indicator passes and a backtest
 * on a machine with 4 GB of RAM. The cap is stated in the response rather than
 * silently truncating, and it is generous enough for the comparisons people
 * actually ask for.
 */

import { api } from '../api.js';
import { parseCommand } from './router.js';

/** Most stocks one comparison will measure at once. */
export const COMPARE_LIMIT = 6;

/** Session context: what the last command established. Follow-ups use it. */
export const session = {
  symbol: '',
  exchange: 'NSE',
  horizon: 'swing',
  assessment: null,
  verdict: null,
  watchlist: [],
  // The virtual account, cached from the last read so a follow-up question such as
  // "and what is my unrealised P/L?" can be answered without a second fetch.
  paper: null,
  // Set by a spoken "simulate a paper buy for TCS" so the paper view opens on the
  // right stock. It is a PREFILL and nothing more: the ticket still requires a
  // confirmation click before anything is filled.
  paperPrefill: null,
  lastIntent: '',
  lastRoute: '',
};

function note(text) {
  return { level: 'note', text };
}
function problem(text) {
  return { level: 'problem', text };
}

/**
 * Update the session from whatever route was chosen.
 *
 * Kept separate so `navigate` and the tests can both call it without executing
 * anything.
 */
export function remember(parsed, resolved = []) {
  session.lastIntent = parsed.intent;
  session.lastRoute = parsed.route?.view ?? '';
  if (resolved.length) session.symbol = resolved[0];
  else if (parsed.symbols.length === 1 && /^[A-Z0-9.&-]{1,12}$/.test(parsed.symbols[0])) {
    // A bare ticker typed in caps is already a symbol; a phrase is not.
    session.symbol = parsed.symbols[0];
  }
  if (parsed.horizon) session.horizon = parsed.horizon;
  return session;
}

/** The context the router should be given for the next command. */
export function currentContext() {
  return { symbol: session.symbol, horizon: session.horizon, watchlist: session.watchlist };
}

/**
 * Resolve one candidate phrase through the server.
 *
 * Returns `{ ticker, exchange, resolved }`. `resolved: false` carries the
 * server's own explanation, which is shown rather than replaced.
 */
export async function resolveOne(phrase, exchange) {
  const result = await api.resolve(phrase);
  if (!result.ok || !result.data?.resolved) {
    return {
      resolved: false,
      ticker: null,
      exchange: exchange ?? null,
      reason: result.data?.reason ?? result.message ?? 'That could not be resolved.',
    };
  }
  return {
    resolved: true,
    ticker: result.data.ticker,
    exchange: result.data.exchange ?? exchange ?? 'NSE',
    matched: result.data.matched,
  };
}

/**
 * Execute a command.
 *
 * Args:
 *   text:     the raw command.
 *   options:  { navigate, speak, force } - `navigate(hash)` defaults to setting
 *             `location.hash`; `speak(text)` defaults to a no-op so this stays
 *             testable in Node.
 *
 * Returns a result object the caller renders:
 *   { understood, parsed, symbols, lines, messages, route, refused, spoken }
 */
export async function execute(text, options = {}) {
  const { navigate, speak = () => {} } = options;
  const go = navigate ?? ((hash) => { location.hash = hash; });

  const parsed = parseCommand(text, currentContext());
  const messages = [];
  for (const n of parsed.notes ?? []) messages.push(note(n));

  if (!parsed.hasIntent) {
    // Spoken as well as shown. A refusal the user can only see is a refusal the
    // voice user never hears, and the microphone user asked out loud.
    const reason = parsed.notes?.at(-1)
      ?? 'NEXUS did not understand that. Try "analyse TCS for intraday", '
       + '"backtest Reliance for swing", "show my watchlist" or "what are the risks".';
    const spoken = String(text ?? '').trim() ? reason : '';
    if (spoken) speak(spoken);
    return {
      understood: 'Nothing to do',
      parsed,
      symbols: [],
      lines: [],
      messages: [...messages, problem(reason)],
      route: '',
      refused: true,
      spoken,
    };
  }

  // ---- refusals with no engine behind them -------------------------------
  if (!parsed.available) {
    const spoken = `${parsed.unavailableReason}`;
    speak(spoken);
    return {
      understood: `${parsed.intent.replace(/_/g, ' ')} — not available`,
      parsed,
      symbols: [],
      lines: [],
      messages: [...messages, problem(parsed.unavailableReason)],
      route: '',
      refused: true,
      spoken,
    };
  }

  // ---- questions answered from the current reading ------------------------
  if (parsed.isQuestion) {
    return answerQuestion(parsed, { speak, messages });
  }

  // ---- navigation ---------------------------------------------------------
  if (parsed.intent === 'navigate' || parsed.route?.view === 'portfolio') {
    const view = parsed.route?.view;
    go(`/${view}`);
    remember(parsed, []);
    const lines = view === 'portfolio'
      ? ['PAPER / VIRTUAL MONEY', 'Positions you recorded yourself.', 'NEXUS places no orders.']
      : [];
    return {
      understood: `open ${view}`,
      parsed, symbols: [], lines, messages, route: `/${view}`,
      refused: false, spoken: '',
    };
  }

  // ---- paper trading ------------------------------------------------------
  if (parsed.route?.view === 'paper') {
    return runPaper(parsed, { go, speak, messages });
  }

  // ---- watchlist ----------------------------------------------------------
  if (parsed.intent.startsWith('watchlist_')) {
    return runWatchlist(parsed, { go, speak, messages });
  }

  // ---- everything that needs a resolved stock -----------------------------
  const resolved = [];
  const unresolved = [];
  for (const phrase of parsed.symbols) {
    const one = await resolveOne(phrase, parsed.exchange);
    if (one.resolved) resolved.push(one);
    else unresolved.push({ phrase, reason: one.reason });
  }

  if (!resolved.length) {
    for (const bad of unresolved) messages.push(problem(`${bad.phrase}: ${bad.reason}`));
    remember(parsed, []);
    const spoken = 'NEXUS could not match that to a stock it supports, so nothing '
      + 'was analysed. Type the ticker instead.';
    speak(spoken);
    return {
      understood: 'nothing matched', parsed, symbols: [], lines: [], messages,
      route: '', refused: true, spoken,
    };
  }

  for (const bad of unresolved) {
    messages.push(problem(`"${bad.phrase}" was not analysed: ${bad.reason}`));
  }

  const tickers = resolved.map((r) => r.ticker);
  const horizon = parsed.route?.horizon ?? parsed.horizon ?? session.horizon;
  const first = resolved[0];

  // ---- comparison ---------------------------------------------------------
  if (parsed.intent === 'compare') {
    const capped = tickers.slice(0, COMPARE_LIMIT);
    if (tickers.length > capped.length) {
      messages.push(note(
        `Only the first ${COMPARE_LIMIT} of ${tickers.length} stocks were measured. `
        + `NEXUS did not silently drop the rest: ${tickers.slice(COMPARE_LIMIT).join(', ')} `
        + 'were left out. Measure fewer stocks at once.'));
    }
    const hash = `/compare/${capped.join(',')}/${horizon}`;
    go(hash);
    remember({ ...parsed, horizon }, capped);
    return {
      understood: `compare ${capped.join(', ')} for ${horizon.replace('_', ' ')}`,
      parsed, symbols: capped, lines: [], messages, route: hash,
      refused: false, spoken: '',
    };
  }

  // ---- single-stock routes ------------------------------------------------
  const view = parsed.route?.view ?? 'analysis';
  const hash = `/${view}/${encodeURIComponent(first.ticker)}/${horizon}`;
  go(hash);
  remember({ ...parsed, horizon }, tickers);

  const lines = [];
  if (view === 'backtest') lines.push('ROUTE TO THE EXISTING BACKTEST ENGINE');
  if (view === 'setup') lines.push('ROUTE TO THE EXISTING TRADE SETUP ENGINE');
  if (view === 'analysis') lines.push('ROUTE TO THE EXISTING ANALYSIS PIPELINE');

  return {
    understood: `${parsed.intent} ${first.ticker} for ${String(horizon).replace('_', ' ')}`,
    parsed, symbols: tickers, lines, messages, route: hash,
    refused: false, spoken: '',
  };
}

/* ---------------------------------------------------------------- paper trading */

/**
 * Paper trading. VIRTUAL MONEY - no broker, no Demat, no real order.
 *
 * THE ONE RULE THAT MATTERS HERE
 * ------------------------------
 * `paper_buy` and `paper_sell` NEVER place an order.
 *
 * They navigate to the paper view, prefill it, and stop. The only thing that fills
 * an order is a person clicking CONFIRM on the ticket, which is rendered by
 * `components/order_ticket.js` and cannot be triggered from here.
 *
 * That is deliberate for the typed path and essential for the spoken one. A
 * recogniser mishears things; "sell everything" landing on a recogniser's stray
 * word must not close a position. Routing a voice command to a confirmation dialog
 * a human still has to click turns an unavoidable speech error into a harmless
 * one.
 *
 * Every spoken line uses PAPER, VIRTUAL or SIMULATION. None of them says an order
 * was placed, because none was.
 */
async function runPaper(parsed, { go, speak, messages }) {
  const intent = parsed.intent;

  // ---- the read-only intents: answer from the account ------------------
  const READS = new Set(['balance', 'paper_pnl', 'position_count', 'trade_history']);

  if (READS.has(intent)) {
    const result = await api.paper();
    if (!result.ok) {
      const spoken = 'NEXUS could not read the paper account just now. Nothing was '
        + 'changed.';
      speak(spoken);
      messages.push(problem(`Paper account unreadable: ${result.message}`));
      go('/paper');
      return {
        understood: 'read the paper account', parsed, symbols: [], lines: [],
        messages, route: '/paper', refused: true, spoken,
      };
    }

    const account = result.data.account;
    session.paper = account;
    go('/paper');
    remember(parsed, []);

    const lines = [PAPER_SPOKEN_PREFIX, ...paperAnswer(account, intent)];
    const spoken = lines.join(' ');
    speak(spoken);

    if (intent === 'trade_history') {
      const count = account.completed_trades;
      messages.push(note(count
        ? `${count} simulated fill(s) recorded. Virtual money only.`
        : 'No paper trades have been simulated yet.'));
    }

    return {
      understood: `paper ${intent}`, parsed, symbols: [], lines, messages,
      route: '/paper', refused: false, spoken,
    };
  }

  // ---- the order intents: OPEN A TICKET, NEVER FILL ---------------------
  if (intent === 'paper_buy' || intent === 'paper_sell') {
    const side = intent === 'paper_buy' ? 'buy' : 'sell';
    const one = parsed.symbols.length
      ? await resolveOne(parsed.symbols[0], parsed.exchange)
      : { resolved: false, reason: 'no stock was named' };

    if (!one.resolved) {
      const spoken = `NEXUS needs a stock for a paper ${side}, and could not match `
        + `${parsed.symbols[0] ?? 'that'} to one it supports. No order was placed.`;
      speak(spoken);
      messages.push(problem(`${parsed.symbols[0] ?? 'That'}: ${one.reason}`));
      return {
        understood: `paper ${side} (unresolved)`, parsed, symbols: [], lines: [],
        messages, route: '', refused: true, spoken,
      };
    }

    // Prefill the paper form so the ticket opens on the right stock, then let the
    // person decide. Nothing is filled by arriving here.
    session.paperPrefill = {
      side, symbol: one.ticker, exchange: one.exchange, quantity: 10,
    };
    go('/paper');
    remember(parsed, [{ ticker: one.ticker, exchange: one.exchange }]);

    const spoken = `Opening a PAPER ${side.toUpperCase()} ticket for ${one.ticker}. `
      + 'This is SIMULATION with virtual money. No order is placed until you confirm '
      + 'it, and nothing reaches an exchange.';
    speak(spoken);
    messages.push(note(
      `Paper ${side} ticket opened for ${one.ticker}. Confirm to simulate the fill.`));

    return {
      understood: `open paper ${side} ticket for ${one.ticker}`,
      parsed,
      symbols: [{ ticker: one.ticker, exchange: one.exchange }],
      lines: [PAPER_SPOKEN_PREFIX, `Paper ${side} ticket opened for ${one.ticker}.`,
        'Confirm on screen to fill. No order is placed by voice.'],
      messages, route: '/paper', refused: false, spoken,
    };
  }

  const spoken = 'NEXUS did not understand that as a paper-trading command. '
    + 'Nothing was changed.';
  speak(spoken);
  return {
    understood: 'paper (unhandled)', parsed, symbols: [], lines: [], messages,
    route: '', refused: true, spoken,
  };
}

/** Spoken first line for anything about the virtual account. */
const PAPER_SPOKEN_PREFIX = 'Virtual money only, sir.';

/**
 * The spoken answer for a read-only paper intent.
 *
 * Every figure comes from the account the API just returned, so what is spoken and
 * what is on screen are the same numbers. A missing figure is said as missing - it
 * is never rounded to zero, because "your unrealised P/L is zero" and "NEXUS could
 * not price that position" are completely different facts.
 */
function paperAnswer(account, intent) {
  const rupees = (v) => (v === null || v === undefined
    ? 'is not available right now'
    : `is ${spokenRupees(v)}`);
  const parts = [];

  if (intent === 'balance') {
    parts.push(`Your available virtual cash ${rupees(account.cash)}.`);
    parts.push(`Virtual capital started at ${spokenRupees(account.starting_capital)}.`);
    parts.push(`You have ${account.open_positions} open paper position(s).`);
    return parts;
  }

  if (intent === 'position_count') {
    // A count, not a valuation. Answering "how many" with a percentage would be
    // giving a number nobody asked for.
    const open = account.open_positions;
    const trades = account.completed_trades;
    if (!open) {
      parts.push('You have no open paper positions.');
    } else if (open === 1) {
      parts.push('You have one open paper position.');
    } else {
      parts.push(`You have ${open} open paper positions.`);
    }
    parts.push(`Your available virtual cash is ${spokenRupees(account.cash)}.`);
    parts.push(`${trades} simulated trade${trades === 1 ? '' : 's'} completed.`);
    return parts;
  }

  if (intent === 'paper_pnl') {
    parts.push(`Your virtual total profit and loss ${rupees(account.total_pnl)}.`);
    if (account.total_return_pct !== null && account.total_return_pct !== undefined) {
      parts.push(`That is ${Math.abs(Number(account.total_return_pct)).toFixed(2)} percent `
        + `${Number(account.total_return_pct) >= 0 ? 'up' : 'down'} on virtual capital.`);
    }
    parts.push(`Realised is ${account.realised_pnl === null ? 'not available'
      : spokenRupees(account.realised_pnl)}.`);
    parts.push(`Unrealised is ${account.unrealised_pnl === null ? 'not available'
      : spokenRupees(account.unrealised_pnl)}.`);
    if (account.unpriced_positions > 0) {
      parts.push(`${account.unpriced_positions} position(s) have no current price, so `
        + 'the total is withheld rather than guessed.');
    }
    return parts;
  }

  if (intent === 'portfolio') {
    if (!account.open_positions) {
      parts.push('You have no open paper positions.');
      parts.push(`Your available virtual cash is ${spokenRupees(account.cash)}.`);
      return parts;
    }
    parts.push(`You hold ${account.open_positions} paper position(s).`);
    for (const p of account.positions) {
      const move = p.unrealised_pnl === null || p.unrealised_pnl === undefined
        ? 'no current price, so the P/L is not available'
        : `a virtual unrealised profit and loss of ${spokenRupees(p.unrealised_pnl)}`;
      parts.push(`${p.symbol}, ${Number(p.quantity)} shares at an average entry of `
        + `${spokenRupees(p.average_entry, 0)}, ${move}.`);
    }
    return parts;
  }

  // trade_history
  if (!account.completed_trades) {
    parts.push('No paper trades have been simulated yet.');
    return parts;
  }
  parts.push(`${account.completed_trades} simulated fill(s) are recorded.`);
  const last = account.trades[account.trades.length - 1];
  if (last) {
    parts.push(`The most recent was a simulated ${last.side} of ${last.quantity} `
      + `${last.symbol} at ${spokenRupees(last.execution_price, 0)}.`);
  }
  return parts;
}

/**
 * Rupees, in the form a person would say them.
 *
 * Indian digit grouping, and "lakh"/"crore" for the larger figures, because
 * "one crore two lakh" is how the number is actually said. Falls back to digits
 * below a lakh, where grouping by ten thousand would be worse than reading it out.
 */
function spokenRupees(value, digits = 2) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 'an unavailable amount';
  const abs = Math.abs(n);
  if (abs >= 10000000) return `${(n / 10000000).toFixed(2)} crore rupees`;
  if (abs >= 100000) return `${(n / 100000).toFixed(2)} lakh rupees`;
  return `${n.toLocaleString('en-IN', {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  })} rupees`;
}

/* ------------------------------------------------------------------ watchlist */

async function runWatchlist(parsed, { go, speak, messages }) {
  const intent = parsed.intent;

  if (intent === 'watchlist_show') {
    const result = await api.watchlist();
    if (result.ok) session.watchlist = (result.data.items ?? []).map((i) => i.symbol);
    go('/watchlist');
    return {
      understood: 'show watchlist', parsed, symbols: [], lines: [], messages,
      route: '/watchlist', refused: false, spoken: '',
    };
  }

  if (intent === 'watchlist_analyse') {
    const result = await api.watchlist();
    const symbols = result.ok ? (result.data.items ?? []).map((i) => i.symbol) : [];
    session.watchlist = symbols;
    if (!symbols.length) {
      messages.push(note('The watchlist is empty, so there is nothing to analyse.'));
      go('/watchlist');
      return {
        understood: 'watchlist is empty', parsed, symbols: [], lines: [], messages,
        route: '/watchlist', refused: false, spoken: '',
      };
    }
    const capped = symbols.slice(0, COMPARE_LIMIT);
    if (symbols.length > capped.length) {
      messages.push(note(
        `Only the first ${COMPARE_LIMIT} of ${symbols.length} watchlist entries were `
        + `measured. Left out: ${symbols.slice(COMPARE_LIMIT).join(', ')}.`));
    }
    const horizon = parsed.horizon ?? session.horizon;
    const hash = `/compare/${capped.join(',')}/${horizon}`;
    go(hash);
    remember({ ...parsed, horizon }, capped);
    return {
      understood: `analyse ${capped.length} watchlist entries`, parsed,
      symbols: capped, lines: [], messages, route: hash, refused: false, spoken: '',
    };
  }

  // add / remove both need a resolved ticker.
  const [phrase] = parsed.symbols;
  const one = await resolveOne(phrase, parsed.exchange);
  if (!one.resolved) {
    const spoken = 'NEXUS could not match that to a stock it supports.';
    speak(spoken);
    return {
      understood: 'nothing matched', parsed, symbols: [], lines: [],
      messages: [...messages, problem(one.reason)], route: '', refused: true, spoken,
    };
  }

  if (intent === 'watchlist_add') {
    const result = await api.addWatchlist({
      symbol: one.ticker, exchange: one.exchange, note: '',
    });
    session.watchlist = result.ok
      ? (result.data.items ?? []).map((i) => i.symbol)
      : session.watchlist;
    go('/watchlist');
    const spoken = `${one.ticker} has been added to your watchlist.`;
    speak(spoken);
    return {
      understood: `add ${one.ticker} to watchlist`, parsed, symbols: [one.ticker],
      lines: [result.ok ? `ADDED ${one.ticker}` : 'NOT ADDED'],
      messages: [...messages, ...(result.ok ? [] : [problem(result.message)])],
      route: '/watchlist', refused: !result.ok, spoken,
    };
  }

  // watchlist_remove
  const result = await api.removeWatchlist(one.ticker, one.exchange);
  session.watchlist = result.ok
    ? (result.data.items ?? []).map((i) => i.symbol)
    : session.watchlist;
  go('/watchlist');
  const spoken = `${one.ticker} has been removed from your watchlist.`;
  speak(spoken);
  return {
    understood: `remove ${one.ticker} from watchlist`, parsed, symbols: [one.ticker],
    lines: [result.ok ? `REMOVED ${one.ticker}` : 'NOT REMOVED'],
    messages: [...messages, ...(result.ok ? [] : [problem(result.message)])],
    route: '/watchlist', refused: !result.ok, spoken,
  };
}

/* ------------------------------------------------------------------ questions */

/**
 * Answer a follow-up from the assessment already on screen.
 *
 * Reads only the payload the card was rendered from, so the spoken answer quotes
 * figures the reader can see. Nothing is recalculated, and no request is made -
 * a follow-up must not reload the screen.
 */
function answerQuestion(parsed, { speak, messages }) {
  const source = session.assessment;
  if (!source) {
    const spoken = 'NEXUS has no current result to answer that from. Ask for one '
      + 'first, for example: analyse TCS stock for intraday.';
    speak(spoken);
    return {
      understood: parsed.intent, parsed, symbols: [], lines: [], messages,
      route: '', refused: true, spoken,
    };
  }

  let body = '';
  let label = '';

  if (parsed.intent === 'why') {
    label = 'WHY';
    const parts = [];
    if (source.statement) parts.push(source.statement);
    for (const f of source.supporting ?? []) parts.push(`Supporting: ${f.detail}`);
    for (const f of source.opposing ?? []) parts.push(`Against it: ${f.detail}`);
    for (const c of source.conflicts ?? []) parts.push(c);
    body = parts.length ? parts.join(' ') : 'No supporting or opposing factor was recorded.';
  } else if (parsed.intent === 'risks') {
    label = 'RISKS';
    const parts = [];
    for (const l of source.limitations ?? []) parts.push(l);
    for (const f of source.opposing ?? []) parts.push(f.detail);
    for (const m of source.not_available ?? []) parts.push(m);
    body = parts.length ? parts.join(' ') : 'No measured limitation was recorded.';
  } else if (parsed.intent === 'probability') {
    label = 'PROBABILITY';
    if (source.favourable_pct == null) {
      body = `Probability is unavailable for ${source.symbol ?? 'this stock'}. `
        + `${(source.reasons ?? [])[0] ?? 'The evidence was insufficient.'} `
        + 'NEXUS will not estimate one.';
    } else {
      body = `The historical positive-outcome probability is `
        + `${Number(source.favourable_pct).toFixed(1)} percent and the negative-outcome `
        + `probability is ${Number(source.unfavourable_pct).toFixed(1)} percent, `
        + `measured over ${source.sample_size} comparable historical setups. `
        + `The verdict is ${String(source.state ?? '').toUpperCase()}.`;
    }
  } else if (parsed.intent === 'evidence') {
    label = 'EVIDENCE';
    const quality = source.evidence_quality ?? {};
    body = `Evidence strength is ${String(source.evidence ?? 'LOW')}. `
      + `It rests on ${source.sample_size ?? 0} comparable historical setups`
      + (quality.window_start && quality.window_end
        ? ` between ${String(quality.window_start).slice(0, 10)} and `
          + `${String(quality.window_end).slice(0, 10)}.` : '.')
      + ` A percentage needs ${quality.min_samples_for_a_percentage ?? 30}. `
      + `This result has ${quality.margin_applied ?? '-'} points of margin applied.`;
  } else {
    // explain
    label = 'EXPLAIN';
    body = source.statement ?? 'There is no current result to explain.';
  }

  speak(body);
  return {
    understood: `${parsed.intent} ${session.symbol}`.trim(),
    parsed,
    symbols: session.symbol ? [session.symbol] : [],
    lines: [label, body],
    messages,
    route: '',
    refused: false,
    spoken: body,
  };
}

/**
 * Publish the assessment currently on screen.
 *
 * Called by the analysis view after it renders. Follow-up questions are answered
 * from exactly this object, which is the same payload the card was drawn from -
 * so "what are the risks?" reads the risks on screen rather than recomputing
 * them, and cannot drift from them.
 */
export function setCurrentAssessment(assessment) {
  session.assessment = assessment;
  session.verdict = assessment?.verdict ?? null;
  if (assessment?.symbol) session.symbol = String(assessment.symbol).toUpperCase();
  if (assessment?.horizon) session.horizon = assessment.horizon;
  return session;
}

export default { execute, remember, currentContext, resolveOne, setCurrentAssessment,
  session, COMPARE_LIMIT };