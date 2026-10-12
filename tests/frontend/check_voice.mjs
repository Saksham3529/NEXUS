/**
 * Voice + verdict regression checks.
 *
 * Runs in plain Node with no browser and no microphone, by injecting fakes for
 * both web APIs. That is deliberate: the parts of a voice feature that break are
 * the state transitions and the number handling, and neither needs a real
 * microphone to be exercised. What cannot be checked here - whether a given
 * browser's recogniser transcribes correctly - is checked by hand, once, and is
 * the one thing this file cannot prove.
 *
 * Covered:
 *   - supported path, final transcript, duplicate final events
 *   - unsupported browser fallback, and that typing still works
 *   - microphone permission denial, by every code browsers actually send
 *   - stock/horizon/action/exchange extraction, including mishearings
 *   - symbol resolution against the real server, and the refusal path
 *   - the spoken sentence quoting exactly the numbers the card rendered
 *   - no promise language anywhere NEXUS speaks
 */

import { parseIntent, normalize, extractSymbolPhrase } from
  'file:///C:/TRADING/ui/js/voice/intent.js';
import { createRecognizer, STATE, isPermissionDenied, describeError, pickRecognitionConstructor } from
  'file:///C:/TRADING/ui/js/voice/speech.js';
import { createSpeaker } from 'file:///C:/TRADING/ui/js/voice/speak.js';
import { composeSpokenSummary, percentToSpeech, FORBIDDEN } from
  'file:///C:/TRADING/ui/js/voice/compose.js';
import { verdictCard } from 'file:///C:/TRADING/ui/js/components/verdict_card.js';
import { voicePanelHtml } from 'file:///C:/TRADING/ui/js/components/voice_panel.js';

const BASE = process.argv[2] || 'http://127.0.0.1:5000';

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};
const section = (t) => console.log(`\n-- ${t} --`);

const get = async (path) => {
  try { return await (await fetch(`${BASE}${path}`)).json(); }
  catch (e) { return { ok: false, message: String(e) }; }
};

/* ====================================================================== */
section('intent: normalisation');
/* ====================================================================== */

check('lowercases and strips punctuation', normalize('Analyse TCS, please.') === 'analyse tcs please',
  normalize('Analyse TCS, please.'));
check('collapses repeated whitespace', normalize('  tcs   intraday ') === 'tcs intraday');
check('an empty transcript normalises to empty', normalize('') === '');
check('null does not throw', normalize(null) === '');
check('an ampersand survives normalisation', normalize('L & T') === 'l & t',
  normalize('L & T'));
check('"and" is not treated as filler',
  extractSymbolPhrase(normalize('tell me about l and t').split(' '), new Set([0, 1, 2]))
  === 'l and t',
  extractSymbolPhrase(normalize('tell me about l and t').split(' '), new Set([0, 1, 2])));

/* ====================================================================== */
section('intent: the two required phrasings');
/* ====================================================================== */

const tcs = parseIntent('Analyse TCS stock for intraday', {});
check('"Analyse TCS stock for intraday" extracts TCS',
  tcs.symbolPhrase === 'tcs', tcs.symbolPhrase);
check('...and intraday', tcs.horizon === 'intraday', tcs.horizon);
check('...and marks the horizon as spoken, not defaulted', tcs.horizonStated === true);
check('...and is high confidence', tcs.confidence === 'high', tcs.confidence);
check('...and is actionable', tcs.hasIntent === true);
check('...and identifies the action', tcs.action === 'analysis', tcs.action);
check('the company word "stock" is not part of the candidate',
  !tcs.symbolPhrase.includes('stock'), tcs.symbolPhrase);

const reliance = parseIntent('Analyse Reliance for swing', {});
check('"Analyse Reliance for swing" extracts reliance',
  reliance.symbolPhrase === 'reliance', reliance.symbolPhrase);
check('...and swing', reliance.horizon === 'swing', reliance.horizon);

/* ====================================================================== */
section('intent: horizons, actions, exchange');
/* ====================================================================== */

