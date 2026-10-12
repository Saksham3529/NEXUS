/**
 * NEXUS VOICE PANEL
 * =================
 *
 * The microphone control, the transcript, and the states around them.
 *
 * DESIGN CONSTRAINT: VOICE IS AN ADDITION, NEVER A GATE
 * ------------------------------------------------------
 * If recognition is unavailable or the microphone is blocked, this panel renders
 * an explanation and the screen keeps working exactly as it did before. Every
 * capability it adds is reachable by keyboard and mouse too. A research tool that
 * could only be driven by talking would be a worse tool on a laptop without a
 * microphone, which is most laptops.
 *
 * THE TRANSCRIPT IS EDITABLE BEFORE IT RUNS
 * -----------------------------------------
 * Speech recognition gets it wrong, and "Analyse TCS intraday" misheard as
 * "Analyse TCX intraday" should be correctable in one keystroke rather than by
 * speaking again. The transcript is a real text input, pre-filled with what was
 * heard, and it is what the Run button acts on - not the raw recogniser event.
 * That also means the intent layer is exercised identically whether the phrase
 * was spoken or typed.
 *
 * DUPLICATE PROTECTION HAS TWO LAYERS
 * -----------------------------------
 * The recogniser suppresses repeated final results (`voice/speech.js`), and this
 * panel refuses to run while a request is already in flight or already completed
 * for the same text. Two layers, because a double-run is visible and expensive -
 * it reloads the screen and re-fetches - and one layer has been observed to be
 * insufficient in browsers that emit `onend` before `onresult`.
 *
 * SPOKEN AND DISPLAYED FIGURES ARE THE SAME ONES
 * ----------------------------------------------
 * The sentence is composed by `voice/compose.js` from the verdict payload the
 * card was rendered from, in this file, one line after the card. There is no
 * second read of the numbers anywhere in the voice path.
 */

import { api } from '../api.js';
import { esc } from './charts.js';
import { badge } from './ui.js';
import { createRecognizer, STATE } from '../voice/speech.js';
import { createSpeaker } from '../voice/speak.js';
import { composeSpokenSummary, composeAssessmentSpeech } from '../voice/compose.js';
import { parseIntent } from '../voice/intent.js';

/** Survives a re-render, so the transcript is not lost when the view rebuilds. */
const session = {
  transcript: '',
  resolved: null,
  intent: null,
  note: '',
  state: STATE.IDLE,
  detail: null,
  busy: false,
  lastRunKey: '',
};

let recognizer = null;
let speaker = null;

const STATE_LABEL = {
  [STATE.IDLE]: 'Idle',
  [STATE.LISTENING]: 'Listening…',
  [STATE.PROCESSING]: 'Processing…',
  [STATE.SPEAKING]: 'Speaking…',
  [STATE.ERROR]: 'Error',
  [STATE.UNSUPPORTED]: 'Voice unavailable',
};

const STATE_TONE = {
  [STATE.IDLE]: 'muted',
  [STATE.LISTENING]: 'accent',
  [STATE.PROCESSING]: 'warn',
  [STATE.SPEAKING]: 'bull',
  [STATE.ERROR]: 'bear',
  [STATE.UNSUPPORTED]: 'flat',
};

