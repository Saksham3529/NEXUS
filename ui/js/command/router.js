/**
 * NEXUS UNIFIED COMMAND ROUTER
 * ============================
 *
 * One deterministic parser that turns what a person typed or said into an
 * intent, and an intent into a route. Both the command bar and the microphone
 * call this; `voice/intent.js` re-exports it, so there is exactly one
 * implementation of "what did they mean".
 *
 * WHY IT IS TABLE-DRIVEN AND NOT A MODEL
 * --------------------------------------
 * Every phrase NEXUS knows about is DATA in the tables below. Matching is
 * longest-phrase-wins over token counts. No ML, no weights, no network call to
 * classify intent, and no LLM in the path - which is what keeps it usable on a
 * 4 GB laptop and, more importantly, what makes it testable. A routing bug shows
 * up as a failing assertion in `check_command.mjs` rather than as a stock that
 * quietly got analysed.
 *
 * IT DOES NOT KNOW ANY STOCK NAMES
 * --------------------------------
 * The router has no symbol table, no alias list and no ticker database. It only
 * extracts a *candidate phrase* - the words that might name a company - and the
 * caller resolves it against the server, which checks it against
 * `config.DEFAULT_UNIVERSE`. A second symbol list here would be a second thing to
 * keep in step with the first, and a voice feature that guesses a ticker sends
 * the user to a different company than they named.
 *
 * IT ROUTES; IT DOES NOT COMPUTE
 * ------------------------------
 * Everything here is a pure function of a string and a context object. No fetch,
 * no indicator, no engine. The command maps to an existing view and the existing
 * view does what it already did.
 *
 * PAPER TRADING IS A REAL FEATURE NOW
 * ------------------------------------
 * An earlier version of this file refused `virtual balance`, `trade history`,
 * `simulate a paper buy` and `simulate a paper sell`, because NEXUS genuinely had
 * no cash ledger, no fills and no trade log. It has all three now, as a VIRTUAL
 * paper account: real prices, modelled charges, stated slippage, exact bookkeeping
 * and a full simulated trade log. So those four intents route to `#/paper` instead
 * of being refused.
 *
 * The refusal table `UNAVAILABLE` survives, empty, because it is still the right
 * place for a refusal and the four reasons are worth keeping in the history.
 *
 * WHAT THE ROUTER DOES NOT DO
 * ---------------------------
 * It does not know that an order exists. `paper_buy` and `paper_sell` route to the
 * paper view and name the action; the executor opens a ticket and stops. Nothing
 * in this file can fill an order, and nothing here is told what one costs.
 *
 * HINDI / HINGLISH
 * ----------------
 * The tables are data and the matcher works on token counts, so Devanagari
 * phrases can be added as entries without touching `parseCommand`. Transliteration
 * is deliberately not implemented: the recogniser returns whatever script was
 * spoken, so matching a Devanagari phrase reliably needs a transliteration step
 * that this build does not have. Devanagari input is refused with a stated
 * reason instead of being guessed at.
 */

const HORIZON_PHRASES = {
  intraday: [
    'intraday', 'intra day', 'in trade', 'intra', 'day trade', 'day trading',
    'today', 'for the day', 'short term', 'intra dat',
  ],
  swing: [
    'swing', 'swings', 'swing trade', 'swing trading', 'for a swing',
    'few days', 'some days', 'next week', 'swinging',
  ],
  positional: [
    'positional', 'position', 'position trading', 'position trade', 'medium term',
    'mid term', 'few weeks', 'for weeks', 'positional trade',
  ],
  long_term: [
    'long term', 'longterm', 'long', 'long haul', 'positional long',
    'investment', 'invest', 'investing', 'for months', 'year', 'yearly',
    'long term trade',
  ],
  jobbing: [
    'jobbing', 'job', 'scalping', 'scalp', 'intraday jobbing', 'quick trade',
  ],
};

/**
 * Verbs, grouped by what they mean, so a phrase is added to exactly one place.
 *
 * `compare` is listed before `analysis` in resolution order because "compare TCS
 * and Infosys" also contains no analysis verb, but "analysis" phrases are far
 * more common and would otherwise swallow it.
 */
const VERBS = {
  compare: [
    'compare', 'comparison', 'side by side',
  ],
  backtest: [
    'backtest', 'back test', 'backtest the', 'test the strategy',
    'run a backtest', 'simulate the strategy', 'simulate a strategy',
  ],
  setup: [
    'set up', 'setup', 'trade setup', 'trade plan', 'entry and stop',
    'risk reward', 'set the setup',
  ],
  explain: [
    'explain this verdict', 'explain the verdict', 'explain the assessment',
    'explain', 'elaborate', 'in english please',
  ],
  analysis: [
    'analyse', 'analyze', 'analysis', 'check', 'look at', 'tell me about',
    'what about', 'give me', 'read', 'review', 'examine', 'show me', 'view',
    'how is', 'how are', 'how does', 'rate', 'run analysis on', 'screen',
    'can you check', 'do a deep dive on',
  ],
};