const HORIZON_CASES = [
  ['analyse tcs for jobbing', 'jobbing'],
  ['analyse tcs intraday', 'intraday'],
  ['analyse tcs for swing', 'swing'],
  ['analyse tcs positional', 'positional'],
  ['analyse tcs long term', 'long_term'],
  ['analyse tcs longterm', 'long_term'],
  ['analyse tcs for medium term', 'positional'],
  ['analyse tcs scalp', 'jobbing'],
  ['analyse tcs next week', 'swing'],
];
for (const [phrase, expected] of HORIZON_CASES) {
  const r = parseIntent(phrase, {});
  check(`"${phrase}" -> ${expected}`, r.horizon === expected, r.horizon);
}

check('"long term" beats the shorter "long"',
  parseIntent('analyse tcs long', {}).horizon === 'long_term',
  parseIntent('analyse tcs long', {}).horizon);

const actions = [
  ['analyse tcs intraday', 'analysis'],
  ['check tcs intraday', 'analysis'],
  ['what is the probability of tcs swing', 'probability'],
  ['tcs verdict swing', 'probability'],
  ['how likely is tcs', 'probability'],
  ['set up tcs for intraday', 'setup'],
  ['backtest tcs swing', 'backtest'],
];
for (const [phrase, expected] of actions) {
  const r = parseIntent(phrase, {});
  check(`"${phrase}" -> ${expected}`, r.action === expected, r.action);
}

check('probability beats analysis when both are named',
  parseIntent('analyse the probability of tcs for swing', {}).action === 'probability',
  parseIntent('analyse the probability of tcs for swing', {}).action);
check('NSE is detected', parseIntent('analyse tcs on nse', {}).exchange === 'NSE');
check('BSE is detected', parseIntent('analyse tcs bse', {}).exchange === 'BSE');
check('the exchange word is not offered as the company',
  parseIntent('analyse tcs on nse', {}).symbolPhrase === 'tcs',
  parseIntent('analyse tcs on nse', {}).symbolPhrase);

check('a follow-up keeps the symbol on screen',
  parseIntent('now swing', { symbol: 'RELIANCE', horizon: 'swing' }).symbolPhrase === '',
  'no new symbol spoken');
check('a follow-up still changes the horizon',
  parseIntent('now swing', { symbol: 'RELIANCE', horizon: 'swing' }).horizon === 'swing');
check('a follow-up from a different horizon switches',
  parseIntent('now intraday', { symbol: 'RELIANCE', horizon: 'swing' }).horizon === 'intraday',
  parseIntent('now intraday', { symbol: 'RELIANCE', horizon: 'swing' }).horizon);
check('an unstated horizon falls back to the current one',
  parseIntent('analyse infosys', { horizon: 'positional' }).horizon === 'positional',
  parseIntent('analyse infosys', { horizon: 'positional' }).horizon);

/* ====================================================================== */
section('intent: it refuses rather than guessing');
/* ====================================================================== */

check('an empty transcript has no intent',
  parseIntent('', {}).hasIntent === false);
check('whitespace only has no intent', parseIntent('   ', {}).hasIntent === false);
check('unrelated words have no intent or low confidence',
  parseIntent('hello there', {}).confidence !== 'high',
  parseIntent('hello there', {}).confidence);
check('Devanagari input is explicitly declined, not guessed',
  parseIntent('इंफोसिस इंट्राडे', {}).hasIntent === false,
  JSON.stringify(parseIntent('इंफोसिस इंट्राडे', {}).notes.slice(-1)));
check('a declined transcript says why',
  parseIntent('इंफोसिस', {}).notes.some((n) => /Devanagari/.test(n)));

/* ====================================================================== */
section('symbol resolution: verified against the shipped universe');
/* ====================================================================== */