/** The panel's markup. Pure, so it can be asserted on without a browser. */
export function voicePanelHtml() {
  const label = STATE_LABEL[session.state] ?? 'Idle';
  const tone = STATE_TONE[session.state] ?? 'muted';
  const detail = session.detail ?? {};

  const resolution = session.resolved
    ? `<p class="voice__resolved">Heard as <strong>${esc(session.resolved.ticker)}</strong>${
      session.intent?.horizon ? ` · ${esc(String(session.intent.horizon).replace('_', ' '))}` : ''}</p>`
    : (session.transcript
      ? `<p class="voice__resolved">Not yet matched to a stock NEXUS supports.</p>`
      : '');

  const message = session.state === STATE.ERROR || session.state === STATE.UNSUPPORTED
    ? `<p class="voice__hint">${esc(detail.message ?? '')}${
      detail.hint ? ` ${esc(detail.hint)}` : ''}</p>`
    : (session.state === STATE.LISTENING
      ? '<p class="voice__hint">Say a request, for example: “Analyse TCS stock for intraday”.</p>'
      : '');

  const unsupported = session.state === STATE.UNSUPPORTED;

  return `
    <div class="voice" data-voice-panel>
      <div class="voice__row">
        <button class="btn btn--voice" data-voice-mic
                aria-pressed="${session.state === STATE.LISTENING ? 'true' : 'false'}"
                ${unsupported ? 'disabled title="This browser has no speech recognition"' : ''}>
          <span class="voice__mic" aria-hidden="true"></span>
          ${session.state === STATE.LISTENING ? 'Stop listening' : 'Voice'}
        </button>
        ${badge(label, tone)}
        <button class="btn btn--ghost btn--sm" data-voice-stop-speak
                ${session.state === STATE.SPEAKING ? '' : 'hidden'}>Stop speaking</button>
        <div class="voice__spacer"></div>
        ${unsupported
    ? '<span class="voice__hint">Type the symbol and horizon as normal.</span>'
    : ''}
      </div>

      ${message ? `<div class="voice__message">${message}</div>` : ''}

      ${session.note ? `<p class="voice__note">${esc(session.note)}</p>` : ''}

      <div class="voice__row">
        <input class="input voice__transcript" data-voice-transcript
               value="${esc(session.transcript)}"
               placeholder="Speak, or type a request: analyse TCS stock for intraday"
               spellcheck="false" autocomplete="off"
               aria-label="Recognised request, editable">
        <button class="btn btn--primary btn--sm" data-voice-run
                ${session.busy || !session.transcript ? 'disabled' : ''}>
          ${session.busy ? 'Running…' : 'Run'}
        </button>
      </div>

      ${resolution}
    </div>`;
}

/**
 * Wire the panel into a freshly rendered tree.
 *
 * Called after every `render()` because the analysis view replaces its own HTML.
 * The recogniser is created once and reused; recreating it on each render would
 * drop an in-progress listening session every time the screen updated.
 *
 * Args:
 *   root:      the mount node to write the panel into.
 *   context:   { symbol, horizon } - what is on screen, for follow-ups.
 *   navigate:  ({ symbol, horizon }) => void - the existing view navigation.
 *   onResult:  (verdictPayload) => void - called with the verdict so the caller
 *              can speak it and re-render the card.
 */
export async function wireVoicePanel(root, context, handlers = {}) {
  const { navigate, onResult } = handlers;
  const panel = root.querySelector('[data-voice-panel]');
  if (!panel) return;

  // --- ensure the engines exist ------------------------------------------
  if (!speaker) {
    speaker = createSpeaker({
      onState: (state) => {
        if (state === 'speaking') setState(STATE.SPEAKING);
        else if (session.state === STATE.SPEAKING) setState(STATE.IDLE);
      },
    });
  }

  if (!recognizer) {
    recognizer = createRecognizer({
      get context() { return context; },
      onState: (state, detail) => {
        session.state = state;
        session.detail = detail;
        refresh(panel, root, context, handlers);
      },
      onResult: (result) => {
        if (result.deduped) {
          session.note = result.note ?? '';
          refresh(panel, root, context, handlers);
          return;
        }
        session.transcript = result.transcript;
        session.note = '';
        session.resolved = null;
        refresh(panel, root, context, handlers);
        // A high-confidence, fully-resolved request runs on its own. A partial
        // one waits for the user to confirm, because a wrong ticker silently
        // analysed is the worst outcome this feature has.
        void resolveAndMaybeRun(panel, root, context, handlers, result.intent);
      },
    });
  }

  // --- controls -----------------------------------------------------------
  panel.querySelector('[data-voice-mic]')?.addEventListener('click', () => {
    if (recognizer.state === STATE.LISTENING) {
      recognizer.stop();
      return;
    }
    session.note = '';
    session.resolved = null;
    recognizer.start();
  });

  panel.querySelector('[data-voice-stop-speak]')?.addEventListener('click', () => {
    speaker?.stop();
    if (session.state === STATE.SPEAKING) setState(STATE.IDLE);
    refresh(panel, root, context, handlers);
  });

  const input = panel.querySelector('[data-voice-transcript]');
  input?.addEventListener('input', (event) => {
    session.transcript = event.target.value;
    // Editing invalidates any resolution: the text the user changed is not the
    // text that was resolved.
    session.resolved = null;
    session.intent = null;
    const run = panel.querySelector('[data-voice-run]');
    if (run) run.disabled = !session.transcript.trim() || session.busy;
  });

  input?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      void resolveAndMaybeRun(panel, root, context, handlers, null, true);
    }
  });

  panel.querySelector('[data-voice-run]')?.addEventListener('click', () => {
    void resolveAndMaybeRun(panel, root, context, handlers, null, true);
  });
}

