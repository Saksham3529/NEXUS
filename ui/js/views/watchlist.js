/**
 * Watchlist.
 *
 * A tracked list of symbols with price, change and the horizon each is being
 * watched at.
 *
 * REFRESH POLICY - WHY THERE IS NO POLLING LOOP
 * --------------------------------------------
 * Nothing here refreshes on a timer by default, and that is a deliberate design
 * decision rather than an omission:
 *
 *   * a free data source is rate-limited, and polling a watchlist every second
 *     will earn that limit and then start failing for reasons unrelated to the
 *     user's actual request;
 *   * a 4 GB laptop with integrated graphics spends real time and power
 *     repainting a table nobody is looking at;
 *   * prices do not meaningfully change between polls at this scale.
 *
 * So refresh is manual, and the optional timer has a hard floor of 60 seconds.
 * The floor is enforced here in code rather than left to the label, because a
 * control that says "60s" and fires every 5s is worse than no control.
 *
 * A stale row is labelled as stale, and a symbol whose price could not be
 * fetched shows the reason rather than a zero.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import { badge, card, emptyState, errorPanel, loadingState, toast } from '../components/ui.js';

// The floor is SERVED, not hardcoded. It used to be a literal in this file and
// in portfolio.js, which is how a constraint ends up 60 in one place and 5 in
// the other after someone edits only the file they were reading. The server
// enforces the same number in config, so there is one value and two consumers.
//
// The literal below is only what to use if /api/horizons has not answered yet.
// It matches the shipped default, and nothing renders until init() completes.
let REFRESH_FLOOR_SECONDS = 60;

let state = { items: [], errors: {}, limit: 50, lastLoaded: null, timer: null, seconds: 0 };
let horizons = [];

export function title() { return 'Watchlist'; }
export function subtitle() {
  const count = state.items.length;
  if (!state.lastLoaded) return 'Symbols you are tracking';
  const stamp = fmt.timeOnly(state.lastLoaded);
  const stale = state.items.filter((i) => i.is_stale).length;
  return `${count} symbol${count === 1 ? '' : 's'} · updated ${stamp}`
    + (stale ? ` · ${stale} cached` : '');
}

export async function init() {
  const result = await api.horizons();
  if (result.ok) {
    horizons = result.data.horizons;
    if (Number.isFinite(result.data.refresh_floor_seconds)) {
      REFRESH_FLOOR_SECONDS = result.data.refresh_floor_seconds;
    }
  }
}

export async function render(mount) {
  mount.innerHTML = loadingState('Loading watchlist…');
  await load(mount);
}

async function load(mount, { quiet = false } = {}) {
  if (!quiet) mount.innerHTML = loadingState('Loading watchlist…');
  const result = await api.watchlist();

  if (!result.ok) {
    state.items = [];
    state.lastLoaded = new Date().toISOString();
    mount.innerHTML = addPanel() + errorPanel(
      describeFailure(result), result.message, result.hint,
      `<button class="btn btn--ghost btn--sm" data-action="retry">Try again</button>`,
    );
    wire(mount);
    return;
  }

  state.items = result.data.items ?? [];
  state.errors = result.data.errors ?? {};
  state.limit = result.data.limit ?? 50;
  state.lastLoaded = new Date().toISOString();

  mount.innerHTML = addPanel() + listPanel() + policyNote();
  wire(mount);
}

/* ------------------------------------------------------------------ render */

function addPanel() {
  const options = horizons
    .map((h) => `<option value="${h.key}"${h.key === 'swing' ? ' selected' : ''}>${fmt0(h.name)}</option>`)
    .join('');

  return card('Add a symbol', `
    <form class="toolbar" style="margin:0;border:none;background:none;padding:0" data-form="add">
      <div class="field">
        <label class="field__label" for="wl-symbol">Symbol</label>
        <input class="input input--symbol" id="wl-symbol" name="symbol"
               placeholder="RELIANCE" spellcheck="false" autocomplete="off" required>
      </div>
      <div class="field">
        <label class="field__label" for="wl-exchange">Exchange</label>
        <select class="input" id="wl-exchange" name="exchange">
          <option value="NSE">NSE</option>
          <option value="BSE">BSE</option>
        </select>
      </div>
      <div class="field">
        <label class="field__label" for="wl-horizon">Watch at horizon</label>
        <select class="input" id="wl-horizon" name="horizon">${options}</select>
      </div>
      <div class="toolbar__spacer"></div>
      <button class="btn btn--primary" type="submit">Add</button>
    </form>
  `, {
    note: state.items.length >= state.limit
      ? `The watchlist is full at ${state.limit} symbols. Remove one before adding another.`
      : `${state.items.length} of ${state.limit} symbols.`,
  });
}