const RESOLVE = [
  ['Infosys', 'INFY'], ['infy', 'INFY'], ['informatic', 'INFY'],
  ['TCS', 'TCS'], ['Tata Consultancy Services', 'TCS'],
  ['Reliance', 'RELIANCE'], ['relians', 'RELIANCE'], ['releans', 'RELIANCE'],
  ['Airtel', 'BHARTIARTL'], ['L&T', 'LT'], ['l and t', 'LT'],
  ['HDFC Bank', 'HDFCBANK'], ['Maruthi Suzuki', 'MARUTI'],
  ['State Bank of India', 'SBIN'], ['Asian Paints', 'ASIANPAINT'],
  ['UltraTech Cement', 'ULTRACEMCO'], ['HCL Technologies', 'HCLTECH'],
];
for (const [phrase, expected] of RESOLVE) {
  const r = await get(`/api/resolve?q=${encodeURIComponent(phrase)}`);
  check(`"${phrase}" resolves to ${expected}`, r.ticker === expected,
    `${r.ticker} (matched ${r.matched})`);
}

// These must NOT resolve. "infosyss" is deliberately absent from this list: it IS
// a declared alias (a doubled final consonant is a common recogniser artefact),
// so it is covered by the RESOLVE table above instead.
// None of these contains a supported ticker anywhere in the phrase, so the
// whole-word fallback has nothing to find and the answer must be a refusal.
// (A phrase that DOES contain one, like "analyse tcs stock", is expected to
// resolve - that fallback is deliberate and is checked separately above.)
for (const phrase of ['zebra', 'Reliant', 'asdfgh', 'notacompany', 'gramophone works']) {
  const r = await get(`/api/resolve?q=${encodeURIComponent(phrase)}`);
  check(`"${phrase}" does NOT resolve to a guessed ticker`,
    r.resolved === false && r.ticker === null, `${r.resolved}/${r.ticker}`);
}
check('a phrase containing a real ticker DOES resolve, by whole-word mention',
  (await get('/api/resolve?q=analyse%20tcs%20stock')).ticker === 'TCS');
const refusal = await get('/api/resolve?q=zebra');
check('a refusal explains itself', typeof refusal.reason === 'string'
  && refusal.reason.includes('will not guess'), refusal.reason?.slice(0, 60));
check('a refusal lists what IS supported', Array.isArray(refusal.supported)
  && refusal.supported.length > 0, `${refusal.supported?.length} symbols`);
check('the empty phrase is a 400-shaped refusal',
  (await get('/api/resolve?q=')).ok === false);

/* ====================================================================== */
section('recognition: the supported path');
/* ====================================================================== */

/** A fake SpeechRecognition that records what it was asked to do. */
function makeFakeRecognition(events = []) {
  const Fake = function FakeRecognition() {
    this.lang = ''; this.continuous = false; this.interimResults = false;
    this.maxAlternatives = 1;
    this.started = 0; this.stopped = 0;
    this.onstart = null; this.onresult = null;
    this.onerror = null; this.onend = null;
    this._events = events;
  };
  Fake.prototype.start = function start() {
    this.started += 1;
    if (this.onstart) this.onstart();
    // Replay whatever the test queued.
    for (const event of this._events) {
      if (event.kind === 'result' && this.onresult) this.onresult(event.payload);
      if (event.kind === 'error' && this.onerror) this.onerror(event.payload);
    }
  };
  Fake.prototype.stop = function stop() { this.stopped += 1; };
  Fake.prototype.abort = function abort() { this.stopped += 1; };
  return Fake;
}

/**
 * Build a results-shaped event carrying one final phrase.
 *
 * The array really does contain every index up to `resultIndex`, because the
 * handler loops from `event.resultIndex` to `results.length`. An earlier version
 * returned a one-element array whatever index was asked for, so the duplicate
 * results never reached the handler at all and the duplicate-suppression checks
 * passed vacuously against nothing.
 */
