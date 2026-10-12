/**
 * A DOM mock faithful enough to boot the application shell.
 *
 * WHY THIS EXISTS SEPARATELY FROM THE VIEW HARNESSES
 * ---------------------------------------------------
 * `check_render.mjs` and `live_view_dump.py` render views directly into a mount.
 * They never run `app.js`, which is the module that wires everything together at
 * startup - so a shell that threw on its first line of real work passed every
 * one of them. This mock exists so the shell can actually be booted in a test.
 *
 * WHAT IT GETS RIGHT THAT A NAIVE MOCK DOES NOT
 * ---------------------------------------------
 * `Element.querySelector('#some-id')` returns an element **when that id is present
 * in the element's own innerHTML**, and null when it is not. A naive
 * `querySelector() { return null; }` silently breaks every view that renders
 * markup and then reaches back into it - which produced a convincing
 *
 *     TypeError: Cannot set properties of null (setting 'innerHTML')
 *
 * that looked exactly like a product bug and was not one. A real browser parses
 * what you assign to innerHTML, and this mock now does the narrow part of that
 * which the shell actually depends on.
 *
 * Timers return a HANDLE and never call their callback. Node's fetch schedules
 * internal timers and calls `.unref()`/`.ref()` on the result, so a mock that
 * invokes synchronously recurses until the stack overflows.
 */


/** `data-paper-trade` -> `paperTrade`, matching the DOM's dataset key mapping. */
function camelCase(name) {
  return String(name).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
}

/**
 * The full extent of the element that contains `index`.
 *
 * Needed because `innerHTML = ''` on an element inside a rendered wrapper must take
 * the element's CHILDREN with it. Removing only the opening tag left the markup
 * behind, so "the ticket cleared the screen" failed on the mock while looking like
 * a product bug.
 *
 * ALWAYS ADVANCES, which is the whole point. A first attempt drove the scan with
 * `regex.lastIndex` and looped on `lastIndex < html.length` - but `exec` resets
 * `lastIndex` to zero when it fails, so the moment the pattern ran out the scan
 * silently restarted from the beginning and never terminated. The whole check hung
 * with no output at all, which is a worse failure than a wrong number.
 *
 * The cursor below is a plain integer and only ever moves forward.
 */
function extentOf(html, index) {
  const open = html.lastIndexOf('<', index);
  const openTag = /^<([a-zA-Z][a-zA-Z0-9]*)/.exec(html.slice(open));
  if (openTag === null) return [index, html.length];
  const tag = openTag[1];

  const openRe = new RegExp(`<${tag}(?=[\\s/>])`, 'g');
  const closeRe = new RegExp(`</${tag}\\s*>`, 'g');
  let depth = 0;
  let pos = open;

  while (pos < html.length) {
    openRe.lastIndex = pos;
    closeRe.lastIndex = pos;
    const nextOpen = openRe.exec(html);
    const nextClose = closeRe.exec(html);

    if (nextClose !== null && (nextOpen === null || nextClose.index < nextOpen.index)) {
      pos = nextClose.index + nextClose[0].length;
      depth -= 1;
      if (depth <= 0) return [open, pos];
    } else if (nextOpen !== null) {
      pos = nextOpen.index + nextOpen[0].length;
      depth += 1;
    } else {
      break;
    }
  }
  return [open, html.length];
}

/** One timer handle that satisfies unref/ref/hasRef and coerces to 0. */
export const TIMER_HANDLE = {
  unref() { return this; },
  ref() { return this; },
  hasRef() { return false; },
  refresh() { return this; },
  close() {},
  [Symbol.toPrimitive]() { return 0; },
};

/** Ids `ui/index.html` declares at the top level. */
export const SHELL_IDS = ['main', 'search-form', 'search-input', 'search-results',
  'command-feedback', 'page-title', 'page-sub', 'boot'];

