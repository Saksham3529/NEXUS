/**
 * NEXUS VOICE - SPEECH RECOGNITION
 * ================================
 *
 * A small state machine around the browser's SpeechRecognition, with the three
 * things the raw API does not give you and a voice interface needs anyway.
 *
 * 1. ONE RESULT, ONE ANALYSIS
 *    SpeechRecognition emits `final` results repeatedly: once when it first
 *    thinks it has heard a complete phrase, again if it revises, and again when
 *    it settles. Left alone, that runs the same analysis two or three times and
 *    the screen visibly reloads between each. `_settled` latches on the first
 *    final result so `submit()` can only ever fire once per listening session,
 *    and a revision that arrives within `dedupeWindowMs` is recorded as a note
 *    rather than acted on.
 *
 * 2. STATES A PERSON CAN READ
 *    idle, listening, processing, speaking, error, unsupported. The panel renders
 *    from this and nothing else, so the label on screen cannot disagree with
 *    what the object thinks it is doing.
 *
 * 3. A CLEAN FALLBACK
 *    No SpeechRecognition is `unsupported`, permanently and without throwing. The
 *    caller keeps the text field working, which is the entire requirement here -
 *    voice is an addition to NEXUS, never a replacement for typing.
 *
 * PERMISSION
 *    `onerror` receives `not-allowed` when the microphone is blocked, and
 *    `permission_denied` is surfaced as its own state so the panel can say what
 *    to do about it rather than showing a generic failure. Detection is kept
 *    deliberately loose because browsers disagree on the exact code they pass
 *    (`not-allowed` in Chrome, `permission-denied` in WebKit).
 */

import { parseIntent } from './intent.js';

/** The states the panel knows how to draw. */
export const STATE = {
  IDLE: 'idle',
  LISTENING: 'listening',
  PROCESSING: 'processing',
  SPEAKING: 'speaking',
  ERROR: 'error',
  UNSUPPORTED: 'unsupported',
};

/** Codes browsers use for a blocked microphone. */
const DENIED_CODES = new Set(['not-allowed', 'permission-denied', 'permission_denied']);

/**
 * True when a failure means "the microphone was blocked".
 *
 * The argument is the whole error EVENT, not just its code, and that matters.
 * Chrome hands `SpeechRecognitionErrorEvent` objects whose `error` is the string
 * `"not-allowed"` and which have **no `name` at all**, so a check that only looks
 * at `.name` misses the single most common denial there is. Every field is
 * therefore inspected: the event itself, `.error`, `.name` and `.message`.
 * Matching on the literal `not-allowed` also matters, because a naive
 * `name.includes('notallowed')` never matches it - the hyphen is in the middle.
 */
export function isPermissionDenied(error) {
  if (!error) return false;

  const candidates = [
    typeof error === 'string' ? error : null,
    error.error,
    error.name,
    error.message,
  ].filter((v) => typeof v === 'string' && v.length);

  for (const raw of candidates) {
    const value = raw.toLowerCase();
    if (DENIED_CODES.has(value)) return true;
    // Strip separators before the substring tests, so "NotAllowedError",
    // "not_allowed" and "not-allowed" are all caught by one rule.
    const tight = value.replace(/[-_\s]/g, '');
    if (tight.includes('notallowed')) return true;
    if (tight.includes('permissiondenied')) return true;
    if (tight.includes('permission') && value.includes('denied')) return true;
  }
  return false;
}

/** Human wording for each failure the recogniser can report. */
export function describeError(error) {
  if (isPermissionDenied(error)) {
    return {
      state: STATE.ERROR,
      reason: 'microphone_denied',
      message: 'Microphone access was blocked.',
      hint: 'NEXUS cannot listen without it. Allow the microphone in your browser\'s '
          + 'site settings for 127.0.0.1, then press the microphone button again. '
          + 'You can still type the symbol and horizon as normal.',
    };
  }
  const name = String(error?.name || 'error');
  if (name === 'no-speech') {
    return {
      state: STATE.IDLE,
      reason: 'no_speech',
      message: 'Nothing was heard.',
      hint: 'NEXUS was listening but heard no speech. Try again, or type the request.',
    };
  }
  if (name === 'audio-capture') {
    return {
      state: STATE.ERROR,
      reason: 'no_microphone',
      message: 'No microphone was found.',
      hint: 'This machine has no input device NEXUS can use. Typing works normally.',
    };
  }
  if (name === 'network') {
    return {
      state: STATE.ERROR,
      reason: 'recogniser_network',
      message: 'Speech recognition needs a network connection.',
      hint: 'The browser\'s recogniser sends audio to its own service. '
          + 'Typing works offline; voice does not.',
    };
  }
  return {
    state: STATE.ERROR,
    reason: 'unrecognised',
    message: `Speech recognition failed (${name}).`,
    hint: 'Typing the symbol and horizon works normally.',
  };
}

/**
 * Pick the constructor to use.
 *
 * `webkitSpeechRecognition` is checked first because it is what Chrome and Edge
 * ship, and both expose the unprefixed name too. Exported separately so a test
 * can assert the unsupported path without needing a browser that lacks it.
 */
export function pickRecognitionConstructor(scope) {
  const target = scope ?? (typeof window !== 'undefined' ? window : undefined);
  if (!target) return null;
  return target.SpeechRecognition || target.webkitSpeechRecognition || null;
}

/**
 * Create a recogniser controller.
 *
 * Args:
 *   scope:     the global to read SpeechRecognition from. Injectable so the
 *              unsupported and granted paths are both testable in Node.
 *   onState:   called with (state, detail) on every transition.
 *   onResult:  called with ({ transcript, final, intent, deduped }) for every
 *              result event, including the ones that were suppressed as
 *              duplicates - suppressing silently would make a stuck mic
 *              impossible to diagnose.
 */
