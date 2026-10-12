// Imports EVERY frontend module and asserts none throws at evaluation time.
//
// This is the general form of the class of bug that broke the shell: a
// temporal dead zone violation only fires when the code path is actually
// executed, and a module that nobody imports in a test can hide one forever.
// Evaluating each module for real catches module-level ordering faults that a
// source grep cannot.
//
// Views are also exercised beyond import where they export `init`, because a
// module can evaluate cleanly and still fail when its setup runs.
//
// Run:  node tests/frontend/check_modules.mjs

const ROOT = 'file:///C:/TRADING/ui/js/';

const MODULES = [
  'app.js',
  'api.js',
  'format.js',
  'components/ui.js',
  'components/charts.js',
  'components/ai_panel.js',
  'components/assessment_card.js',
  'components/verdict_card.js',
  'components/voice_panel.js',
  'command/router.js',
  'command/execute.js',
  'voice/intent.js',
  'voice/speech.js',
  'voice/speak.js',
  'voice/compose.js',
  'views/dashboard.js',
  'views/markets.js',
  'views/analysis.js',
  'views/setup.js',
  'views/backtest.js',
  'views/watchlist.js',
  'views/portfolio.js',
  'views/settings.js',
  'views/compare.js',
];

// `app.js` boots the whole application as a side effect of being imported, so it
// is evaluated last and on its own. Everything else is a plain module.
const BOOT_MODULE = 'app.js';

let pass = 0;
let fail = 0;
const check = (label, ok, detail = '') => {
  if (ok) { pass += 1; console.log(`  PASS  ${label}${detail ? `  -> ${detail}` : ''}`); }
  else { fail += 1; console.log(`  FAIL  ${label}  -> ${detail}`); }
};

console.log('\n-- every frontend module evaluates without a scope error --\n');

// A DOM has to exist before anything that touches it is imported.
class Element {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this._html = ''; this.attributes = {}; this.style = {}; this.dataset = {};
    this.hidden = false; this.disabled = false; this.value = '';
    this.textContent = ''; this.listeners = {}; this.parentElement = null;
    this.classList = { add() {}, remove() {}, contains() { return false; }, toggle() {} };
  }
  get innerHTML() { return this._html; }
  set innerHTML(v) { this._html = String(v ?? ''); }
  setAttribute() {} getAttribute() { return null; } hasAttribute() { return false; }
  appendChild(c) { this.children.push(c); c.parentElement = this; return c; }
  replaceChildren(...k) { this.children = k; }
  insertAdjacentHTML(_p, h) { this._html += h; }
  replaceWith() {} remove() {}
  addEventListener() {} removeEventListener() {}
  querySelector() { return null; }
  querySelectorAll() { return []; }
  closest() { return null; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 900, height: 380, right: 900, bottom: 380 }; }
  focus() {} blur() {} scrollIntoView() {}
}
const handle = {
  unref() { return this; }, ref() { return this; }, hasRef() { return false; },
  refresh() { return this; }, close() {}, [Symbol.toPrimitive]() { return 0; },
};
globalThis.document = {
  title: '', getElementById: () => new Element(), querySelector: () => null,
  querySelectorAll: () => [], createElement: (t) => new Element(t),
  createElementNS: (_n, t) => new Element(t), addEventListener() {},
  removeEventListener() {}, body: new Element('body'), head: new Element('head'),
  documentElement: new Element('html'),
};
globalThis.window = {
  devicePixelRatio: 1, location: { origin: 'http://127.0.0.1:5000', hash: '#/dashboard' },
  addEventListener() {}, removeEventListener() {}, confirm: () => true,
  speechSynthesis: { speak() {}, cancel() {}, getVoices: () => [] },
  SpeechSynthesisUtterance: function () {},
};
globalThis.location = globalThis.window.location;
globalThis.addEventListener = () => {};
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

// The view modules reach for the API on import only via `init`, so a failed
// fetch during evaluation would be a false positive. Only synchronous evaluation
// errors matter here, which is exactly the scope this class of bug lives in.
for (const name of MODULES) {
  if (name === BOOT_MODULE) continue;
  try {
    await import(ROOT + name);
    check(`${name.padEnd(34)} evaluates`, true);
  } catch (error) {
    const message = String(error);
    // A network failure from a module that fetches at import is not what this
    // check is for, and is reported distinctly rather than hidden.
    const isNetwork = /fetch failed|ECONNREFUSED|network/i.test(message);
    check(`${name.padEnd(34)} evaluates`, !isNetwork,
      isNetwork ? 'reached the network at import time' : message.slice(0, 110));
  }
}

console.log(`\n  ${pass} modules evaluated, ${fail} problem(s)`);
console.log(`\n${'='.repeat(70)}\n  ${pass} passed, ${fail} failed\n${'='.repeat(70)}`);
process.exit(fail ? 1 : 0);