export class Element {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this._html = '';
    this.attributes = {};
    this.style = {};
    this.dataset = {};
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this.textContent = '';
    this.listeners = {};
    this.parentElement = null;
    this.classList = {
      _s: new Set(),
      add() {}, remove() {}, contains() { return false; }, toggle() {},
    };
    this._found = new Map();
  }

  get innerHTML() { return this._html; }
  set innerHTML(value) {
    this._html = String(value ?? '');
    // A real parser would drop the old nodes. Anything the shell cached from a
    // previous render must go with them.
    this._found.clear();
    // Removing a node that lives inside a rendered wrapper must remove it from the
    // wrapper's markup too, or `host.innerHTML = ''` leaves the markup sitting in
    // the parent and every "it cleared the screen" assertion fails on the mock
    // rather than on the code. The slice this node was matched from is remembered
    // when it was found, so the removal is precise rather than a wholesale wipe.
    if (this._root && this._slice && this._html === '') {
      this._root._html = this._root._html.slice(0, this._slice[0])
        + this._root._html.slice(this._slice[1]);
      this._root._found.clear();
      this._root = null;
    }
  }

  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  hasAttribute(k) { return k in this.attributes; }
  removeAttribute(k) { delete this.attributes[k]; }

  appendChild(child) {
    this.children.push(child);
    child.parentElement = this;
    return child;
  }

  replaceChildren(...kids) {
    this.children = kids;
    kids.forEach((k) => { k.parentElement = this; });
  }

  insertAdjacentHTML(_pos, html) { this._html += html; }
  replaceWith() {}
  remove() {}

  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  removeEventListener() {}

  /** Dispatch to whatever was registered, so a click handler can be driven. */
  dispatch(type, event = {}) {
    const handlers = this.listeners[type] ?? [];
    return handlers.map((fn) => fn(event));
  }

  /**
   * The real DOM name, aliased onto `dispatch`.
   *
   * Code written against a browser reaches for `dispatchEvent`, and a mock that
   * only offered `dispatch` fails with "confirm.dispatchEvent is not a function" -
   * an error that says nothing about the defect anyone is actually hunting for.
   */
  dispatchEvent(event = {}) {
    return this.dispatch(String(event.type ?? 'click'), event);
  }

  /**
   * The markup this element can see into.
   *
   * A node reached through `querySelector` has no parsed subtree of its own, so it
   * reads through to the element that rendered the markup. Without this the paper
   * order ticket's confirm handler was never attached: `openOrderTicket` looks up
   * `[data-paper-ticket]`, then looks for `[data-confirm]` inside that node, and a
   * node with an empty `_html` found nothing - so the button existed, the test
   * clicked it, and nothing happened.
   *
   * That is the second time this mock has failed this way, which is why it is
   * written down here rather than patched in place.
   */
  get _scope() {
    return this._root ? this._root._html : this._html;
  }

  /**
   * Resolves a selector against the markup this element can see, and nothing else.
   *
   * Faithful in both directions: it finds what was rendered, and it returns null for
   * what was not, exactly as a browser would.
   *
   * Two forms, both of which the application actually uses:
   *
   *   `#some-id`      an id.
   *   `[data-thing]`  an attribute, with or without a value.
   *
   * The attribute form is not optional polish. The paper order ticket identifies its
   * button and its rows that way - `[data-confirm]`, `[data-paper-trade]`,
   * `[data-paper-position]` - so a mock that understood only ids returned null for
   * every one of them, and the test then failed on a missing DOM rather than on a
   * missing button. That is a test which lies about what it is testing.
   *
   * `data-*` attributes are copied onto the returned node, because the code under
   * test reads them: the confirm handler and the history filter both use `dataset`.
   */
  querySelector(selector) {
    if (typeof selector !== 'string') return null;
    // IDENTITY MATTERS. A real DOM returns the SAME element object every time a
    // selector matches it, which is why a listener the code under test attached is
    // still there when a test clicks the button it just found. Returning a fresh
    // object each call breaks that silently: the click fires on a node with no
    // listeners, and the test reports "confirming did nothing" - which points at
    // the product when the mock is what is broken.
    //
    // The cache lives on the ROOT, and the root clears it whenever its innerHTML is
    // replaced, so a re-render produces new nodes exactly as a browser would.
    const root = this._root ?? this;
    const key = `${this.tagName}:${selector}`;
    if (root._found.has(key)) return root._found.get(key);

    const build = (node) => {
      node._root = root;
      root._found.set(key, node);
      return node;
    };

    if (selector.startsWith('#')) {
      const id = selector.slice(1);
      if (!new RegExp(`id=["']${id}["']`).test(this._scope)) return null;
      const node = new Element('div');
      node.id = id;
      return build(node);
    }

    if (selector.startsWith('[data-')) {
      const attr = selector.slice(1, -1);
      const literal = attr.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const pattern = attr.includes('=')
        ? new RegExp(literal)
        : new RegExp(`\\b${literal}\\b`);
      const match = this._scope.match(pattern);
      if (!match) return null;
      const node = new Element('div');
      for (const data of this._scope.matchAll(/data-([a-zA-Z-]+)="([^"]*)"/g)) {
        node.dataset[camelCase(data[1])] = data[2];
      }
      node._slice = extentOf(this._root ? this._root._html : this._html, match.index);
      return build(node);
    }

    return null;
  }

  querySelectorAll(selector) {
    if (selector === '.nav__item[href]') return [];
    if (selector === 'button') {
      // The suggestion list is built from innerHTML, so its buttons are found the
      // same way a browser would find them.
      //
      // CACHED, and that is load-bearing. Returning a fresh object on every call
      // broke the command bar test in a way that pointed at the product:
      // `paint` attached its click handlers to one set of button nodes, the test
      // clicked a DIFFERENT set built by a second `querySelectorAll`, and nothing
      // happened at all. A real DOM returns the same element object every time,
      // and the cache is what reproduces that.
      const key = 'ALL:button';
      if (this._found.has(key)) return this._found.get(key);
      const buttons = [...this._html.matchAll(/<button[^>]*data-index="(\d+)"/g)]
        .map((match) => {
          const button = new Element('button');
          button.dataset.index = match[1];
          button.parentElement = this;
          button._root = this._root ?? this;
          return button;
        });
      this._found.set(key, buttons);
      return buttons;
    }
    return [];
  }

  /**
   * Is `node` inside this element?
   *
   * A real gap until it bit: `wireSearch` registers a document-level click handler
   * that does `if (!form.contains(event.target)) close()`, and a mock with no
   * `contains` threw a TypeError on every click - which surfaced as "the command bar
   * does not respond to clicks" while the defect was in the test harness.
   *
   * Ancestor-aware, so a click on something inside the form is correctly treated as
   * being in the form.
   */
  contains(node) {
    let current = node;
    while (current) {
      if (current === this) return true;
      current = current.parentElement ?? null;
    }
    return false;
  }

  closest() { return null; }
  getBoundingClientRect() {
    return { left: 0, top: 0, width: 1200, height: 800, right: 1200, bottom: 800 };
  }
  focus() {}
  blur() {}
  scrollIntoView() {}
}