/** Questions about the result already on screen. They never re-run anything. */
const QUESTIONS = {
  why: [
    'why', 'why is it', 'why are', 'why is this', 'reason', 'reasons',
    'why this', 'explain why', 'how did you', 'how do you know', 'justify',
    'why the verdict',
  ],
  risks: [
    'risks', 'risk', 'what are the risks', 'what is the risk', 'concerns',
    'downsides', 'downside', 'worst case', 'against it',
    'what could go wrong', 'limitations', 'give me the risks',
  ],
  probability: [
    'probability', 'probabilities', 'verdict', 'how likely',
    'what is the chance', 'chance', 'historical outcome', 'evidence',
    'positive outcome', 'probability of a positive outcome', 'chance of profit',
    'chance of a profit', 'win rate', 'winrate', 'hit rate', 'success rate',
    "what's the probability", 'show probability', 'what is the probability',
  ],
  evidence: [
    'how strong is the evidence', 'how strong is evidence', 'evidence strength',
    'how much evidence', 'sample size', 'how reliable', 'how confident',
  ],
};

/** Watchlist commands. */
const WATCHLIST = {
  add: [
    'add to my watchlist', 'add to watchlist', 'add to the watchlist',
    'watch this', 'track this', 'start tracking', 'add', 'watch', 'track',
  ],
  remove: [
    'remove from my watchlist', 'remove from watchlist', 'remove from the watchlist',
    'delete from my watchlist', 'delete from watchlist', 'stop tracking',
    'unwatch', 'remove', 'delete', 'drop from my watchlist',
  ],
  show: [
    'show my watchlist', 'show the watchlist', 'my watchlist', 'open my watchlist',
    'open the watchlist', 'watchlist', 'what am i watching', 'list my watchlist',
  ],
  analyse: [
    'analyse everything in my watchlist', 'analyze everything in my watchlist',
    'analyse my watchlist', 'analyze my watchlist', 'analyse all in my watchlist',
    'screen my watchlist', 'run everything in my watchlist',
  ],
};

/**
 * Portfolio and paper commands.
 *
 * `available: false` entries are REAL and parsed, then refused. They are listed
 * separately rather than left unmapped so that "simulate a paper buy for TCS"
 * produces an honest answer instead of quietly opening the analysis screen,
 * which would look like it had complied.
 */
const ACCOUNT = {
  portfolio: [
    'show my paper portfolio', 'show my portfolio', 'my paper portfolio',
    'my portfolio', 'show portfolio', 'paper portfolio', 'portfolio',
    'show my positions', 'my positions', 'show my holdings', 'my holdings',
  ],
  paper_pnl: [
    'show my paper p&l', 'my paper p&l', 'paper p&l', 'show my p&l', 'my p&l',
    'profit and loss', 'show my profit', 'my profit', 'paper profit',
  ],
  // Its own intent, not folded into paper_pnl. "How many positions do I have?" is
  // a question about the account, and answering it with a P/L percentage would
  // give a number nobody asked for - the same mistake as answering "how many" with
  // "how much".
  position_count: [
    'how many paper positions do i have', 'how many positions do i have',
    'how many paper positions', 'paper positions', 'open paper positions',
    'my paper positions', 'show my paper positions',
  ],
  balance: [
    'show my virtual balance', 'virtual balance', 'show my paper balance',
    'paper balance', 'my balance', 'show my cash', 'cash balance',
    'virtual capital', 'paper capital',
    // Question forms, which is how people actually ask. Without these the phrase
    // fell through to `unknown`, which the executor answers as "not understood"
    // even though the words were perfectly clear.
    'how much virtual cash do i have', 'how much virtual cash', 'virtual cash',
    'how much paper cash do i have', 'how much cash do i have',
  ],
  trade_history: [
    'show my paper trade history', 'paper trade history', 'trade history',
    'my trades', 'paper trades', 'trade log', 'show my paper trades',
    'trading history',
  ],
  paper_buy: [
    'simulate a paper buy for', 'simulate a paper buy of', 'paper buy',
    'simulate buying', 'simulate a buy', 'virtual buy',
  ],
  paper_sell: [
    'simulate a paper sell for', 'simulate a paper sell of', 'paper sell',
    'simulate selling', 'simulate a sell', 'virtual sell',
  ],
};

