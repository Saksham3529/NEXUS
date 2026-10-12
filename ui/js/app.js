/**
 * NEXUS application shell.
 *
 * Hash routing, view lifecycle, and global chrome.
 *
 * WHY HASH ROUTING
 * ----------------
 * `#/analysis/RELIANCE/swing` needs no server-side route table, so the whole
 * interface is static files plus one JSON API. That means the app also opens
 * from a file path, needs no rewrite rules, and cannot 404 on a deep link.
 *
 * WHY NO BUILD STEP
 * -----------------
 * Native ES modules, served as-is. No bundler, no transpiler, no `node_modules`
 * in the browser. On a 4 GB machine a dev server plus a watcher plus a bundler
 * is three processes competing for two cores, for no benefit - the code is
 * already plain modern JavaScript that every current browser understands.
 *
 * VIEW LIFECYCLE
 * --------------
 * A view module may export init/parseRoute/render/title/subtitle/navigate.
 * Everything except render is optional. On every route change the shell:
 *   1. cancels the in-flight view task, so a slow response cannot overwrite a
 *      newer one - the classic "clicked three stocks, saw the first one" bug,
 *   2. updates the title, subtitle and active nav item,
 *   3. calls render into a cleared main region.
 *
 * The abort is the important part. Without it, requests resolve out of order and
 * the page shows data for a symbol the user has already navigated away from.
 */

import { api, describeFailure } from './api.js';
import { setHealth, toast } from './components/ui.js';
import { setAiState } from './components/ai_panel.js';
import { setMemory } from './views/settings.js';
import {
  execute as executeCommand, session as commandSession, setCurrentAssessment,
} from './command/execute.js';
import { speak as speakNexus } from './components/voice_panel.js';

/* --------------------------------------------------------------- registry */

const views = {
  dashboard: () => import('./views/dashboard.js'),
  markets: () => import('./views/markets.js'),
  analysis: () => import('./views/analysis.js'),
  setup: () => import('./views/setup.js'),
  backtest: () => import('./views/backtest.js'),
  settings: () => import('./views/settings.js'),
  watchlist: () => import('./views/watchlist.js'),
  portfolio: () => import('./views/portfolio.js'),
  // Virtual money only. Lazy like every other view, so the paper module costs
  // nothing until somebody actually opens a paper account.
  paper: () => import('./views/paper.js'),
  // Reached from the command bar and the microphone. Lazy, like every other
  // view, so it costs nothing until someone actually compares two stocks.
  compare: () => import('./views/compare.js'),
};

const DEFAULT_VIEW = 'dashboard';

/**
 * Handles the command bar needs but which live inside `wireSearch`'s closure:
 * the input element and a way to dismiss the suggestion list.
 *
 * Module-level rather than passed around, so `runCommand` can live at the top
 * level next to the routing it eventually affects. Set once, in `wireSearch`.
 */
let commandInput = null;
let closeSearchResults = () => {};

const main = () => document.getElementById('main');
let currentToken = 0;      // guards against out-of-order responses
let loaded = new Map();    // view name -> module
let activeView = null;     // the module currently mounted

/* ----------------------------------------------------------------- router */

/** `#/analysis/RELIANCE/swing` -> ['analysis', 'RELIANCE', 'swing'] */
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const segments = raw.split('/').filter(Boolean);
  const name = views[segments[0]] ? segments[0] : DEFAULT_VIEW;
  return { name, segments: segments.slice(1) };
}

async function handleRoute() {
  const { name, segments } = parseHash();
  const token = ++currentToken;

  // A view may hold resources - the watchlist and portfolio each own an
  // auto-refresh timer. Navigating away must stop the previous one's timer, or
  // it keeps firing against a DOM that no longer exists.
  if (activeView && typeof activeView.teardown === 'function' && activeView.name !== name) {
    try { activeView.teardown(); } catch { /* teardown must never block navigation */ }
  }

  setActiveNav(name, segments[0]);

  let view = loaded.get(name);
  if (!view) {
    try {
      view = await views[name]();
      loaded.set(name, view);
      if (typeof view.init === 'function') await view.init();
    } catch (error) {
      renderFatal(`Could not load the ${name} view.`, String(error));
      return;
    }
  }
  // A newer navigation happened while the module was loading.
  if (token !== currentToken) return;
  activeView = view;

  const mount = main();
  const pageTitle = document.getElementById('page-title');
  const pageSub = document.getElementById('page-sub');

  if (typeof view.title === 'function') pageTitle.textContent = view.title(segments);
  if (typeof view.subtitle === 'function') pageSub.textContent = view.subtitle(segments);
  else pageSub.textContent = '';

  try {
    await view.render(mount, segments);
  } catch (error) {
    if (token !== currentToken) return;
    renderFatal('Something went wrong rendering this view.', String(error));
    return;
  }

  // Ignore a stale render that finished after the user moved on.
  if (token !== currentToken) return;
  mount.focus({ preventScroll: true });
}