/**
 * Resolve the transcript to a ticker, then run the request.
 *
 * The server does the resolution. If it declines, the refusal is shown and
 * nothing runs - NEXUS does not pick a nearby ticker to be helpful.
 */
async function resolveAndMaybeRun(panel, root, context, handlers, intent, force = false) {
  const text = String(session.transcript ?? '').trim();
  if (!text || session.busy) return;

  const parsed = intent ?? parseIntent(text, context);

  // --- a question about the result already on screen --------------------
  // Answered from the current payload. Re-running a full analysis to answer
  // "why?" would be wasteful and would visibly reload the screen for what is
  // only a question about text that is already there.
  if (parsed.isQuestion) {
    const answer = answerQuestion(parsed, handlers.currentAssessment);
    if (!answer) {
      session.note = 'NEXUS has no current assessment to answer that from yet.';
      refresh(panel, root, context, handlers);
      return;
    }
    session.note = '';
    session.resolved = null;
    refresh(panel, root, context, handlers);
    speaker?.speak?.(answer);
    return;
  }

  const runKey = `${text.toLowerCase()}|${context.symbol}|${parsed.horizon ?? ''}`;
  if (!force && session.lastRunKey === runKey) return;

  if (!parsed.hasIntent) {
    session.note = parsed.notes.at(-1)
      ?? 'NEXUS did not hear a stock or a horizon in that.';
    refresh(panel, root, context, handlers);
    return;
  }

  let ticker = context.symbol;
  let exchange = parsed.exchange ?? undefined;

  if (parsed.symbolPhrase) {
    const resolution = await api.resolve(parsed.symbolPhrase);
    if (!resolution.ok || !resolution.data?.resolved) {
      session.note = resolution.data?.reason
        ?? resolution.message
        ?? 'That does not match a stock NEXUS supports.';
      session.resolved = null;
      refresh(panel, root, context, handlers);
      return;
    }
    ticker = resolution.data.ticker;
    exchange = resolution.data.exchange ?? exchange;
    session.resolved = resolution.data;
  } else if (!context.symbol) {
    session.note = 'No stock is on screen and none was spoken, so there is nothing to analyse.';
    refresh(panel, root, context, handlers);
    return;
  }

  session.intent = parsed;
  session.lastRunKey = runKey;
  session.busy = true;
  session.note = '';
  session.state = STATE.PROCESSING;
  refresh(panel, root, context, handlers);

  // --- into the EXISTING analysis pipeline -------------------------------
  // `navigate` is the view's own router: the same one a typed symbol uses. Voice
  // adds no second analysis path, it only supplies the two inputs.
  handlers.navigate?.({ symbol: ticker, exchange, horizon: parsed.horizon ?? context.horizon });
  session.busy = false;
  refresh(panel, root, context, handlers);
}