/** Bare navigation. These need no symbol and no horizon. */
const NAVIGATION = {
  dashboard: ['open dashboard', 'show dashboard', 'go to dashboard', 'dashboard',
    'home', 'overview', 'go home'],
  markets: ['open markets', 'show markets', 'go to markets', 'markets',
    'market screen', 'open the market screen'],
  settings: ['open settings', 'show settings', 'go to settings', 'settings',
    'preferences', 'open preferences', 'change settings'],
};

/**
 * Commands with no engine behind them.
 *
 * WHAT THIS USED TO CONTAIN, AND WHY IT IS NOW EMPTY
 * --------------------------------------------------
 * This table once held refusals for `balance`, `trade_history`, `paper_buy` and
 * `paper_sell`, on the honest ground that NEXUS had no cash ledger, no fills and no
 * trade log. That is no longer true: NEXUS now has a virtual paper account with
 * exact bookkeeping, a simulated fill priced from a real quote, and a full trade
 * history. The phrases were always parsed and mapped - they are in `ACCOUNT`
 * below - so nothing needed adding to the parser.
 *
 * The table is kept, empty, rather than deleted, because it is still the right
 * place for a refusal. If somebody later asks for something NEXUS cannot do, the
 * decision belongs here, in the router, where it is visible rather than buried in
 * an executor.
 *
 * WHAT IS STILL REFUSED, AND WHERE
 * --------------------------------
 * Nothing in this table refuses paper trading any more. `paper_buy` and
 * `paper_sell` route to the ticket, which REQUIRES a confirmation click before
 * anything is filled. A spoken "simulate a paper buy for TCS" opens the ticket and
 * stops. It never fills an order on a voice command alone, because a misheard
 * phrase must not be able to open a position.
 */
const UNAVAILABLE = {};

/** Where each intent lands. Views are the ones that already exist. */
export const ROUTES = {
  analysis: 'analysis',
  backtest: 'backtest',
  setup: 'setup',
  compare: 'compare',
  watchlist: 'watchlist',
  portfolio: 'portfolio',
  paper: 'paper',
  dashboard: 'dashboard',
  markets: 'markets',
  settings: 'settings',
};

/**
 * Words that join several symbols into one phrase.
 *
 * `versus` and `vs` live here rather than in VERBS.compare. When they were verbs
 * they were consumed as the action, which removed the very word that separates
 * the two names, and "Compare TCS versus Infosys" arrived as one candidate
 * called "tcs versus infosys". As separators they do the opposite of what a verb
 * should: they are the thing BETWEEN the two stocks, and dropping it leaves two.
 *
 * "Compare TCS and Infosys" still works because "compare" is a real verb, and
 * bare "TCS versus Infosys" works because two candidates become a comparison.
 */
const LIST_SEPARATORS = new Set([
  'and', 'or', 'plus', 'along with', 'with', 'versus', 'vs', 'against',
  'compared', 'compared to',
]);

/** Words that can never be part of a company name. */
const NON_SYMBOL_WORDS = new Set([
  'nse', 'bse', 'india', 'indian', 'market', 'markets', 'rupees', 'rupee',
  'lakh', 'crore', 'percent', 'percentage', 'setup', 'backtest', 'watchlist',
  'portfolio', 'settings', 'dashboard', 'position', 'positions', 'holdings',
  'paper', 'virtual', 'balance', 'simulate', 'simulating', 'profit', 'loss',
  'p&l', 'trades', 'history', 'everything', 'all', 'me', 'my', 'mine',
  'stock', 'stocks', 'share', 'shares', 'company', 'hold', 'holding', 'buy',
  'sell', 'long', 'short', 'again', 'please', 'nexus',
]);

/**
 * Question and pronoun scaffolding. None of these can be a company name, and
 * without them "Why is this setup favourable?" offers "this favourable" to the
 * resolver, which then has to be told it is nonsense.
 *
 * `and` is deliberately NOT here. "L&T" is spoken as "L and T" and the
 * resolver's alias for that company is the three-word phrase "l and t".
 */
