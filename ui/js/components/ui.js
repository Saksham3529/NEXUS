/**
 * Shared UI pieces.
 *
 * Every function returns an HTML string except the ones that clearly need the
 * DOM (`mount`, `toast`, `setHealth`). Views assemble strings and set
 * innerHTML once - which on a 4 GB machine is meaningfully cheaper than
 * building hundreds of nodes and appending them one at a time.
 *
 * All interpolated values go through `esc`. Provider messages, symbol names and
 * business summaries all originate outside the app.
 */

import { esc } from './charts.js';
import * as fmt from '../format.js';

export { esc };

/* ----------------------------------------------------------------- atoms */

export function card(title, bodyHtml, options = {}) {
  const head = title
    ? `<div class="card__head">
         <span class="card__title">${title}</span>
         ${options.action ?? ''}
       </div>`
    : '';
  const note = options.note ? `<p class="card__note">${options.note}</p>` : '';
  const bodyClass = options.flush ? 'card__body card__body--flush' : 'card__body';
  return `<section class="card">${head}<div class="${bodyClass}">${bodyHtml}</div>${note}</section>`;
}

export function badge(state, extraClass = '') {
  return `<span class="badge badge--${extraClass || fmt.stateClass(state)}">${esc(state ?? '—')}</span>`;
}

export function statTile(label, value, meta = '', valueClass = '') {
  return `<div class="stat">
    <p class="stat__label">${esc(label)}</p>
    <p class="stat__value ${valueClass}">${value}</p>
    ${meta ? `<p class="stat__meta">${meta}</p>` : ''}
  </div>`;
}

export function dl(rows) {
  const items = rows
    .filter(Boolean)
    .map(([key, value, valueClass = '']) => `
      <div class="dl__row">
        <span class="dl__key">${esc(key)}</span>
        <span class="dl__val ${valueClass}">${value}</span>
      </div>`)
    .join('');
  return `<div class="dl">${items}</div>`;
}

/**
 * A single value, or an explicit "no data" marker.
 *
 * This is the single most important component in the app. Every optional number
 * in NEXUS can be genuinely absent, and a dash that looks like a dash is not
 * enough - it reads as a value someone chose not to print. This makes absence
 * explicit and styled differently from every real reading.
 */
export function valueOrDash(value, formatter = fmt.num) {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '<span class="badge badge--nodata" title="Not available from the data source">no data</span>';
  }
  return formatter(value);
}

/* ------------------------------------------------------------- compound */

export function emptyState(title, hint = '') {
  return `<div class="empty">
    <p class="empty__title">${esc(title)}</p>
    ${hint ? `<p class="empty__hint">${esc(hint)}</p>` : ''}
  </div>`;
}

export function loadingState(message = 'Loading…') {
  return `<div class="loading">
    <div class="loading__spinner" aria-hidden="true"></div>
    <p>${esc(message)}</p>
  </div>`;
}

/**
 * A failure the user can act on.
 *
 * `hint` is the provider's own suggested next step, passed through rather than
 * replaced, because it knows more about what went wrong than this app does.
 */
export function errorPanel(title, message, hint = '', retryAction = '') {
  return `<div class="error-panel">
    <p class="error-panel__title">
      <span aria-hidden="true">⚠</span> ${esc(title)}
    </p>
    <p>${esc(message)}</p>
    ${hint ? `<p class="error-panel__hint">${esc(hint)}</p>` : ''}
    ${retryAction ? `<div class="error-panel__actions">${retryAction}</div>` : ''}
  </div>`;
}

/**
 * The list of caveats that accompanies an analysis.
 *
 * These are not decoration. They include the horizon's declared limitations,
 * the provider's data gaps and anything the modules could not resolve - a
 * report without them would look more certain than it is.
 */
export function notes(warnings, options = {}) {
  const list = (warnings ?? []).filter(Boolean);
  if (!list.length && !options.emptyText) return '';
  if (!list.length) {
    return `<div class="note"><span class="note__icon" aria-hidden="true">✓</span>
      <span>${esc(options.emptyText)}</span></div>`;
  }
  const limit = options.limit ?? warnings?.length ?? list.length;
  return `<div class="notes">${list
    .slice(0, limit)
    .map((w) => `<div class="note"><span class="note__icon" aria-hidden="true">•</span><span>${esc(w)}</span></div>`)
    .join('')}${
    list.length > limit
      ? `<div class="note note--muted"><span class="note__icon" aria-hidden="true">+</span><span>${list.length - limit} more</span></div>`
      : ''
  }</div>`;
}

