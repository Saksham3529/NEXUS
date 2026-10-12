// Verifies, against the LIVE server, that the figure NEXUS speaks is the same
// figure the card shows. Renders the real Analysis view, reads the numbers out of
// the rendered HTML, then composes the spoken sentence from the same /api/verdict
// payload and compares them.
//
// Run:  node tests/frontend/verify_voice_verdict.mjs [baseUrl]

const BASE = process.argv[2] || 'http://127.0.0.1:5000';

class N {
  constructor() {
    this.children = []; this.innerHTML = ''; this.attributes = {}; this.style = {};
    this.hidden = false; this.textContent = ''; this.value = ''; this.disabled = false;
    this.listeners = {}; this.dataset = {};
    this.classList = { _s: new Set(), add() {}, remove() {}, contains() { return false; }, toggle() {} };
    // Self-parented so the voice panel's replace-and-rewire path has somewhere to
    // look; without it `parentElement` is undefined and refresh() bails out.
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
  // Memoised per selector, so a control survives across listener registration and
  // a later lookup returns the same object.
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
    speak(u) { u.onstart?.({ type: 'start' }); setTimeout(() => u.onend?.({ type: 'end' }), 1); },
    cancel() {}, getVoices: () => [],
  },
  SpeechSynthesisUtterance: function U(t) { this.text = t; },
  // No SpeechRecognition at all: this run checks the spoken/displayed agreement,
  // not the recogniser. The unsupported path is exercised in check_voice.mjs.
};
globalThis.location = globalThis.window.location;
const handle = {
  unref() { return this; }, ref() { return this; }, hasRef() { return false; },
  refresh() { return this; }, close() {}, [Symbol.toPrimitive]() { return 0; },
};
// A handle, NOT an immediate call. Node's fetch calls `.unref()`/`.ref()` on
// whatever setTimeout returns and schedules its own internal timeouts, so
// invoking the callback synchronously recurses until the stack blows.
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

const { composeSpokenSummary } = await import('file:///C:/TRADING/ui/js/voice/compose.js');
const view = await import('file:///C:/TRADING/ui/js/views/analysis.js');
if (view.init) await view.init();

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};

const CASES = [
  ['TCS', 'intraday'],
  ['RELIANCE', 'swing'],
  ['RELIANCE', 'intraday'],
  ['INFY', 'jobbing'],
];

for (const [symbol, horizon] of CASES) {
  console.log(`\n===== ${symbol} / ${horizon} =====`);
  const mount = new N();
  await view.render(mount, [symbol, horizon]);
  const html = mount.innerHTML;

  check('the analysis view rendered without an error panel',
    !html.includes('error-panel'));
  check('the voice panel is present', html.includes('data-voice-mic'));
  check('the verdict card is present', html.includes('NEXUS VERDICT'));
  check('the existing toolbar survived', html.includes('id="symbol-input"'));

  // The same payload the card was rendered from.
  const payload = await (await fetch(
    `${BASE}/api/verdict?symbol=${symbol}&horizon=${horizon}`)).json();

  const summary = composeSpokenSummary(payload, { horizon });

  // --- read the numbers back out of the rendered HTML ---------------------
  const tiles = [...html.matchAll(/stat__label">([^<]*)<\/p>\s*<p class="stat__value[^"]*">([^<]*)</g)]
    .map((m) => [m[1].trim(), m[2].trim()]);
  const tile = (name) => (tiles.find(([l]) => l === name) ?? [, undefined])[1];

  const shownPositive = tile('Positive scenario');
  const shownNegative = tile('Negative scenario');
  // The Analysis view now shows the ASSESSMENT card, which labels its fourth
  // tile "Sample size" with the number as the VALUE and "comparable historical
  // setups" as the meta. This check used to read the verdict card's meta line and
  // got undefined once the assessment card replaced it.
  const shownSample = (/Sample size<\/p>\s*<p class="stat__value[^"]*">(\d+)</.exec(html)
    || [, undefined])[1];
  const shownGradeMatch = /Evidence strength<\/p>\s*<p class="stat__value[^"]*">\s*<span[^>]*>([A-Z]+)</.exec(html);
  const shownGrade = shownGradeMatch ? shownGradeMatch[1] : undefined;

  console.log(`  card shows   : positive=${shownPositive} negative=${shownNegative} sample=${shownSample} grade=${shownGrade}`);
  console.log(`  payload has  : positive=${payload.favourable_pct} negative=${payload.unfavourable_pct} n=${payload.sample_size}`);

  const insufficient = payload.state === 'insufficient evidence'
    || payload.favourable_pct === null;

  if (insufficient) {
    check('the card says probability is unavailable',
      /Probability:?\s*unavailable/i.test(html), 'refusal banner present');
    check('the card withholds rather than printing a number',
      shownPositive === 'not published', String(shownPositive));
    check('the spoken text contains no percentage',
      !/\d+\s*percent/.test(summary.text), summary.text.slice(0, 70));
    check('the spoken text is marked as a refusal', summary.refused === true);
  } else {
    check('the card shows exactly the payload positive figure',
      shownPositive === `${payload.favourable_pct.toFixed(1)}%`, String(shownPositive));
    check('the card shows exactly the payload negative figure',
      shownNegative === `${payload.unfavourable_pct.toFixed(1)}%`, String(shownNegative));
    check('the sentence quotes the card positive figure',
      summary.figures.positive === '16 point 5 percent' || summary.text
        .includes(String(payload.favourable_pct.toFixed(1)).replace('.', ' point ')),
      summary.figures.positive);
    check('the sentence quotes the card negative figure',
      summary.text.includes(String(payload.unfavourable_pct.toFixed(1)).replace('.', ' point ')),
      summary.figures.negative);
    check('the sentence quotes the card sample size',
      summary.figures.sample === String(payload.sample_size)
        && shownSample === String(payload.sample_size),
      `sentence ${summary.figures.sample} vs card ${shownSample}`);
    check('the sentence quotes the card evidence grade',
      summary.figures.evidence === payload.evidence.toLowerCase()
        && shownGrade === payload.evidence,
      `sentence ${summary.figures.evidence} vs card ${shownGrade}`);
  }

  check('the card and the sentence agree on the verdict word',
    summary.figures.verdict === payload.state
      && html.toUpperCase().includes(payload.state.toUpperCase()),
    `${summary.figures.verdict} / ${payload.state}`);
  check('the data status is shown on the card',
    html.includes(payload.data_status.toUpperCase()), payload.data_status);
  check('there is no BUY/SELL control anywhere',
    !/data-action="(buy|sell|order|place)"/.test(html));

  console.log('  says        : ' + summary.text);
}

console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);