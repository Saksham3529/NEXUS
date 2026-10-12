/**
 * NEXUS VOICE - INTENT
 * ====================
 *
 * This module is now a thin re-export. The intent logic lives in
 * `command/router.js`, which BOTH the microphone and the command bar call.
 *
 * WHY IT WAS MOVED
 * ----------------
 * Two parsers would have been two things to keep in step. The command bar would
 * have understood "backtest TCS for swing" while the microphone understood
 * "analyse TCS for intraday", both correctly and inconsistently - and the user
 * would have been told NEXUS was one assistant while behaving as two. One
 * router, one set of phrase tables, one behaviour.
 *
 * Everything here is kept as a named re-export so nothing that already imported
 * from here has to change. The voice panel, `check_voice.mjs` and
 * `verify_voice_verdict.mjs` all keep working untouched.
 *
 * WHAT IT STILL DOES NOT DO
 * -------------------------
 * It does not resolve symbols. The router extracts a candidate phrase and the
 * caller resolves it against the shipped universe on the server. A symbol table
 * here would be a second source of truth, and a wrong ticker means the user
 * silently gets a different company's numbers.
 *
 * See `command/router.js` for the full rationale, the phrase tables, and the
 * Hinglish note.
 */

export {
  HINGLISH_NOTE,
  HORIZON_PHRASES,
  STOPWORDS,
  UNAVAILABLE,
  VERBS,
  WATCHLIST,
  extractSymbolPhrase,
  intentLabel,
  normalize,
  parseCommand,
  pickLongestMatch,
  splitSymbols,
} from '../command/router.js';

/**
 * The voice layer's own name for the router's `parseCommand`.
 *
 * Identical behaviour - it is the same function, not a wrapper - so a transcript
 * that the command bar understands is understood by the microphone, and
 * vice versa.
 */
export { parseCommand as parseIntent } from '../command/router.js';