const STOPWORDS = [
  'please', 'for', 'from', 'the', 'a', 'an', 'of', 'on', 'in', 'at', 'to',
  'then', 'now', 'about', 'karo', 'kare', 'karna', 'kar', 'do', 'hai', 'ka',
  'ki', 'ke', 'ko', 'aur',
  'what', 'is', 'are', 'was', 'were', 'it', 'there', 'be', 'been', 'being',
  'has', 'have', 'had', 'much', 'likely', 'again', 'any', 'some',
  'this', 'that', 'these', 'those', 'its', 'verdict', 'probability',
  'outcome', 'outcomes', 'favourable', 'unfavourable', 'favorable',
  'unfavorable', 'positive', 'negative', 'good', 'bad', 'better', 'worse',
  'strong', 'reliable', 'confident', 'current', 'one', 'time', 'give', 'show',
  'open', 'run', 'let', 'us', 'see', 'look', 'go', 'come', 'take', 'bring',
  // Orphaned letters left by an unexpanded contraction. `d`, `m` and `t` are
  // deliberately NOT here: single letters are real company-name fragments, and
  // dropping "t" turned "L and T" into "l and", which resolves to nothing.
  's', 're', 've', 'll',
  // Modifiers that qualify an outcome rather than naming a company. Without
  // these, "What is the historical positive outcome probability?" offers
  // "historical" to the resolver, because the phrase that matched consumed
  // "what is the" and "probability" but left the adjective behind.
  'historical', 'recent', 'current', 'overall', 'total', 'average', 'expected',
  'estimated', 'actual', 'real', 'paper',
];

/** Devanagari ranges, so transliteration can be refused explicitly. */
const DEVANAGARI = /[\u0900-\u097F]/;

export const HINGLISH_NOTE = [
  'Hindi and Hinglish are structurally supported: every phrase lives in the',
  'tables above as data, and the matcher works on token counts, so Devanagari',
  'phrases can be added without changing parseCommand.',
  'What is NOT done is transliteration. The recogniser returns whatever script',
  'was spoken, so "Infosys" spoken in Hindi arrives in Devanagari and needs a',
  'transliteration step before it can match. Rather than ship a half-working',
  'matcher that silently resolves the wrong stock, Devanagari input is refused',
  'with a stated reason.',
].join(' ');