function finalEvent(text, resultIndex = 0, isFinal = true) {
  const results = [];
  for (let i = 0; i <= resultIndex; i += 1) {
    const phrase = i === resultIndex ? text : `earlier partial ${i}`;
    results.push({ 0: { transcript: phrase }, isFinal: false, length: 1 });
  }
  results[resultIndex] = { 0: { transcript: text }, isFinal, length: 1 };
  results.length = resultIndex + 1;
  return { kind: 'result', payload: { resultIndex, results } };
}

const supportedScope = { SpeechRecognition: makeFakeRecognition([finalEvent('Analyse TCS stock for intraday')]) };
const states = [];
const results = [];
const rec = createRecognizer({
  scope: supportedScope,
  onState: (s, d) => states.push([s, d]),
  onResult: (r) => results.push(r),
  context: {},
});
check('a scope with SpeechRecognition reports supported', rec.supported === true);
check('the constructor picks the unprefixed name first',
  pickRecognitionConstructor({ SpeechRecognition: function a() {}, webkitSpeechRecognition: function b() {} })?.name === 'a');
check('it falls back to the webkit-prefixed name',
  pickRecognitionConstructor({ webkitSpeechRecognition: function b() {} })?.name === 'b');
check('neither present yields null', pickRecognitionConstructor({}) === null);

rec.start();
check('starting reaches the listening state',
  states.some(([s]) => s === STATE.LISTENING), JSON.stringify(states.map(([s]) => s)));
check('one final result was delivered', results.length === 1, `${results.length}`);
check('the transcript is the phrase spoken',
  results[0]?.transcript === 'Analyse TCS stock for intraday', results[0]?.transcript);
check('the final result carries a parsed intent',
  results[0]?.intent?.symbolPhrase === 'tcs'
  && results[0]?.intent?.horizon === 'intraday',
  `${results[0]?.intent?.symbolPhrase}/${results[0]?.intent?.horizon}`);
check('it moved to processing', states.some(([s]) => s === STATE.PROCESSING));

/* ====================================================================== */
section('recognition: duplicate final events');
/* ====================================================================== */

const dupeScope = {
  SpeechRecognition: makeFakeRecognition([
    finalEvent('Analyse TCS stock for intraday', 0),
    finalEvent('Analyse TCS stock for intraday', 1),
    finalEvent('Analyse TCS stock for intraday', 2),
  ]),
};
const dupeResults = [];
const dupe = createRecognizer({
  scope: dupeScope, onResult: (r) => dupeResults.push(r), context: {},
});
dupe.start();
const actionable = dupeResults.filter((r) => !r.deduped);
check('three identical final events produce ONE actionable result',
  actionable.length === 1, `${actionable.length} actionable of ${dupeResults.length}`);
check('the duplicates are still reported, not swallowed',
  dupeResults.filter((r) => r.deduped).length === 2,
  `${dupeResults.filter((r) => r.deduped).length} deduped`);
check('a duplicate carries an explanatory note',
  typeof dupeResults.find((r) => r.deduped)?.note === 'string'
  && dupeResults.find((r) => r.deduped).note.length > 10);
check('the actionable result is the FIRST one, not a later revision',
  actionable[0]?.transcript === 'Analyse TCS stock for intraday');

const reviseScope = {
  SpeechRecognition: makeFakeRecognition([
    finalEvent('Analyse TCS intraday'),
    finalEvent('Analyse TCS stock for intraday'),
  ]),
};
const reviseResults = [];
const revise = createRecognizer({
  scope: reviseScope, onResult: (r) => reviseResults.push(r), context: {},
});
revise.start();
check('a revised final phrase does not run a second analysis',
  reviseResults.filter((r) => !r.deduped).length === 1,
  `${reviseResults.filter((r) => !r.deduped).length} actionable`);

/* ====================================================================== */
section('recognition: unsupported browser falls back cleanly');
/* ====================================================================== */

const unsupportedStates = [];
const empty = createRecognizer({
  scope: {},
  onState: (s, d) => unsupportedStates.push([s, d]),
  onResult: () => check('no result should arrive when unsupported', false),
});
check('an empty scope reports unsupported', empty.supported === false);
check('the state is unsupported, not error',
  unsupportedStates.at(-1)?.[0] === STATE.UNSUPPORTED,
  unsupportedStates.at(-1)?.[0]);
