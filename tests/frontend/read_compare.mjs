// Reads the compare view as a person would: one card per stock, each with its
// verdict, its two shares, its sample size and its data status.
//
// Run:  node tests/frontend/read_compare.mjs [baseUrl] [horizon]

const BASE = process.argv[2] || 'http://127.0.0.1:5000';
const HORIZON = process.argv[3] || 'intraday';

const handle = {
  unref() { return this; }, ref() { return this; }, hasRef() { return false; },
  refresh() { return this; }, close() {}, [Symbol.toPrimitive]() { return 0; },
};
class N {
  constructor() {
    this.children = []; this.innerHTML = ''; this.style = {}; this.hidden = false;
    this.textContent = ''; this.value = ''; this.listeners = {};
    this.parentElement = this; this.attributes = {};
    this.classList = { add() {}, remove() {}, contains() { return false; }, toggle() {} };
  }
  setAttribute() {} getAttribute() { return null; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren() { this.children = []; }
  insertAdjacentHTML(p, h) { this.innerHTML += h; }
  remove() {} replaceWith() {}
  addEventListener() {} removeEventListener() {}
  querySelector() { return new N(); } querySelectorAll() { return []; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 900, height: 380, right: 900, bottom: 380 }; }
  focus() {}
}
globalThis.addEventListener = () => {};
globalThis.document = {
  createElementNS: () => new N(), createElement: () => new N(),
  getElementById: () => null, querySelector: () => null,
  querySelectorAll: () => [], addEventListener() {}, prepend() {},
};
globalThis.window = {
  devicePixelRatio: 1, location: { origin: BASE, hash: '' },
  confirm: () => true, addEventListener() {}, removeEventListener() {},
  speechSynthesis: { speak() {}, cancel() {}, getVoices: () => [] },
  SpeechSynthesisUtterance: function () {},
};
globalThis.location = globalThis.window.location;
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

const view = await import('file:///C:/TRADING/ui/js/views/compare.js');
if (view.init) await view.init();

const mount = new N();
await view.render(mount, ['TCS,INFY,RELIANCE', HORIZON]);
const html = mount.innerHTML;

/** The value of a stat tile, by its label. */
function tile(card, label) {
  const pattern = new RegExp(
    'stat__label">' + label + '(?: scenario| size)?<\\/p>\\s*<p class="stat__value[^"]*">([^<]*)<',
  );
  const found = pattern.exec(card);
  return found ? found[1].trim() : '(not found)';
}

const cards = html.split('prob-compare__card').slice(1);
console.log('='.repeat(78));
console.log(`COMPARE - ${HORIZON} - ${cards.length} cards, error panel: ${html.includes('error-panel')}`);
console.log('='.repeat(78));

for (const card of cards) {
  const symbol = (/>([A-Z]{2,12})<\/span>/.exec(card) ?? [])[1] ?? '?';
  const headline = (/<strong class="prob-verdict__value[^"]*">([A-Z ]+)</.exec(card) ?? [])[1];
  const status = (/badge badge--[a-z]+">([A-Z ]+)</g.exec(card) ?? []).map((m) => m[1]);
  console.log(`\n  ${symbol}`);
  console.log(`    verdict      : ${headline ?? '(none)'}`);
  console.log(`    positive     : ${tile(card, 'Positive')}`);
  console.log(`    negative     : ${tile(card, 'Negative')}`);
  console.log(`    sample       : ${tile(card, 'Sample')}`);
  console.log(`    badges       : ${status.join(' | ') || '(none)'}`);
  const refused = /Probability:?\s*unavailable/i.test(card);
  console.log(`    refused      : ${refused}`);
}

const note = (/<div class="prob-compare__note">[\s\S]*?<\/div>/.exec(html) ?? [''])[0];
const noteText = note.replace(/<[^>]+>/g, ' ').replace(/\s{2,}/g, ' ').trim();
console.log(`\n  note: ${noteText.slice(0, 240)}`);
console.log('\n  no BUY/SELL/order control: '
  + !/data-action="(buy|sell|order|place|execute)"/.test(html));
process.exit(0);