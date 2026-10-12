/**
 * NEXUS VOICE - SPEECH SYNTHESIS
 * ==============================
 *
 * A wrapper around SpeechSynthesis with the two things that matter for a
 * research tool: it can always be stopped, and it never speaks when there is
 * nothing measured to speak about.
 *
 * NO SPEECH IS AN ERROR, NOT A FALLBACK
 * --------------------------------------
 * `speak('')` returns false and says nothing. There is no "sorry, I could not
 * find that" canned line and no default summary, because both would be NEXUS
 * saying something it did not measure. A refusal reaches the user as text on
 * screen, which is already there.
 *
 * STOPPING IS FIRST CLASS
 * -----------------------
 * Browsers keep a queue, so `cancel()` alone is not enough - it stops the current
 * utterance but a queued one can start. `stop()` clears the queue, cancels, and
 * fires the end callback exactly once so a panel never shows "speaking" for a
 * voice that has already been cut off. Chrome has also been observed to leave
 * `speaking` true after `cancel()`, so the state is tracked here rather than read
 * from the unreliable `speaking` property.
 *
 * VOICE SELECTION IS BEST EFFORT
 * ------------------------------
 * An Indian English voice is preferred, then any English one, then whatever the
 * browser has. If there is no English voice at all, the utterance still runs and
 * the browser picks - refusing to speak because the voice list looked unfamiliar
 * would be worse than an accent.
 */

/** Preferred voices, most wanted first. Matched on language, then on name. */
const VOICE_PREFERENCE = [
  { lang: 'en-IN', name: null },
  { lang: 'en-IN', name: /google|microsoft|aria|ravi|neerja/i },
  { lang: 'en-GB', name: null },
  { lang: 'en-US', name: null },
  { lang: 'en', name: null },
];

export function createSpeaker(options = {}) {
  const {
    scope,
    rate = 1.0,
    pitch = 1.0,
    volume = 1.0,
    lang = 'en-IN',
    onState = () => {},
  } = options;

  const target = scope ?? (typeof window !== 'undefined' ? window : undefined);
  const synth = target?.speechSynthesis ?? null;

  if (!synth || typeof target.SpeechSynthesisUtterance !== 'function') {
    const detail = {
      state: 'unsupported',
      reason: 'no_synthesis',
      message: 'This browser cannot speak.',
      hint: 'Every result is shown on screen. Nothing about NEXUS depends on '
          + 'hearing it.',
    };
    onState('unsupported', detail);
    return {
      supported: false,
      speak: () => false,
      stop: () => false,
      get speaking() { return false; },
      describe: () => detail,
    };
  }

  let speaking = false;
  let ended = false;

  function chooseVoice() {
    const voices = typeof synth.getVoices === 'function' ? synth.getVoices() : [];
    if (!voices || !voices.length) return null;
    for (const wanted of VOICE_PREFERENCE) {
      const match = voices.find((voice) => {
        const voiceLang = String(voice.lang || '').toLowerCase();
        const wantedLang = wanted.lang.toLowerCase();
        const langOk = voiceLang === wantedLang
          || voiceLang.startsWith(`${wantedLang}-`)
          || (wantedLang === 'en' && voiceLang.startsWith('en'));
        if (!langOk) return false;
        return !wanted.name || wanted.name.test(String(voice.name || ''));
      });
      if (match) return match;
    }
    return null;
  }

  /**
   * Speak `text`.
   *
   * Returns false when nothing was spoken, which is the case for an empty
   * string and for a payload that produced no sentence. The caller should treat
   * false as "stay quiet", never as "say something instead".
   */
  function speak(text, handlers = {}) {
    const phrase = String(text ?? '').trim();
    if (!phrase) return false;

    stop();

    const utterance = new target.SpeechSynthesisUtterance(phrase);
    utterance.rate = rate;
    utterance.pitch = pitch;
    utterance.volume = volume;
    utterance.lang = lang;

    const voice = chooseVoice();
    if (voice) utterance.voice = voice;

    ended = false;
    speaking = true;

    const finish = (event) => {
      if (ended) return;   // onend and onerror can both fire
      ended = true;
      speaking = false;
      onState('idle', { event, phrase });
      handlers.onEnd?.({ phrase, event: event?.type ?? null });
    };

    utterance.onstart = () => {
      speaking = true;
      onState('speaking', { phrase });
      handlers.onStart?.({ phrase });
    };
    utterance.onend = (event) => finish(event);
    utterance.onerror = (event) => {
      // A cancelled utterance fires `error` with `interrupted` or `canceled`.
      // That is the expected result of pressing Stop, not a fault, so it must
      // not be shown as one.
      const reason = String(event?.error ?? '');
      if (reason === 'canceled' || reason === 'interrupted') {
        finish(event);
        return;
      }
      finish(event);
      onState('error', {
        reason,
        message: 'This browser could not speak the result.',
        hint: 'The result is on screen.',
      });
      handlers.onError?.({ reason, phrase });
    };

    try {
      synth.speak(utterance);
      return true;
    } catch (err) {
      speaking = false;
      ended = true;
      onState('error', {
        reason: String(err?.name ?? 'speak_failed'),
        message: 'Speech output failed.',
        hint: 'The result is on screen.',
      });
      return false;
    }
  }

  /**
   * Stop immediately and clear anything queued.
   *
   * Safe to call when nothing is speaking - the panel's Stop control is always
   * rendered, so this runs often in the idle state.
   */
  function stop() {
    const wasSpeaking = speaking;
    try {
      synth.cancel();
    } catch { /* nothing queued */ }
    speaking = false;
    ended = true;
    if (wasSpeaking) onState('idle', { because: 'stopped' });
    return wasSpeaking;
  }

  return {
    supported: true,
    speak,
    stop,
    get speaking() { return speaking; },
    describe: () => ({ state: speaking ? 'speaking' : 'idle' }),
  };
}

export { VOICE_PREFERENCE };