/** Nav highlighting. Horizon routes highlight under Stock Analysis too. */
function setActiveNav(viewName, firstSegment) {
  document.querySelectorAll('.nav__item[href]').forEach((item) => {
    const isHorizonLink = item.dataset.horizon !== undefined;
    const matches = isHorizonLink
      ? viewName === 'analysis' && item.dataset.horizon === firstSegment
      : item.dataset.route === viewName && !isHorizonLink;
    item.classList.toggle('is-active', matches);
  });
}

function renderFatal(title, detail) {
  const mount = main();
  mount.innerHTML = `
    <div class="error-panel">
      <p class="error-panel__title">⚠ ${title}</p>
      <p>${escapeHtml(detail)}</p>
      <p class="error-panel__hint">
        This is a bug in NEXUS, not a data problem. The details are in the
        terminal where the server is running.
      </p>
    </div>`;
}

const escapeHtml = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

/* ----------------------------------------------------------------- search */

function wireSearch() {
  const form = document.getElementById('search-form');
  const input = document.getElementById('search-input');
  const results = document.getElementById('search-results');

  if (!form || !input || !results) return;

  let debounce = null;
  let active = -1;
  let items = [];

  const close = () => { results.hidden = true; active = -1; items = []; };

  // Published to the command bar, which runs on submit and on Enter.
  //
  // THIS MUST COME AFTER `const close`, NOT BEFORE IT.
  //
  // `close` is block-scoped, so it is in scope for the whole function body from
  // the first line - but its binding stays UNINITIALISED until the declaration is
  // evaluated. Reading it earlier is a temporal dead zone access and throws
  // `ReferenceError: Cannot access 'close' before initialization`.
  //
  // That is not theoretical. It happened: this pair of assignments sat directly
  // above the declaration, so `wireSearch()` threw on every call, `boot()`'s
  // catch handler rendered "NEXUS could not start", and the application never
  // loaded at all. The view-level render checks never caught it because they
  // import views directly and never boot the shell - `app.js` itself had no
  // runtime coverage whatsoever.
  commandInput = input;
  closeSearchResults = close;

  /**
   * Turn one search result into what the UI needs.
   *
   * `/api/search` returns RESULT OBJECTS, not strings. It used to return strings
   * like "RELIANCE (Reliance Industries)", and the old `choose()` read the ticker
   * with `String(value).split('(')[0]`. Against an object that yields
   * "[object Object]" - so the command bar would have navigated to a nonsense
   * route the moment the universe was imported. Accepting both shapes is not
   * nostalgia: the fallback path still returns the shipped-list format on a machine
   * with no universe, and both must work.
   */
  const readResult = (value) => {
    if (value && typeof value === 'object') {
      return {
        symbol: String(value.symbol ?? value.code ?? '').trim(),
        exchange: String(value.exchange ?? 'NSE').toUpperCase(),
        name: String(value.name ?? '').trim(),
        scrip: value.scrip_code ?? null,
        isin: value.isin ?? null,
        status: value.listing_status ?? null,
      };
    }
    // Legacy string: "NIFTY (NIFTY 50)".
    const text = String(value ?? '');
    const open = text.indexOf(' (');
    return {
      symbol: (open === -1 ? text : text.slice(0, open)).trim(),
      exchange: 'NSE',
      name: open === -1 ? '' : text.slice(open + 2, -1),
      scrip: null,
      isin: null,
      status: null,
    };
  };

  const choose = (value) => {
    const picked = readResult(value);
    if (!picked.symbol) return;
    close();
    input.value = picked.symbol;
    input.blur();
    // The exchange travels as the FOURTH SEGMENT, not a query string:
    // `parseRoute` reads `segments[2]`, so `?exchange=BSE` was silently discarded
    // and a chosen BSE listing re-opened as an NSE one - a different company for a
    // scrip code. The two halves of this must be changed together.
    location.hash = `/analysis/${encodeURIComponent(picked.symbol)}/swing`
      + (picked.exchange === 'BSE' ? '/BSE' : '');
  };

  /**
 * The INNER content of one suggestion row.
 *
 * Returns markup only, never a wrapping element: `paint` supplies the <button>,
 * and a <button> inside a <button> is invalid HTML that browsers silently
 * restructure - which moved the data-index onto the wrong node and broke every
 * click handler.
 */
  const renderResult = (value) => {
    const r = readResult(value);
    const badge = `<span class="badge badge--${r.exchange === 'BSE' ? 'bse' : 'nse'}">${escapeHtml(r.exchange)}</span>`;
    const code = r.scrip ? ` <span class="muted">/ ${escapeHtml(r.scrip)}</span>` : '';
    // A listing status is shown when the exchange supplied one, and is left off
    // entirely otherwise. Rendering "-" or "unknown" would be reporting a fact
    // nobody provided - the NSE master has no status column at all.
    const status = r.status
      ? ` <span class="badge badge--${escapeHtml(r.status)}">${escapeHtml(String(r.status).toUpperCase())}</span>`
      : '';
    const isin = r.isin
      ? `<span class="search__isin">${escapeHtml(r.isin)}</span>` : '';
    return `${badge}<strong>${escapeHtml(r.symbol)}</strong>`
      + `<span class="search__name">${escapeHtml(r.name)}</span>`
      + `${code}${status}${isin}`;
  };

  const paint = (list) => {
    items = list;
    active = -1;
    if (!list.length) {
      results.innerHTML = '<p class="search__empty">No match in the NEXUS universe.</p>';
      results.hidden = false;
      return;
    }
    results.innerHTML = list
      .map((value, i) => `<button type="button" role="option" data-index="${i}">${
        renderResult(value)}</button>`)
      .join('');
    results.hidden = false;

    results.querySelectorAll('button').forEach((button) => {
      button.addEventListener('click', () => choose(items[Number(button.dataset.index)]));
    });
  };

  const highlight = (index) => {
    const buttons = results.querySelectorAll('button');
    buttons.forEach((b) => b.classList.remove('is-active'));
    if (index < 0 || index >= buttons.length) return;
    buttons[index].classList.add('is-active');
    buttons[index].scrollIntoView({ block: 'nearest' });
  };

  input.addEventListener('input', () => {
    clearTimeout(debounce);
    const query = input.value.trim();
    if (query.length < 1) { close(); return; }
    // Debounced: one request per pause in typing, not one per keystroke.
    debounce = setTimeout(async () => {
      const result = await api.search(query);
      if (result.ok) paint(result.data.results ?? []);
    }, 180);
  });

  input.addEventListener('keydown', (event) => {
    if (results.hidden) return;
    if (event.key === 'ArrowDown') { event.preventDefault(); active = Math.min(active + 1, items.length - 1); highlight(active); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); active = Math.max(active - 1, 0); highlight(active); }
    // Enter with the suggestion list open picks the highlighted symbol, exactly
    // as before. Enter with it CLOSED runs the command instead - which is how
    // "analyse TCS for intraday" works from the keyboard.
    else if (event.key === 'Enter') {
      event.preventDefault();
      if (active >= 0 && items[active]) choose(items[active]);
      else runCommand(input.value);
    } else if (event.key === 'Escape') { close(); }
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    runCommand(input.value);
  });

  document.addEventListener('click', (event) => {
    if (!form.contains(event.target)) close();
  });
}