export function normalize(text) {
  // Deliberately does NOT touch commas. Turning them into "and" here made
  // `normalize('Analyse TCS, please.')` return 'analyse tcs and please', which
  // is wrong for a single phrase and changed a documented behaviour the voice
  // tests assert. Commas are handled at the point where a LIST is being split -
  // see `expandSeparators`.
  return String(text ?? '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s&]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Commas and semicolons become the word "and", before normalisation strips the
 * punctuation.
 *
 * Without this, "Compare Reliance, TCS and Infosys" lost its commas and reached
 * the splitter as four bare words, which then looked like one two-word company
 * called "reliance tcs" plus one called "infosys" - a silently wrong answer to a
 * request for three stocks.
 */
export function expandSeparators(text) {
  return String(text ?? '').replace(/[,;]/g, ' and ').replace(/\s+/g, ' ').trim();
}

/**
 * Text conditioning done before anything is matched: contractions expanded, then
 * separators.
 *
 * "What's the probability?" was the clearest symptom of skipping this. The
 * apostrophe is punctuation, so normalisation turned it into "what s the
 * probability" - and the orphaned "s" survived every filter and was offered to
 * the resolver as a company name.
 */
export function preprocess(text) {
  return expandSeparators(
    String(text ?? '')
      .replace(/\bwhat's\b/g, 'what is')
      .replace(/\bthat's\b/g, 'that is')
      .replace(/\bwhere's\b/g, 'where is')
      .replace(/\bhow's\b/g, 'how is')
      .replace(/\bit's\b/g, 'it is')
      .replace(/\blet's\b/g, 'let us')
      .replace(/\bdon't\b/g, 'do not')
      .replace(/\bdoesn't\b/g, 'does not'),
  );
}

/** Longest phrase match wins, so "long term" beats "long". */
export function pickLongestMatch(tokens, table) {
  let best = null;
  for (const [key, phrases] of Object.entries(table)) {
    for (const phrase of phrases) {
      const size = phrase.split(' ').length;
      const index = findPhrase(tokens, phrase);
      if (index < 0) continue;
      if (!best || size > best.tokens
          || (size === best.tokens && phrase.length > best.phrase.length)) {
        best = { key, tokens: size, index, phrase };
      }
    }
  }
  return best;
}

function findPhrase(tokens, phrase) {
  const wanted = phrase.split(' ');
  if (wanted.length > tokens.length) return -1;
  for (let i = 0; i <= tokens.length - wanted.length; i += 1) {
    let ok = true;
    for (let j = 0; j < wanted.length; j += 1) {
      if (tokens[i + j] !== wanted[j]) { ok = false; break; }
    }
    if (ok) return i;
  }
  return -1;
}

function consume(tokens, index, size) {
  const copy = tokens.slice();
  copy.splice(index, size);
  return copy;
}

/**
 * The words that might name one or more companies.
 *
 * List separators are kept until `splitSymbols` runs, so "TCS and Infosys"
 * becomes two candidates rather than one nonsense phrase.
 */
function extractCandidates(tokens, consumed) {
  const remaining = tokens.filter((_, i) => !consumed.has(i));
  const words = remaining.filter((word) => {
    if (!word) return false;
    if (NON_SYMBOL_WORDS.has(word)) return false;
    // Stopwords are dropped here too, not only in `splitSymbols`. Without this,
    // "open dashboard" left the filler word "open" behind, the router saw a
    // candidate where none should exist, and refused to treat it as navigation.
    if (STOPWORDS.includes(word)) return false;
    return true;
  });
  return words;
}

/**
 * Split candidate words on list separators.
 *
 * "tcs and infosys" -> ["tcs", "infosys"]
 * "reliance tcs and infosys" -> ["reliance tcs", "infosys"]
 *
 * The comma has already become a space by this point, which is why a bare
 * space-separated run is treated as one phrase: "reliance tcs" could be a
 * two-word company name, and guessing at a split there would be inventing a
 * symbol.
 */
export function splitSymbols(words) {
  const groups = [[]];
  for (const word of words) {
    if (LIST_SEPARATORS.has(word)) {
      if (groups[groups.length - 1].length) groups.push([]);
      continue;
    }
    groups[groups.length - 1].push(word);
  }
  return groups
    .map((group) => group.filter((w) => !STOPWORDS.includes(w)).join(' ').trim())
    .filter(Boolean);
}

/**
 * The candidate words as ONE phrase, without splitting on list separators.
 *
 * Kept separate from `splitSymbols` because splitting is wrong here: "L and T"
 * is a single company whose spoken name is three words, and treating "and" as a
 * separator would leave "l t", which resolves to nothing. Splitting belongs at
 * the point where several companies were actually named.
 */
export function extractSymbolPhrase(tokens, consumed) {
  return extractCandidates(tokens, consumed).join(' ').trim();
}

/**
 * Parse a command.
 *
 * Args:
 *   text:    what was typed or heard.
 *   context: { symbol, horizon, watchlist } - what is on screen, so a follow-up
 *            like "what about swing?" can omit the stock.
 *
 * Always returns the same keys, so no caller has to guard for undefined.
 */
export function parseCommand(text, context = {}) {
  const raw = String(text ?? '');
  const normalized = normalize(preprocess(raw));
  const tokens = normalized ? normalized.split(' ') : [];
  const consumed = new Set();

  const result = {
    text: raw,
    normalized,
    intent: 'unknown',
    // `action` is the name the voice layer already used. Kept as an alias so
    // nothing that consumed it has to change.
    action: null,
    symbols: [],
    symbolPhrase: '',
    exchange: null,
    horizon: null,
    horizonStated: false,
    isQuestion: false,
    asksAbout: null,
    available: true,
    unavailableReason: '',
    route: null,
    confidence: 'low',
    notes: [],
    hasIntent: false,
    script: DEVANAGARI.test(normalized) ? 'devanagari' : 'latin',
  };

  if (!tokens.length) {
    result.notes.push('Nothing was entered.');
    return result;
  }

  // ---- script check, before anything is matched ---------------------------
  // Transliteration is not implemented, so a Devanagari phrase cannot reach the
  // tables reliably. It is refused with the reason rather than matched by luck:
  // a near-miss here would resolve the wrong company, which is the one failure
  // a command layer must not have.
  if (result.script === 'devanagari') {
    result.notes.push(
      'Devanagari input is not matched yet. The phrase tables are built for it, '
      + 'but transliteration is not implemented, so NEXUS will not guess. '
      + 'Romanised input such as "analyse TCS for intraday" works today.');
    return result;
  }

  // ---- horizon ------------------------------------------------------------
  const horizonHit = pickLongestMatch(tokens, HORIZON_PHRASES);
  if (horizonHit) {
    result.horizon = horizonHit.key;
    result.horizonStated = true;
    for (let i = horizonHit.index; i < horizonHit.index + horizonHit.tokens; i += 1) {
      consumed.add(i);
    }
  }

  // ---- exchange ----------------------------------------------------------
  const exchangeHit = pickLongestMatch(tokens, {
    NSE: ['nse', 'n s e', 'national stock exchange'],
    BSE: ['bse', 'b s e', 'bombay stock exchange'],
  });
  if (exchangeHit) {
    result.exchange = exchangeHit.key;
    for (let i = exchangeHit.index; i < exchangeHit.index + exchangeHit.tokens; i += 1) {
      consumed.add(i);
    }
  }

  // ---- account and watchlist come before the verbs -----------------------
  // "show my paper portfolio" contains "show", which is an analysis verb, so
  // the account phrases have to be tested first or they would be swallowed.
  const accountHit = pickLongestMatch(tokens, {
    paper_pnl: ACCOUNT.paper_pnl,
    position_count: ACCOUNT.position_count,
    trade_history: ACCOUNT.trade_history,
    balance: ACCOUNT.balance,
    paper_buy: ACCOUNT.paper_buy,
    paper_sell: ACCOUNT.paper_sell,
    portfolio: ACCOUNT.portfolio,
  });
  // The more specific watchlist intents are looked up FIRST. A single lookup over
  // all four keys let the bare word "watchlist" (which belongs to `show`) beat
  // "add", because the tie-break is on phrase length and "watchlist" is longer
  // than "add". "Add TCS to my watchlist" therefore parsed as a request to show
  // the watchlist, with "add tcs from" offered to the resolver as a company name.
  const watchHit = pickLongestMatch(tokens, {
    analyse: WATCHLIST.analyse,
    remove: WATCHLIST.remove,
    add: WATCHLIST.add,
  }) ?? pickLongestMatch(tokens, { show: WATCHLIST.show });
  const navigationHit = pickLongestMatch(tokens, NAVIGATION);

  if (accountHit) {
    return finish(result, tokens, consumed, context, () => {
      result.intent = accountHit.key;
      result.action = accountHit.key;
      for (let i = accountHit.index; i < accountHit.index + accountHit.tokens; i += 1) {
        consumed.add(i);
      }
      // paper_buy and paper_sell need a symbol to be meaningful, so they are
      // only refused once there is something to refuse it for.
      const needsSymbol = accountHit.key === 'paper_buy' || accountHit.key === 'paper_sell';
      if (needsSymbol && !extractCandidates(tokens, consumed).length
          && !context.symbol) {
        result.hasIntent = false;
        result.notes.push('NEXUS needs a stock for that, and none was spoken.');
        return;
      }
      if (UNAVAILABLE[accountHit.key]) {
        result.available = false;
        result.unavailableReason = UNAVAILABLE[accountHit.key];
      } else if (accountHit.key === 'portfolio') {
        result.route = { view: ROUTES.portfolio };
      } else {
        // Every remaining account intent lands on the paper account. The executor
        // decides what each one does - read a balance, filter the history, or open
        // a ticket - so the router stays a parser and gains no knowledge of orders.
        result.route = { view: ROUTES.paper, action: accountHit.key };
      }
      result.confidence = 'high';
      result.hasIntent = true;
    });
  }

  if (watchHit) {
    return finish(result, tokens, consumed, context, () => {
      result.intent = `watchlist_${watchHit.key}`;
      result.action = result.intent;
      for (let i = watchHit.index; i < watchHit.index + watchHit.tokens; i += 1) {
        consumed.add(i);
      }
      if (watchHit.key === 'show' || watchHit.key === 'analyse') {
        result.route = { view: ROUTES.watchlist, action: watchHit.key };
      }
      const candidates = extractCandidates(tokens, consumed);
      if ((watchHit.key === 'add' || watchHit.key === 'remove') && !candidates.length) {
        result.hasIntent = false;
        result.notes.push('NEXUS needs a stock for that, and none was spoken.');
        return;
      }
      result.confidence = 'high';
      result.hasIntent = true;
    });
  }

  // The navigation phrase is CONSUMED before the candidate check, not after.
  // Testing for a candidate first meant the navigation word itself looked like
  // a company name, so "Go to preferences" was refused for naming a stock
  // called "preferences".
  if (navigationHit) {
    const leftover = tokens.filter((word, i) => i < navigationHit.index
      || i >= navigationHit.index + navigationHit.tokens);
    const stray = leftover.filter((word) => !NON_SYMBOL_WORDS.has(word)
      && !STOPWORDS.includes(word));
    if (!stray.length && !horizonHit) {
      return finish(result, tokens, consumed, context, () => {
        result.intent = 'navigate';
        result.action = navigationHit.key;
        for (let i = navigationHit.index; i < navigationHit.index + navigationHit.tokens; i += 1) {
          consumed.add(i);
        }
        result.route = { view: ROUTES[navigationHit.key] };
        result.confidence = 'high';
        result.hasIntent = true;
        result.notes.push(
          `Opening ${navigationHit.key}. Nothing is analysed, because none was asked for.`);
      });
    }
  }

  // "explain this verdict" is tested before the question tables, because those
  // contain the bare word "verdict" and the one-token match was beating the
  // three-token phrase that actually says what was asked.
  const explainHit = pickLongestMatch(tokens, { explain: VERBS.explain });
  if (explainHit) {
    return finish(result, tokens, consumed, context, () => {
      result.intent = 'explain';
      result.action = 'explain';
      for (let i = explainHit.index; i < explainHit.index + explainHit.tokens; i += 1) {
        consumed.add(i);
      }
      // With no stock named it is a question about the current result. With one,
      // it is a request to explain that stock, which the analysis screen answers.
      if (!extractCandidates(tokens, consumed).length) {
        result.isQuestion = true;
        result.notes.push(
          'This explains the result already on screen, so NEXUS answers from the '
          + 'current reading rather than re-running anything.');
      }
      result.confidence = 'high';
      result.hasIntent = true;
    });
  }

  // ---- questions about the current result --------------------------------
  const questionHit = pickLongestMatch(tokens, QUESTIONS);
  if (questionHit) {
    return finish(result, tokens, consumed, context, () => {
      result.intent = questionHit.key;
      result.action = questionHit.key;
      result.isQuestion = ['why', 'risks', 'probability', 'evidence']
        .includes(questionHit.key);
      for (let i = questionHit.index; i < questionHit.index + questionHit.tokens; i += 1) {
        consumed.add(i);
      }
      result.notes.push(
        'This is a question about the result already on screen, so NEXUS answers it '
        + 'from the current reading rather than re-running anything.');
      result.confidence = 'high';
      // Without this, EVERY follow-up came back with `hasIntent: false` and was
      // reported as unrecognised. "Why?" parsed correctly, produced the right
      // intent and the right target, and was then thrown away.
      result.hasIntent = true;
    });
  }

  // ---- verbs -------------------------------------------------------------
  const compareHit = pickLongestMatch(tokens, { compare: VERBS.compare });
  const verbHit = pickLongestMatch(tokens, {
    backtest: VERBS.backtest,
    setup: VERBS.setup,
    explain: VERBS.explain,
    analysis: VERBS.analysis,
  });

  const hit = compareHit || verbHit;
  if (!hit) {
    // Two or more names and no verb is still a comparison. "TCS versus Infosys"
    // has no action word at all, and answering "unrecognised" to it would be
    // technically defensible and practically useless.
    const bare = splitSymbols(extractCandidates(tokens, consumed));
    if (bare.length > 1) {
      return finish(result, tokens, consumed, context, () => {
        result.intent = 'compare';
        result.action = 'compare';
        result.notes.push(
          `${bare.length} stocks were named with no action word, so NEXUS treats it `
          + 'as a comparison.');
      });
    }
    result.notes.push(
      'NEXUS did not recognise an action in that. Try "analyse TCS for intraday", '
      + '"backtest Reliance for swing", "show my watchlist" or "what are the risks".');
    return result;
  }

  return finish(result, tokens, consumed, context, () => {
    result.intent = hit.key;
    result.action = hit.key;
    for (let i = hit.index; i < hit.index + hit.tokens; i += 1) {
      consumed.add(i);
    }

    // "explain this verdict" with nothing else is a question about the current
    // result, not a request to analyse anything.
    if (hit.key === 'explain' && !result.symbols.length) {
      result.intent = 'explain';
      result.isQuestion = true;
    }

    result.confidence = 'high';
    result.hasIntent = true;
  });
}

/**
 * Shared tail for every branch: work out the symbol candidates, decide the
 * route, and apply context.
 *
 * Split out because each branch above has already established WHICH intent and
 * consumed its own words; the remaining decisions are identical whatever the
 * intent was.
 */
function finish(result, tokens, consumed, context, mutate) {
  mutate();

  // Candidates are computed after the intent's own words are consumed, so a
  // stock name is never mistaken for a verb. Questions are included, because
  // "give me the risks for TCS" names a stock and that name is the one being
  // asked about - dropping it would silently answer about whatever happened to
  // be on screen.
  if (result.intent !== 'navigate') {
    result.symbols = splitSymbols(extractCandidates(tokens, consumed));
  }
  result.symbolPhrase = result.symbols[0] ?? '';

  // ---- context ------------------------------------------------------------
  // Only stock-requiring intents inherit the symbol on screen. Letting every
  // intent do it meant "show my portfolio" and "show my watchlist" came back
  // carrying TCS as a symbol, which is nonsense and would have been offered to
  // the resolver.
  const needsStock = ['analysis', 'backtest', 'setup', 'compare'].includes(result.intent);
  if (needsStock && !result.symbols.length && context.symbol) {
    result.notes.push(
      `No company was named, so ${context.symbol} from the current screen is reused.`);
    result.symbols = [context.symbol];
    result.symbolPhrase = context.symbol;
  }
  if (!result.horizonStated && context.horizon && needsStock) {
    result.horizon = context.horizon;
    result.notes.push(`No horizon was spoken, so ${context.horizon} is kept.`);
  } else if (!result.horizonStated && context.horizon && result.isQuestion) {
    // Questions carry the horizon so the spoken answer can name it, but they do
    // not take one as input - nothing is re-run against it.
    result.horizon = context.horizon;
  }
  // Anything else keeps a null horizon on purpose. "Show my portfolio" and
  // "open settings" have no horizon, and borrowing the current screen's made the
  // router report a horizon for commands that have none.

  // ---- multiple symbols, with no explicit compare verb -------------------
  // Run both rather than silently dropping the second. Two names plus a verb
  // reads as a comparison far more often than it reads as a mistake.
  if (result.symbols.length > 1 && result.intent !== 'compare'
      && needsStock) {
    result.notes.push(
      `${result.symbols.length} stocks were named, so NEXUS compares them rather `
      + 'than choosing one and dropping the other.');
    result.intent = 'compare';
    result.action = 'compare';
  }

  // ---- route --------------------------------------------------------------
  if (needsStock && !result.symbols.length) {
    result.hasIntent = false;
    result.notes.push(
      'NEXUS needs a stock for that, and none was named. Ask for one first, for '
      + 'example: analyse TCS stock for intraday.');
  } else if (needsStock) {
    result.route = {
      view: ROUTES[result.intent],
      symbols: [...result.symbols],
      symbol: result.symbols[0],
      horizon: result.horizon ?? context.horizon ?? 'swing',
    };
  }

  if (result.isQuestion) {
    result.asksAbout = result.symbols[0] || context.symbol || null;
    if (!result.asksAbout) {
      result.hasIntent = false;
      result.notes.push(
        'NEXUS can answer that about a stock on screen, but no stock is open yet. '
        + 'Ask for one first, for example: analyse TCS stock for intraday.');
    }
  }

  // ---- refusals -----------------------------------------------------------
  if (!result.available) {
    result.hasIntent = true;
    result.route = null;
  }

  if (result.intent === 'unknown') result.hasIntent = false;

  return result;
}

/**
 * A sentence describing what was understood, for the UI's
 * "NEXUS / [Command understood]" header.
 */
export function describeCommand(parsed, resolvedSymbols = []) {
  if (!parsed) return '';
  const names = resolvedSymbols.length
    ? resolvedSymbols.join(', ')
    : parsed.symbols.length
      ? parsed.symbols.map((s) => `"${s}"`).join(' and ')
      : '';

  if (parsed.isQuestion) return `question about ${parsed.asksAbout ?? 'the current result'}`;
  if (!parsed.available) return `${intentLabel(parsed.intent)} — not available`;
  if (parsed.route?.view && !names) return `open ${parsed.route.view}`;
  if (names) return `${intentLabel(parsed.intent)} ${names}${parsed.horizon ? ` for ${parsed.horizon.replace('_', ' ')}` : ''}`;
  return intentLabel(parsed.intent);
}

/** Plain-English name for an intent, used in the header and in the spoken reply. */
export function intentLabel(intent) {
  const labels = {
    analysis: 'Analyse',
    backtest: 'Backtest',
    setup: 'Trade setup',
    compare: 'Compare',
    explain: 'Explain',
    why: 'Why',
    risks: 'Risks',
    probability: 'Probability',
    evidence: 'Evidence',
    navigate: 'Open',
    watchlist_add: 'Add to watchlist',
    watchlist_remove: 'Remove from watchlist',
    watchlist_show: 'Show watchlist',
    watchlist_analyse: 'Analyse watchlist',
    portfolio: 'Portfolio',
    paper_pnl: 'Paper P/L',
    balance: 'Virtual balance',
    trade_history: 'Trade history',
    paper_buy: 'Paper buy',
    paper_sell: 'Paper sell',
    unknown: 'Unrecognised',
  };
  return labels[intent] ?? intent;
}

export {
  HORIZON_PHRASES,
  NAVIGATION,
  QUESTIONS,
  ROUTES as VIEW_ROUTES,
  UNAVAILABLE,
  VERBS,
  WATCHLIST,
  ACCOUNT,
  STOPWORDS,
  NON_SYMBOL_WORDS,
};