/**
 * Install the globals and return the handles a test needs.
 *
 * Args:
 *   origin: where `api.js` should send its requests.
 *   hash:   the route to start on.
 */
export function installDom({ origin, hash }) {
  const byId = new Map(SHELL_IDS.map((id) => [
    id, new Element(id === 'search-input' ? 'input' : 'div'),
  ]));
  // Declared hidden in index.html, and the shell relies on that.
  byId.get('search-results').hidden = true;

  const documentListeners = new Map();
  const windowListeners = new Map();

  const addTo = (map, type, fn) => {
    if (!map.has(type)) map.set(type, []);
    map.get(type).push(fn);
  };

  globalThis.document = {
    title: 'NEXUS',
    getElementById: (id) => byId.get(id) ?? null,
    querySelector: (sel) => (typeof sel === 'string' && sel.startsWith('#')
      ? byId.get(sel.slice(1)) ?? null : null),
    querySelectorAll: () => [],
    createElement: (tag) => new Element(tag),
    createElementNS: (_ns, tag) => new Element(tag),
    addEventListener: (type, fn) => addTo(documentListeners, type, fn),
    removeEventListener() {},
    body: new Element('body'),
    head: new Element('head'),
    documentElement: new Element('html'),
  };

  globalThis.window = {
    devicePixelRatio: 1,
    location: { origin, hash },
    addEventListener: (type, fn) => addTo(windowListeners, type, fn),
    removeEventListener() {},
    confirm: () => true,
    scrollTo() {},
    speechSynthesis: { speak() {}, cancel() {}, getVoices: () => [] },
    SpeechSynthesisUtterance: function () {},
  };
  globalThis.location = globalThis.window.location;
  globalThis.addEventListener = (type, fn) => addTo(windowListeners, type, fn);

  globalThis.setInterval = () => TIMER_HANDLE;
  globalThis.clearInterval = () => {};
  globalThis.setTimeout = () => TIMER_HANDLE;
  globalThis.clearTimeout = () => {};

  return {
    byId,
    documentListeners,
    windowListeners,
    main: () => byId.get('main'),
    /** Fire every hashchange listener, as a browser would on navigation. */
    async navigate(to) {
      location.hash = to;
      const handlers = windowListeners.get('hashchange') ?? [];
      for (const fn of handlers) await fn();
      await settle();
    },
  };
}

/**
 * Let pending promise chains and I/O settle.
 *
 * `setImmediate` drains the microtask queue between macrotasks, which is what a
 * view's `await api.x()` needs to finish. Sixty turns is generous for a handful
 * of parallel requests.
 */
export async function settle(turns = 60) {
  for (let i = 0; i < turns; i += 1) {
    await new Promise((resolve) => { setImmediate(resolve); });
  }
}