/**
 * Answer a `why` or `risks` question from the assessment already on screen.
 *
 * Reads only the payload the card was rendered from, so the spoken answer quotes
 * the same factors and numbers the reader can see. Returns '' when there is
 * nothing to answer from, and the caller then says so rather than speaking a
 * canned reply.
 */
function answerQuestion(intent, assessment) {
  if (!assessment || assessment.ok === false) return '';

  if (intent.action === 'why') {
    const parts = [];
    if (assessment.statement) parts.push(assessment.statement);
    const supporting = assessment.supporting ?? [];
    const opposing = assessment.opposing ?? [];
    if (supporting.length) {
      parts.push(`Supporting: ${supporting.map((f) => f.detail).join(' ')}`);
    }
    if (opposing.length) {
      parts.push(`Against it: ${opposing.map((f) => f.detail).join(' ')}`);
    }
    for (const conflict of assessment.conflicts ?? []) parts.push(conflict);
    return parts.length
      ? parts.join(' ')
      : 'NEXUS has no supporting or opposing factor recorded for this result.';
  }

  if (intent.action === 'risks') {
    const parts = [];
    for (const limit of assessment.limitations ?? []) parts.push(limit);
    const opposing = assessment.opposing ?? [];
    if (opposing.length) {
      parts.push(`Measured risks: ${opposing.map((f) => f.detail).join(' ')}`);
    }
    for (const missing of assessment.not_available ?? []) parts.push(missing);
    return parts.length
      ? parts.join(' ')
      : 'NEXUS recorded no measured limitation for this result.';
  }

  return '';
}

/**
 * Speak a verdict, using the same payload the card rendered.
 *
 * Called by the view once the verdict has been drawn, which is what guarantees
 * the sentence and the card are describing one measurement.
 */
export function speakVerdict(verdict, horizon) {
  if (!speaker?.supported) return false;
  const summary = composeSpokenSummary(verdict, { horizon });
  if (!summary.text) return false;
  return speaker.speak(summary.text);
}

/**
 * Speak the final assessment, from the payload the assessment card was rendered
 * from.
 *
 * Prefers `composeAssessmentSpeech`, which also speaks the card's own one-line
 * statement. Falls back to the shorter verdict sentence only if the assessment
 * form produces nothing, so there is still exactly one place that decides what
 * NEXUS says.
 */
export function speakAssessment(assessment, horizon) {
  if (!speaker?.supported) return false;
  const full = composeAssessmentSpeech(assessment, { horizon });
  if (full.text) return speaker.speak(full.text);
  const short = composeSpokenSummary(assessment, { horizon });
  if (!short.text) return false;
  return speaker.speak(short.text);
}

/**
 * Speak an arbitrary line through the SAME speaker the microphone answers with.
 *
 * Exists so the command bar and the microphone are not two speech systems. A
 * command typed rather than spoken is still read out, and pressing Stop stops
 * it, because there is one queue and one cancel path.
 */
export function speak(text) {
  if (!speaker?.supported) return false;
  const phrase = String(text ?? '').trim();
  if (!phrase) return false;
  return speaker.speak(phrase);
}

/** Stop any speech and forget the session. Used when leaving the view. */
export function resetVoice() {
  speaker?.stop();
  session.transcript = '';
  session.resolved = null;
  session.intent = null;
  session.note = '';
  session.state = STATE.IDLE;
  session.detail = null;
  session.busy = false;
  session.lastRunKey = '';
}

function setState(state) {
  session.state = state;
}

function refresh(panel, root, context, handlers) {
  if (!panel) return;
  const html = voicePanelHtml();
  // Only replace the panel itself, so a re-render cannot wipe the analysis the
  // user is reading underneath.
  const parent = panel.parentElement ?? panel;
  if (parent.querySelector('[data-voice-panel]')) {
    const holder = document.createElement('div');
    holder.innerHTML = html;
    const next = holder.firstElementChild;
    if (next) {
      panel.replaceWith(next);
      void wireVoicePanel(root, context, handlers);
    }
  }
}

export { session as voiceSession, STATE_LABEL };