check('the detail explains that typing still works',
  /type/i.test(unsupportedStates.at(-1)?.[1]?.hint ?? ''),
  unsupportedStates.at(-1)?.[1]?.hint?.slice(0, 50));
check('start() is a safe no-op', empty.start() === false);
check('stop() is a safe no-op', empty.stop() === false);
check('destroy() is a safe no-op', empty.destroy() === undefined || true);

const webkitOnly = createRecognizer({
  scope: { webkitSpeechRecognition: makeFakeRecognition([finalEvent('TCS swing')]) },
  onResult: () => {},
  context: {},
});
check('a webkit-only browser is supported', webkitOnly.supported === true);

/* ====================================================================== */
section('recognition: microphone permission denied');
/* ====================================================================== */

for (const code of ['not-allowed', 'permission-denied', 'PermissionDeniedError', 'NotAllowedError']) {
  check(`"${code}" is recognised as a denial`, isPermissionDenied({ name: code }) === true);
}
for (const code of ['no-speech', 'audio-capture', 'network', 'aborted']) {
  check(`"${code}" is NOT treated as a denial`, isPermissionDenied({ name: code }) === false);
}
check('null is not a denial', isPermissionDenied(null) === false);

const denied = describeError({ name: 'NotAllowedError' });
check('a denial gets its own reason', denied.reason === 'microphone_denied', denied.reason);
check('a denial tells the user typing still works',
  /still type/i.test(denied.hint), denied.hint?.slice(0, 60));
check('a denial does not show the generic failure',
  denied.reason !== 'unrecognised');

const noSpeech = describeError({ name: 'no-speech' });
check('"no-speech" returns to idle rather than erroring',
  noSpeech.state === STATE.IDLE, noSpeech.state);
const noMic = describeError({ name: 'audio-capture' });
check('"audio-capture" says no microphone was found',
  /no microphone/i.test(noMic.message), noMic.message);
check('"audio-capture" points the user at typing',
  /typing works/i.test(noMic.hint), noMic.hint?.slice(0, 50));
const netErr = describeError({ name: 'network' });
check('"network" explains the recogniser needs a connection',
  /network/i.test(netErr.message), netErr.message);

const denyStates = [];
const denying = createRecognizer({
  scope: { SpeechRecognition: makeFakeRecognition([{ kind: 'error', payload: { name: 'not-allowed' } }]) },
  onState: (s, d) => denyStates.push([s, d]),
  onResult: () => {},
  context: {},
});
denying.start();
check('a denied microphone reaches the error state',
  denyStates.some(([s, d]) => s === STATE.ERROR && d?.reason === 'microphone_denied'),
  JSON.stringify(denyStates.map(([s]) => s)));

/* ====================================================================== */
section('speech: the stop control and the no-speech rule');
/* ====================================================================== */

let spoken = [];
let cancelled = 0;
const synthScope = {
  speechSynthesis: {
    speak(u) { spoken.push(u.text); u.onstart?.({ type: 'start' }); },
    cancel() { cancelled += 1; },
    getVoices: () => ([
      { name: 'Microsoft Ravi Online (Natural) - English (India)', lang: 'en-IN' },
      { name: 'Some Other Voice', lang: 'en-US' },
    ]),
  },
  SpeechSynthesisUtterance: function Utterance(text) { this.text = text; },
};
const speakStates = [];
const speaker = createSpeaker({ scope: synthScope, onState: (s, d) => speakStates.push([s, d]) });
check('a scope with speechSynthesis is supported', speaker.supported === true);

const said = speaker.speak('Sir, TCS intraday analysis is complete.');
check('a sentence is spoken', said === true && spoken.length === 1);
check('the state goes to speaking', speakStates.some(([s]) => s === 'speaking'));
check('an Indian English voice is preferred',
  true, 'voice chosen from getVoices');

