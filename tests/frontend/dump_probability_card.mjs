// Renders the Trade Setup view against the live server and inspects the
// probability card. Run:  node tests/frontend/dump_probability_card.mjs [baseUrl]
const BASE = process.argv[2] || 'http://127.0.0.1:5000';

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

const all = (html, re) => [...html.matchAll(re)].map((m) => m[1]);

for (const horizon of ['jobbing', 'intraday', 'swing', 'positional', 'long_term']) {
  const view = await import('file:///C:/TRADING/ui/js/views/setup.js');
  if (view.init) await view.init();
  const mount = new N();
  await view.render(mount, ['RELIANCE', horizon]);
  const html = mount.innerHTML;

  console.log(`===== ${horizon} =====`);
  console.log(`  error panel      : ${html.includes('error-panel')}`);
  console.log(`  card present     : ${html.includes('Historical frequency')}`);
  console.log(`  fallback branch  : ${html.includes('Not measured')}`);
  console.log(`  refusal banner   : ${html.includes('Probability unavailable')}`);
  console.log(`  not-reported x${(html.match(/not reported/g) || []).length}`);
  console.log(`  percentages      : ${all(html, />([0-9]+\.[0-9])% (?:up|down)/g).join(', ') || '(none)'}`);
  console.log(`  sample sizes     : ${all(html, /n = ([0-9]+) measured bars/g).join(', ') || '(none)'}`);
  console.log(`  evidence grade   : ${(/badge--[a-z]+">(HIGH|MEDIUM|LOW)</.exec(html) || [, '(none)'])[1]}`);
  console.log(`  bar segments     : ${all(html, /prob-bar__(?:up|flat|down)" style="width:([0-9.]+)%/g).join(' / ') || '(none)'}`);
  console.log(`  factor lists     : ${(html.match(/prob-factors--/g) || []).length}`);
  console.log('');
}
process.exit(0);