/**
 * A module's individual observations.
 *
 * Grouped by direction because the split between supporting and contradicting
 * evidence is the thing a reader needs to see, and burying it in a flat list
 * would lose it.
 */
export function findings(list) {
  const items = (list ?? []).filter(Boolean);
  if (!items.length) return emptyState('No observations', 'This module had nothing to report.');

  const arrow = { bullish: '<span class="up" title="Supports a bullish reading">▲</span>',
                  bearish: '<span class="down" title="Supports a bearish reading">▼</span>',
                  mixed:   '<span class="flat" title="Mixed">◆</span>',
                  neutral: '<span class="flat" title="Neutral">—</span>' };

  return items
    .map((f) => `
      <div class="finding">
        <span class="finding__dir">${arrow[f.supports] ?? '<span class="flat">·</span>'}</span>
        <div class="finding__body">
          <div class="finding__head">
            <span class="finding__label">${esc(f.label)}</span>
            ${badge(f.state)}
            ${f.detail ? `<span class="finding__detail">${esc(f.detail)}</span>` : ''}
          </div>
          ${f.caveat ? `<p class="finding__caveat">${esc(f.caveat)}</p>` : ''}
        </div>
      </div>`)
    .join('');
}

/**
 * A module section: header with its state, the data, and its warnings.
 *
 * `renderData` receives the section payload and returns the body, so each
 * module can present itself however suits it without this function knowing
 * anything about any of them.
 */
export function moduleSection(section, renderData, options = {}) {
  if (!section || section.available === false) {
    return card(options.title ?? 'Section', emptyState(
      options.absentTitle ?? 'Not available',
      section?.summary || options.absentHint || 'This section did not run for the selected horizon.',
    ));
  }
  return card(options.title ?? section.module, renderData(section), {
    note: (section.warnings ?? []).length ? `${section.warnings.length} caveat(s) — see below` : '',
  });
}

/** A quote block for a symbol header. */
export function quoteHeader(quote, symbol, extra = '') {
  if (!quote || !quote.available) {
    return `<div>
      <h2 class="num">${esc(symbol)}</h2>
      <p class="topbar__sub">Latest price unavailable.</p>
    </div>`;
  }
  const change = fmt.signedPercent(quote.change_pct);
  const cls = fmt.directionClass(quote.change_pct);
  const stale = quote.is_stale
    ? '<span class="badge badge--warn" title="Served from cache after its refresh window elapsed">cached</span>'
    : '';
  const session = quote.market_state
    ? `<span class="badge badge--${quote.market_state === 'OPEN' ? 'bull' : 'muted'}">${esc(quote.market_state)}</span>`
    : '';

  return `<div>
    <h2 class="num">${esc(symbol)}
      <span class="${cls}" style="font-size:var(--fs-md)">${fmt.price(quote.price)}</span>
    </h2>
    <p class="topbar__sub">
      <span class="${cls} num">${change}</span>
      ${quote.previous_close ? `<span class="num"> · prev ${fmt.price(quote.previous_close)}</span>` : ''}
      ${quote.volume ? `<span> · vol ${esc(fmt.compactVolume(quote.volume))}</span>` : ''}
      ${stale} ${session} ${extra}
    </p>
  </div>`;
}

/* ---------------------------------------------------------------- toasts */

let toastHost = null;

export function toast(message, kind = 'info', timeout = 6500) {
  if (!toastHost) toastHost = document.getElementById('toasts');
  if (!toastHost) return;

  const node = document.createElement('div');
  node.className = `toast toast--${kind}`;
  node.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  node.innerHTML = `<span>${esc(message)}</span><button class="toast__close" aria-label="Dismiss">✕</button>`;

  const dismiss = () => node.remove();
  node.querySelector('.toast__close').addEventListener('click', dismiss);
  toastHost.appendChild(node);

  if (timeout) setTimeout(dismiss, timeout);
}

/** Connection indicator in the sidebar footer. */
export function setHealth(state, text) {
  const dot = document.getElementById('health-dot');
  const label = document.getElementById('health-text');
  if (dot) dot.dataset.state = state;
  if (label) label.textContent = text;
}