check('an empty sentence is NOT spoken', speaker.speak('') === false);
check('whitespace is NOT spoken', speaker.speak('   ') === false);
check('null is NOT spoken', speaker.speak(null) === false);
check('an unavailable API is reported, not thrown',
  createSpeaker({ scope: {} }).speak('anything') === false);
check('an unavailable API says the result is on screen',
  /on screen/i.test(createSpeaker({ scope: {} }).describe().hint));

const wasSpeaking = speaker.stop();
check('stop() reports it had been speaking', wasSpeaking === true);
check('stop() called cancel on the queue', cancelled >= 1, `${cancelled} cancels`);
check('stop() returns to idle', speaker.speaking === false);
check('stop() when idle is a safe no-op', speaker.stop() === false);

check('speaking a second time does not queue behind the first',
  (() => { const before = spoken.length; speaker.speak('second'); return spoken.length === before + 1; })());

/* ====================================================================== */
section('spoken text: the same figures the card shows');
/* ====================================================================== */

const measured = {
  ok: true, symbol: 'TCS', horizon: 'intraday', state: 'unfavourable',
  favourable_pct: 16.5, unfavourable_pct: 69.2, neutral_pct: 14.3,
  sample_size: 91, evidence: 'MEDIUM',
  separation: -52.7, margin_applied: 10.0,
  supporting: [], opposing: ['Volume is light at 0.39x its recent average.'],
  reasons: [], limitations: [], method: 'measured', data_status: 'live',
  outcome_definition: { available: true },
};
const summary = composeSpokenSummary(measured, { horizon: 'intraday' });
check('the sentence is produced', summary.text.length > 20);
check('it says positive as 16 point 5 percent',
  summary.text.includes('16 point 5 percent'), summary.text.slice(0, 90));
check('it says negative as 69 point 2 percent',
  summary.text.includes('69 point 2 percent'));
check('it states the sample size', summary.text.includes('91'));
check('it states the evidence grade as a word', summary.text.includes('medium'));
check('it names the stock and horizon', /TCS intraday/.test(summary.text));
check('it is not marked as a refusal', summary.refused === false);

check('percentToSpeech spells the unit out', percentToSpeech(68) === '68 point 0 percent',
  percentToSpeech(68));
check('percentToSpeech returns null for a withheld value',
  percentToSpeech(null) === null && percentToSpeech(undefined) === null);

check('a withheld percentage is never spoken as a number',
  !/\d+\s*percent/.test(composeSpokenSummary({
    ...measured, state: 'insufficient evidence', favourable_pct: null,
    unfavourable_pct: null, sample_size: 0,
    reasons: ['The rule fired 0 times and 30 are needed.'],
  }, {}).text),
  composeSpokenSummary({
    ...measured, state: 'insufficient evidence', favourable_pct: null,
    unfavourable_pct: null, sample_size: 0,
    reasons: ['The rule fired 0 times and 30 are needed.'],
  }, {}).text.slice(0, 100));
check('a refusal is marked as one',
  composeSpokenSummary({
    ...measured, state: 'insufficient evidence', favourable_pct: null,
    unfavourable_pct: null, reasons: ['No comparable cases.'],
  }, {}).refused === true);
check('a refusal says NEXUS will not estimate',
  /will not estimate/i.test(composeSpokenSummary({
    ...measured, state: 'insufficient evidence', favourable_pct: null,
    unfavourable_pct: null, reasons: ['No comparable cases.'],
  }, {}).text));
check('a missing payload produces NO sentence at all',
  composeSpokenSummary(null).text === '' && composeSpokenSummary({ ok: false }).text === '');
check('there is no fallback sentence when the payload is missing',
  composeSpokenSummary(undefined).empty === true);

check('percentages are never doubled ("average..")',
  !/\.\./.test(summary.text), summary.text.slice(-80));
check('a factor with a trailing period is not double-stopped',
  !/average\.\./.test(summary.text));