export function createRecognizer(options = {}) {
  const {
    scope,
    lang = 'en-IN',
    continuous = false,
    interimResults = true,
    maxAlternatives = 3,
    dedupeWindowMs = 1500,
    onState = () => {},
    onResult = () => {},
  } = options;

  const Recognition = pickRecognitionConstructor(scope);

  if (!Recognition) {
    // Permanent, and reported once. Not an error the user has to act on, because
    // typing still works - that is the whole point of this branch.
    const state = {
      supported: false,
      state: STATE.UNSUPPORTED,
      reason: 'unsupported',
      message: 'This browser has no speech recognition.',
      hint: 'NEXUS works exactly as before - type the symbol and horizon, or use '
          + 'the search box. Voice needs Chrome, Edge or Safari.',
    };
    onState(state.state, state);
    return {
      supported: false,
      get state() { return STATE.UNSUPPORTED; },
      start: () => false,
      stop: () => false,
      abort: () => false,
      submit: () => null,
      destroy: () => {},
      describe: () => state,
    };
  }

  let recognition = null;
  let current = STATE.IDLE;
  let lastDetail = null;
  let lastSubmitted = null;
  let settled = false;
  let interim = '';
  let destroyed = false;

  function transition(next, detail = null) {
    current = next;
    lastDetail = detail;
    onState(next, detail);
  }

  function build() {
    const instance = new Recognition();
    instance.lang = lang;
    instance.continuous = continuous;
    instance.interimResults = interimResults;
    instance.maxAlternatives = maxAlternatives;

    instance.onstart = () => {
      settled = false;
      interim = '';
      lastSubmitted = null;
      transition(STATE.LISTENING, { since: 'onstart' });
    };

    instance.onresult = (event) => {
      if (destroyed) return;
      const results = event.results ?? [];
      let finalText = '';
      let isFinal = false;

      for (let i = event.resultIndex; i < results.length; i += 1) {
        const result = results[i];
        const text = result[0]?.transcript ?? '';
        if (result.isFinal) {
          finalText += text;
          isFinal = true;
        } else {
          interim += text;
        }
      }

      // Interim text is reported so the panel can show "Listening..." with a live
      // caption, but it never carries an intent - acting on a half-heard phrase is
      // how a voice UI analyses the wrong thing.
      if (!isFinal && interim) {
        onResult({ transcript: interim.trim(), final: false, intent: null, deduped: false });
        return;
      }

      const transcript = (finalText || interim).trim();
      if (!transcript) return;

      // --- the duplicate guard ---------------------------------------------
      const now = Date.now();
      const sameAsLast = lastSubmitted && lastSubmitted.text === transcript
        && (now - lastSubmitted.at) < dedupeWindowMs;

      if (settled || sameAsLast) {
        onResult({
          transcript,
          final: true,
          intent: null,
          deduped: true,
          note: settled
            ? 'A further final result arrived after the first. NEXUS keeps the first '
              + 'one so the analysis is not run twice.'
            : 'The recogniser repeated the same phrase. Ignored.',
        });
        return;
      }

      settled = true;
      lastSubmitted = { text: transcript, at: now };
      transition(STATE.PROCESSING, { transcript });

      onResult({
        transcript,
        final: true,
        intent: parseIntent(transcript, options.context ?? {}),
        deduped: false,
      });
    };

    instance.onerror = (event) => {
      if (destroyed) return;
      const described = describeError(event);
      transition(described.state, described);
    };

    instance.onend = () => {
      if (destroyed) return;
      // `onend` fires after every final result, including the ones already
      // handled. Only fall back to idle when nothing was submitted, so the panel
      // does not flash "idle" over a result that is still being processed.
      if (current === STATE.LISTENING) transition(STATE.IDLE, { since: 'onend' });
    };

    return instance;
  }

  return {
    supported: true,
    get state() { return current; },
    get transcript() { return lastSubmitted?.text ?? interim.trim(); },
    get settled() { return settled; },
    detail: () => lastDetail,

    start() {
      if (destroyed) return false;
      try {
        recognition = recognition ?? build();
        recognition.start();
        return true;
      } catch (err) {
        // `start()` throws InvalidStateError when a session is already running,
        // which happens if the button is double-clicked before the first session
        // has reported onstart. That is a no-op, not a failure.
        const name = String(err?.name ?? '');
        if (name.includes('InvalidState')) return false;
        transition(STATE.ERROR, describeError(err));
        return false;
      }
    },

    stop() {
      if (!recognition) return false;
      try { recognition.stop(); } catch { /* already stopped */ }
      return true;
    },

    abort() {
      if (!recognition) return false;
      try { recognition.abort(); } catch { /* already stopped */ }
      if (current === STATE.LISTENING) transition(STATE.IDLE, { since: 'abort' });
      return true;
    },

    /**
     * Deliberately NOT callable from `onresult`.
     *
     * The result handler passes the intent upwards; the panel decides when to run
     * it. This exists so a caller holding a hand-edited transcript can ask for
     * the intent of that text instead.
     */
    submit(text) {
      const phrase = String(text ?? this.transcript).trim();
      if (!phrase) return null;
      return parseIntent(phrase, options.context ?? {});
    },

    destroy() {
      destroyed = true;
      if (recognition) {
        recognition.onstart = null;
        recognition.onresult = null;
        recognition.onerror = null;
        recognition.onend = null;
        try { recognition.abort(); } catch { /* already stopped */ }
      }
      recognition = null;
    },
  };
}

export { DENIED_CODES };