/* ------------------------------------------------------- the command bar */

/**
 * Run whatever is in the command bar.
 *
 * ORDER MATTERS, and this is the whole upgrade:
 *
 *   1. The text is parsed as a natural-language command. If the router
 *      recognises an intent that is not just a bare ticker, it runs.
 *   2. Otherwise the old behaviour is untouched: uppercase it, split off any
 *      "NAME (TICKER)" label, and open the analysis screen for it.
 *
 * A single ticker still opens the analysis screen exactly as it always did. The
 * autocomplete dropdown is untouched: it still appears while typing and still
 * navigates on click. Nothing that worked before stopped working.
 */
async function runCommand(text) {
  const query = String(text ?? '').trim();
  if (!query) return;

  closeSearchResults();

  // A bare ticker is not a command. Handling it here rather than in the router
  // keeps the router free of navigation concerns, and means an unrecognised
  // multi-word phrase still lands on the search screen rather than nowhere.
  const isBareTicker = /^[A-Za-z0-9][A-Za-z0-9._&-]{0,11}$/.test(query);

  showCommandFeedback('NEXUS', 'Reading that…');

  try {
    const outcome = isBareTicker
      ? {
        understood: `analyse ${query.toUpperCase()}`,
        refused: false,
        route: `/analysis/${encodeURIComponent(query.toUpperCase())}/${
          commandSession.horizon || 'swing'}`,
        lines: [], messages: [], symbols: [],
      }
      : await runNexusCommand(query);

    // A bare ticker navigates immediately; a command has already navigated or
    // refused, so it must not also be applied a second time here.
    if (isBareTicker) {
      commandInput.value = '';
      commandInput.blur();
      location.hash = outcome.route;
      return;
    }

    if (outcome.route && !outcome.refused) {
      commandInput.value = '';
      commandInput.blur();
      location.hash = outcome.route;
    }

    showCommandFeedback(
      'NEXUS',
      outcome.understood,
      [...(outcome.lines ?? []), ...(outcome.messages ?? []).map(
        (m) => ({ label: m.level === 'problem' ? 'NOT DONE' : 'NOTE', text: m.text }))],
    );
  } catch (err) {
    showCommandFeedback('NEXUS', 'Something went wrong running that command.',
      [{ label: 'ERROR', text: String(err && err.message ? err.message : err) }]);
  }
}

