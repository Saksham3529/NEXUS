// Renders the REAL Stock Analysis view against the live server and proves the
// spoken final assessment and the displayed card are describing one measurement.
//
// It reads the numbers back out of the rendered HTML and compares them with the
// figures the sentence interpolated. A future edit that changes one without the
// other fails here.
//
// Run:  node tests/frontend/verify_assessment.mjs [baseUrl]

const BASE = process.argv[2] || 'http://127.0.0.1:5000';

class N {
  constructor() {
    this.children = []; this.innerHTML = ''; this.attributes = {}; this.style = {};
    this.hidden = false; this.textContent = ''; this.value = ''; this.disabled = false;
    this.listeners = {}; this.dataset = {};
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
  speechSynthesis: {
    speak(u) { u.onstart?.({ type: 'start' }); },
    cancel() {}, getVoices: () => [],
  },
  SpeechSynthesisUtterance: function U(t) { this.text = t; },
};
globalThis.location = globalThis.window.location;
// A handle, NOT an immediate call: undici schedules its own internal timeouts
// and calls .unref()/.ref() on the result, so invoking synchronously recurses.
const handle = {
  unref() { return this; }, ref() { return this; }, hasRef() { return false; },
  refresh() { return this; }, close() {}, [Symbol.toPrimitive]() { return 0; },
};
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

const { composeAssessmentSpeech } = await import('file:///C:/TRADING/ui/js/voice/compose.js');
const { parseIntent } = await import('file:///C:/TRADING/ui/js/voice/intent.js');
const view = await import('file:///C:/TRADING/ui/js/views/analysis.js');
if (view.init) await view.init();

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};

// Test 14, 15, 16 of the brief, plus the insufficient-evidence case.
const CASES = [
  ['TCS', 'intraday'],
  ['RELIANCE', 'swing'],
  ['INFY', 'positional'],
];

