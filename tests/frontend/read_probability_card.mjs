// Renders the Trade Setup view against the live server and prints the probability
// card as plain text, so what a reader would actually read can be reviewed
// without a browser attached to the session.
//
// Run:  node tests/frontend/read_probability_card.mjs [baseUrl] [symbol] [horizon]

const BASE = process.argv[2] || 'http://127.0.0.1:5000';
const SYMBOL = process.argv[3] || 'RELIANCE';
const HORIZON = process.argv[4] || 'intraday';

class N {
  constructor() {
    this.children = []; this.innerHTML = ''; this.attributes = {}; this.style = {};
    this.hidden = false; this.textContent = ''; this.value = ''; this.disabled = false;
    this.listeners = {};
    this.classList = { _s: new Set(), add() {}, remove() {}, contains() { return false; }, toggle() {} };
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren() { this.children = []; }
  insertAdjacentHTML(p, h) { this.innerHTML += h; }
  remove() {} replaceWith() {}
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  removeEventListener() {}
  querySelector(s) { return REG[s] ?? null; }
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
};
globalThis.location = globalThis.window.location;

const handle = {
  unref() { return this; }, ref() { return this; }, hasRef() { return false; },
  refresh() { return this; }, close() {}, [Symbol.toPrimitive]() { return 0; },
};
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

const view = await import('file:///C:/TRADING/ui/js/views/setup.js');
if (view.init) await view.init();
const mount = new N();
await view.render(mount, [SYMBOL, HORIZON]);

const html = mount.innerHTML;

// Isolate the probability card so the rest of the setup screen does not bury it.
const start = html.indexOf('Historical frequency');
if (start < 0) {
  console.log('NO PROBABILITY CARD FOUND IN THE RENDERED OUTPUT');
  process.exit(1);
}
const card = html.slice(start);

// Strip markup to the words a reader sees, keeping block boundaries as newlines.
const text = card
  .replace(/<li>/g, '\n  - ')
  .replace(/<\/(p|div|li|ul|h3|h4)>/g, '\n')
  .replace(/<[^>]+>/g, ' ')
  .replace(/&middot;/g, '·')
  .replace(/&amp;/g, '&')
  .replace(/&nbsp;/g, ' ')
  .replace(/[ \t]+/g, ' ')
  .split('\n')
  .map((line) => line.trim())
  .filter((line, i, all) => line.length > 0 || (i > 0 && all[i - 1].length > 0))
  .join('\n');

console.log('='.repeat(78));
console.log(`TRADE SETUP - probability card as read, ${SYMBOL} / ${HORIZON}`);
console.log('='.repeat(78));
console.log(text.replace(/\n{2,}/g, '\n'));
console.log('='.repeat(78));

const guard = {
  errorPanel: card.includes('error-panel'),
  fallback: card.includes('Not measured'),
  reportedNumbers: (card.match(/>[0-9]+\.[0-9]% (?:up|down)/g) || []).length,
  withheld: (card.match(/not reported/g) || []).length,
};
console.log('guards:', JSON.stringify(guard));
process.exit(0);