async function runNexusCommand(text) {
  return executeCommand(text, {
    navigate: (hash) => { location.hash = hash; },
    speak: (spoken) => { speakNexus?.(spoken); },
  });
}

/**
 * The "NEXUS / [Command understood]" strip.
 *
 * Sits above the main content rather than in a dialog, so the last thing NEXUS
 * said stays visible after the screen it referred to has loaded. Cleared by the
 * next navigation only when the next command replaces it.
 */
function showCommandFeedback(head, detail, items = []) {
  const host = document.getElementById('command-feedback');
  if (!host) return;
  const rows = items.map((item) => `
    <div class="command-feedback__row command-feedback__row--${esc(item.label.toLowerCase())}">
      <span class="command-feedback__label">${esc(item.label)}</span>
      <span class="command-feedback__text">${esc(item.text)}</span>
    </div>`).join('');

  host.innerHTML = `
    <div class="command-feedback__head">
      <span class="command-feedback__brand">${esc(head)}</span>
      <span class="command-feedback__understood">${esc(detail)}</span>
    </div>
    ${rows}`;
  host.hidden = false;
}

/* ----------------------------------------------------------------- health */

async function checkHealth() {
  const result = await api.health();
  // Handed to the AI panel whether or not the server answered. A network
  // failure must leave the panel saying "unknown" rather than blank.
  setAiState(result.ok ? result.data.ai : { available: false, reason: 'unknown',
    message: 'Could not reach the NEXUS server.', hint: '' });
  setMemory(result.ok ? result.data.memory : null);
  if (!result.ok) {
    setHealth('error', 'server unreachable');
    toast('Cannot reach the NEXUS server.', 'error');
    return;
  }
  const d = result.data;
  if (d.offline) {
    setHealth('offline', 'offline mode');
    toast('NEXUS is in offline mode. Only cached data will be shown.', 'warn', 9000);
    return;
  }
  if (d.provider?.error) {
    setHealth('error', 'provider unavailable');
    toast(`Data provider unavailable: ${d.provider.error.message}`, 'error', 9000);
    return;
  }
  setHealth('ok', `${d.provider.name} · cache ${d.cache.files_on_disk}`);
}

/* ------------------------------------------------------------------- boot */

async function boot() {
  wireSearch();
  window.addEventListener('hashchange', handleRoute);

  if (!location.hash) location.hash = '/dashboard';
  await handleRoute();
  checkHealth();
}

boot().catch((error) => {
  const mount = main();
  if (mount) {
    mount.innerHTML = `<div class="error-panel">
      <p class="error-panel__title">⚠ NEXUS could not start</p>
      <p>${escapeHtml(String(error))}</p>
    </div>`;
  }
});