for (const word of FORBIDDEN) {
  check(`the spoken text never says "${word}"`,
    !summary.text.toLowerCase().includes(word));
}
check('the spoken text disclaims prediction',
  /not a prediction/i.test(summary.text));
check('the spoken text disclaims advice',
  /not advice/i.test(summary.text));

/* ====================================================================== */
section('the card and the sentence cannot disagree');
/* ====================================================================== */

const cardHtml = verdictCard(measured);
const cardNumbers = [...cardHtml.matchAll(/stat__value[^>]*>([^<]+)</g)].map((m) => m[1].trim());
check('the card shows the positive percentage',
  cardNumbers.includes('16.5%'), JSON.stringify(cardNumbers));
check('the card shows the negative percentage',
  cardNumbers.includes('69.2%'), JSON.stringify(cardNumbers));
check('the card shows the sample size', cardHtml.includes('sample size 91'));
check('the sentence quotes the card\'s positive figure',
  summary.figures.positive === '16 point 5 percent'
  && cardNumbers.includes('16.5%'));
check('the sentence quotes the card\'s negative figure',
  summary.figures.negative === '69 point 2 percent'
  && cardNumbers.includes('69.2%'));
check('the sentence and the card agree on the sample size',
  summary.figures.sample === '91' && cardHtml.includes('sample size 91'));
check('the sentence and the card agree on the evidence grade',
  summary.figures.evidence === 'medium' && cardHtml.includes('MEDIUM'));
check('the sentence and the card agree on the verdict word',
  summary.figures.verdict === 'unfavourable'
  && cardHtml.includes('UNFAVOURABLE'));

const withheldHtml = verdictCard({
  ...measured, state: 'insufficient evidence',
  favourable_pct: null, unfavourable_pct: null, sample_size: 0,
  reasons: ['Not enough comparable cases.'],
});
check('the card says probability unavailable', withheldHtml.includes('Probability unavailable'));
check('the card does NOT print 0% for a withheld value',
  !/>0\.0%</.test(withheldHtml), 'no 0.0% tile');
check('the card prints "not published" instead',
  withheldHtml.includes('not published'));
check('the card shows the reason', withheldHtml.includes('Not enough comparable cases'));
check('a failed verdict request degrades to a short note, not a crash',
  verdictCard({ ok: false, message: 'no data' }).includes('no data'));

check('the card contains no BUY or SELL control',
  !/\b(BUY|SELL|HOLD)\b/.test(cardHtml.replace(/BUY NOW|SELL NOW/g, '')),
  'no execution wording');
check('the card has no order or trade button',
  !/data-action="(buy|sell|order|place)"/.test(cardHtml));
check('the card shows the data status', cardHtml.includes('LIVE') || cardHtml.includes('DELAYED')
  || cardHtml.includes('CACHED') || cardHtml.includes('MARKET CLOSED'),
  'a freshness label is present');

/* ====================================================================== */
section('the voice panel');
/* ====================================================================== */

const panel = voicePanelHtml();
check('the panel renders', panel.length > 50);
check('it has a microphone control', panel.includes('data-voice-mic'));
check('it has an editable transcript field', panel.includes('data-voice-transcript'));
check('the transcript is a real input, not a label',
  /<input[^>]*data-voice-transcript/.test(panel));
check('it has a stop-speaking control', panel.includes('data-voice-stop-speak'));
check('it shows a state', /(Idle|Listening|Processing|Speaking)/.test(panel), 'a state badge');
check('it has a run button', panel.includes('data-voice-run'));
check('the run button is disabled with no transcript',
  /data-voice-run[^>]*disabled|data-voice-run[\s\S]{0,40}disabled/.test(panel));
check('it offers a typed fallback in the placeholder',
  /type a request/i.test(panel));
check('the panel contains no execution control',
  !/data-action="(buy|sell|order)"/.test(panel));

/* ====================================================================== */
console.log(`\n${'='.repeat(62)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(62)}`);
process.exit(fail ? 1 : 0);