function listPanel() {
  if (!state.items.length) {
    return card('Your watchlist', emptyState(
      'Nothing tracked yet',
      'Add a symbol above, or press the search button at the top to add one from anywhere.',
    ));
  }

  const rows = state.items.map((item) => {
    const cls = fmt.directionClass(item.change_pct);
    const failed = item.error !== null && item.error !== undefined;
    return `
      <tr>
        <td>
          <a href="#/analysis/${encodeURIComponent(item.symbol)}/${encodeURIComponent(item.horizon)}${
            // The exchange travels in the URL. Without this a saved BSE listing
            // re-opened as an NSE one, which for a scrip code is a different
            // security rather than a cosmetic difference.
            item.exchange === 'BSE' ? '/BSE' : ''
          }">
            ${esc(item.symbol)}
          </a>
          <div class="index-row__meta">${esc(item.exchange)}</div>
        </td>
        <td class="num">
          ${failed
            ? '<span class="badge badge--nodata" title="The data source could not price this symbol">no price</span>'
            : fmt.price(item.price)}
        </td>
        <td class="num ${cls}">${failed ? '—' : fmt.signedPercent(item.change_pct)}</td>
        <td>${failed ? badge('unavailable', 'nodata') : badge(item.market_state ?? '—', 'muted')}</td>
        <td>${item.is_stale ? badge('cached', 'warn') : ''}</td>
        <td><a href="#/analysis/${encodeURIComponent(item.symbol)}/${encodeURIComponent(item.horizon)}${
          item.exchange === 'BSE' ? '/BSE' : ''
        }">${esc(horizonName(item.horizon))}</a></td>
        <td class="num">
          <button class="btn btn--ghost btn--sm" data-remove="${esc(item.symbol)}"
                  data-exchange="${esc(item.exchange)}" title="Remove from watchlist">Remove</button>
        </td>
      </tr>
      ${failed ? `<tr><td colspan="7" style="padding-top:0;border:none">
        <p class="finding__caveat">${esc(item.error)}</p></td></tr>` : ''}`;
  }).join('');

  const errored = Object.keys(state.errors).length;
  const timerOn = Boolean(state.timer);

  return card('Your watchlist', `
    <div class="toolbar" style="margin:0 0 var(--sp-3);border:none;background:none;padding:0">
      <button class="btn btn--ghost" data-action="refresh">Refresh now</button>
      <button class="btn btn--ghost" data-action="auto" aria-pressed="${timerOn}">
        ${timerOn ? `Auto-refresh every ${REFRESH_FLOOR_SECONDS}s — stop` : `Auto-refresh (min ${REFRESH_FLOOR_SECONDS}s)`}
      </button>
      <div class="toolbar__spacer"></div>
      <span class="index-row__meta">${fmt.timeOnly(state.lastLoaded)}</span>
    </div>
    <div class="table-wrap">
      <table class="table">
        <thead><tr>
          <th>Symbol</th><th class="num">Price</th><th class="num">Change</th>
          <th>Session</th><th>Freshness</th><th>Horizon</th><th></th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  `, {
    note: errored
      ? `${errored} symbol(s) could not be priced and are shown without a price. They are not shown as zero.`
      : 'Prices refresh on request, not on a timer.',
  });
}

function policyNote() {
  if (!state.timer) return '';
  return `<p class="disclaimer">
    Auto-refresh is on, at the floor of one refresh every ${REFRESH_FLOOR_SECONDS} seconds.
    NEXUS will not poll faster than this: a free data source is rate-limited, and
    repainting this table faster than prices change costs battery and tells you
    nothing.
  </p>`;
}

/* ------------------------------------------------------------------- wiring */

function wire(mount) {
  mount.querySelector('[data-form="add"]')?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const symbol = form.symbol.value.trim().toUpperCase();
    if (!symbol) return;

    const result = await api.addWatchlist({
      symbol,
      exchange: form.exchange.value,
      horizon: form.horizon.value,
    });

    if (!result.ok) {
      toast(result.message || 'Could not add that symbol.', 'error');
      return;
    }
    toast(`${symbol} added to the watchlist.`, 'info', 3500);
    await load(mount, { quiet: true });
  });

  mount.querySelector('[data-action="refresh"]')?.addEventListener('click', async () => {
    stopAuto();
    await load(mount, { quiet: true });
    toast('Watchlist refreshed.', 'info', 2500);
  });

  mount.querySelector('[data-action="auto"]')?.addEventListener('click', () => {
    if (state.timer) {
      stopAuto();
    } else {
      state.timer = setInterval(() => load(mount, { quiet: true }), REFRESH_FLOOR_SECONDS * 1000);
    }
    const panel = mount.querySelector('.card:nth-of-type(2)');
    if (panel) {
      mount.innerHTML = addPanel() + listPanel() + policyNote();
      wire(mount);
    }
  });

  mount.querySelector('[data-action="retry"]')?.addEventListener('click', () => load(mount));

  mount.querySelectorAll('[data-remove]').forEach((button) => {
    button.addEventListener('click', async () => {
      const result = await api.removeWatchlist(button.dataset.remove, button.dataset.exchange);
      if (!result.ok) {
        toast(result.message || 'Could not remove that symbol.', 'error');
        return;
      }
      toast(`${button.dataset.remove} removed.`, 'info', 2500);
      await load(mount, { quiet: true });
    });
  });
}

function stopAuto() {
  if (state.timer) {
    clearInterval(state.timer);
    state.timer = null;
  }
}

/** Tear down the timer when navigating away, so it cannot outlive the view. */
export function teardown() {
  stopAuto();
}

const esc = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

const fmt0 = (value) => String(value ?? '');

function horizonName(key) {
  return horizons.find((h) => h.key === key)?.name ?? key ?? '—';
}