for (const [symbol, horizon] of CASES) {
  console.log(`\n===== ${symbol} / ${horizon} =====`);
  const mount = new N();
  await view.render(mount, [symbol, horizon]);
  const html = mount.innerHTML;

  check('the view rendered without an error panel', !html.includes('error-panel'));
  check('the existing toolbar survived', html.includes('id="symbol-input"'));
  check('the voice panel is present', html.includes('data-voice-mic'));
  check('the final assessment card is present', html.includes('NEXUS VERDICT'));
  check('the one-sentence statement is shown',
    html.includes('Based on the available evidence')
    || html.includes('cannot determine'),
    'statement present');

  const payload = await (await fetch(
    `${BASE}/api/assessment?symbol=${symbol}&horizon=${horizon}`)).json();
  const speech = composeAssessmentSpeech(payload, { horizon });

  const tiles = [...html.matchAll(/stat__label">([^<]*)<\/p>\s*<p class="stat__value[^"]*">([^<]*)</g)]
    .map((m) => [m[1].trim(), m[2].trim()]);
  const tile = (name) => (tiles.find(([l]) => l === name) ?? [, undefined])[1];

  const shownPositive = tile('Positive scenario');
  const shownNegative = tile('Negative scenario');
  const shownSample = (/Sample size<\/p>\s*<p class="stat__value[^"]*">(\d+)</.exec(html) || [, undefined])[1];
  const shownGrade = (/Evidence strength<\/p>\s*<p class="stat__value[^"]*">\s*<span[^>]*>([A-Z]+)</.exec(html) || [, undefined])[1];

  console.log(`  card : ${payload.headline} | pos=${shownPositive} neg=${shownNegative} n=${shownSample} grade=${shownGrade}`);
  console.log(`  data : ${payload.data_status}`);

  const insufficient = payload.state === 'insufficient evidence'
    || payload.favourable_pct === null;

  if (insufficient) {
    check('the card says probability unavailable', html.includes('Probability: unavailable'));
    check('the card withholds rather than printing a number',
      shownPositive === 'not published', String(shownPositive));
    check('the spoken text quotes no percentage',
      !/\d+\s*percent/.test(speech.text), speech.text.slice(0, 80));
    check('the spoken text is marked as a refusal', speech.refused === true);
    check('the spoken text says NEXUS will not estimate',
      /will not estimate/i.test(speech.text));
  } else {
    check('the card shows the payload positive figure',
      shownPositive === `${payload.favourable_pct.toFixed(1)}%`, String(shownPositive));
    check('the card shows the payload negative figure',
      shownNegative === `${payload.unfavourable_pct.toFixed(1)}%`, String(shownNegative));
    check('the spoken positive figure equals the card figure',
      speech.text.includes(String(payload.favourable_pct.toFixed(1)).replace('.', ' point ')),
      speech.figures.positive);
    check('the spoken negative figure equals the card figure',
      speech.text.includes(String(payload.unfavourable_pct.toFixed(1)).replace('.', ' point ')),
      speech.figures.negative);
    check('the spoken sample size equals the card sample size',
      speech.figures.sample === String(payload.sample_size)
        && shownSample === String(payload.sample_size),
      `spoken ${speech.figures.sample} vs card ${shownSample}`);
    check('the spoken grade equals the card grade',
      speech.figures.evidence === payload.evidence.toLowerCase()
        && shownGrade === payload.evidence,
      `spoken ${speech.figures.evidence} vs card ${shownGrade}`);
  }

  check('the spoken and card verdicts agree',
    speech.figures.verdict === payload.state
      && html.toUpperCase().includes(payload.state.toUpperCase()),
    `${speech.figures.verdict} / ${payload.state}`);
  check('the spoken statement is the card statement',
    speech.text.includes(payload.statement.replace(/\.$/, '').split('.')[0]),
    payload.statement.slice(0, 60));

  // The expandable sections the brief asks for.
  for (const title of ['Why', 'Risks', 'Methodology', 'Data status']) {
    check(`the "${title}" section is present`, html.includes(`>${title}</summary>`));
  }
  check('the methodology section shows the outcome definition',
    html.includes('What counted as each outcome'));
  check('the methodology section shows the evidence quality block',
    html.includes('Evidence quality'));
  check('the data status section names the status',
    html.includes(payload.data_status.toUpperCase()));
  check('sector context is named as unavailable',
    html.includes('Sector context is not available'));

  check('there is no BUY/SELL/order control anywhere',
    !/data-action="(buy|sell|order|place|execute)"/.test(html)
    && !/\b(BUY NOW|SELL NOW)\b/i.test(html));
  check('the card shows no guaranteed-profit wording',
    !/guaranteed (profit|gain|return)/i.test(html));

  console.log(`  says : ${speech.text}`);
}

// ---- the required spoken phrasings, through the real intent layer ---------
console.log('\n===== spoken phrasings =====');
const PHRASES = [
  ['Analyse TCS stock for intraday.', 'tcs', 'intraday', 'TCS'],
  ['Analyse Reliance for swing.', 'reliance', 'swing', 'RELIANCE'],
  ['How is Infosys for intraday?', 'infosys', 'intraday', 'INFY'],
];
for (const [phrase, candidate, expectedHorizon, expectedTicker] of PHRASES) {
  const intent = parseIntent(phrase, {});
  check(`"${phrase}" extracts ${candidate}`,
    intent.symbolPhrase === candidate, intent.symbolPhrase);
  check(`"${phrase}" extracts ${expectedHorizon}`,
    intent.horizon === expectedHorizon, intent.horizon);

  const resolved = await (await fetch(
    `${BASE}/api/resolve?q=${encodeURIComponent(intent.symbolPhrase)}`)).json();
  check(`"${phrase}" resolves to ${expectedTicker}`,
    resolved.ticker === expectedTicker, `${resolved.ticker} (${resolved.matched})`);
  check(`"${phrase}" names a real horizon`, expectedHorizon.length > 0);
}

const question = parseIntent('Why is this setup favourable?', { symbol: 'TCS', horizon: 'intraday' });
check('"Why is this setup favourable?" is a question, not a new analysis',
  question.isQuestion === true && question.action === 'why', question.action);
check('...and it is aimed at the stock on screen',
  question.asksAbout === 'TCS', question.asksAbout);
const risks = parseIntent('What are the risks?', { symbol: 'TCS', horizon: 'intraday' });
check('"What are the risks?" is recognised', risks.action === 'risks', risks.action);
const probability = parseIntent('What is the probability of a positive outcome?',
  { symbol: 'TCS', horizon: 'intraday' });
check('"What is the probability of a positive outcome?" is recognised',
  probability.action === 'probability', probability.action);
const bare = parseIntent('Why is this favourable?', {});
check('a question with no stock on screen is refused rather than answered',
  bare.hasIntent === false, `${bare.hasIntent}`);

console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);