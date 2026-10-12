/**
 * Portfolio.
 *
 * Positions the user has recorded, valued against a fetched price.
 *
 * WHAT THIS IS NOT
 * ----------------
 * There is no broker connection, and nothing here can place, modify or close a
 * trade. `quantity` and `average_price` are the user's own record. NEXUS
 * computes P/L from those numbers and a price it fetched, and says so.
 *
 * P/L IS SHOWN ONLY WHEN THE PRICE IS KNOWN
 * ------------------------------------------
 * A position whose price could not be fetched reports `pnl: null`. It is
 * rendered as an explicit "no price" badge, and excluded from the portfolio
 * total - with the excluded count stated beside it.
 *
 * That is deliberate. Reporting zero would make an unknown price look exactly
 * like a break-even position, on a page whose whole job is to show whether you
 * are up or down. And excluding it silently would make a total that covers three
 * of four positions look like a complete one.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import { badge, card, dl, emptyState, errorPanel, loadingState, statTile, toast } from '../components/ui.js';

// Served by /api/horizons rather than hardcoded. It used to be a literal here
// AND in watchlist.js - two copies of the same constraint, which is how a floor
// quietly stops being a floor. The fallback matches the shipped default and
// nothing renders before init() finishes.
let REFRESH_FLOOR_SECONDS = 60;

let state = { items: [], totals: {}, errors: {}, limit: 200, lastLoaded: null, timer: null };
let horizons = [];

export function title() { return 'Portfolio'; }

export function subtitle() {
  const t = state.totals ?? {};
  if (!state.lastLoaded) return 'Positions you have recorded';
  const bits = [`${state.items.length} position${state.items.length === 1 ? '' : 's'}`,
                `updated ${fmt.timeOnly(state.lastLoaded)}`];
  if (t.pnl !== null && t.pnl !== undefined) {
    bits.push(`P/L ${fmt.signedPercent(t.pnl_pct)}`);
  } else if (t.unpriced_positions) {
    bits.push(`${t.unpriced_positions} unpriced`);
  }
  return bits.join(' · ');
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
  mount.innerHTML = loadingState('Loading portfolio…');
  await load(mount);
}

async function load(mount, { quiet = false } = {}) {
  if (!quiet) mount.innerHTML = loadingState('Loading portfolio…');
  // The paper account is fetched alongside the recorded portfolio so the paper
  // positions can be SHOWN here too. The two lists are separate and stay separate:
  // one is what the user typed in, the other is what the simulation filled. Merging
  // them would make a recorded position look like a simulated one.
  const [result, paperResult] = await Promise.all([
    api.portfolio(),
    api.paper().catch(() => ({ ok: false })),
  ]);

  if (!result.ok) {
    state.items = [];
    state.totals = {};
    state.lastLoaded = new Date().toISOString();
    mount.innerHTML = addPanel() + paperPanel(paperResult) + errorPanel(
      describeFailure(result), result.message, result.hint,
      `<button class="btn btn--ghost btn--sm" data-action="retry">Try again</button>`,
    );
    wire(mount);
    return;
  }

  state.items = result.data.items ?? [];
  state.totals = result.data.totals ?? {};
  state.errors = result.data.errors ?? {};
  state.limit = result.data.limit ?? 200;
  state.lastLoaded = new Date().toISOString();

  mount.innerHTML = addPanel() + paperPanel(paperResult) + totalsPanel() + tablePanel() + brokerNote();
  wire(mount);
}

/* -------------------------------------------------------------------- paper */

/**
 * The simulated positions, shown next to the recorded ones.
 *
 * This does NOT replace the recorded portfolio above it and does not merge into
 * it. The distinction is the whole point: `Position` rows are claims the user typed
 * in, `PaperPosition` rows are fills a simulation produced against real prices with
 * modelled charges. Collapsing them would let a hand-typed price masquerade as a
 * simulated fill, or the reverse.
 *
 * A figure that could not be computed is a dash with a stated reason, never a zero.
 */
function paperPanel(result) {
  // Read defensively: a response claiming `ok` with no account in it is malformed,
  // and must degrade to a stated "unreadable" rather than throw. See the same
  // guard in views/dashboard.js.
  const account = result?.data?.account;
  if (!result || !result.ok || !account) {
    return card('Paper Trading', `
      <p class="muted" data-paper-summary-error>
        The virtual paper account could not be read just now.
      </p>
      <p class="card__note">
        <a href="#/paper">Open paper trading</a> to try again.
      </p>`, { note: PAPER_NOTE });
  }

  const a = account;
  const money = (v, d = 2) => (v === null || v === undefined
    ? '<span class="muted">&mdash;</span>'
    : `&#8377;${Number(v).toLocaleString('en-IN', {
      minimumFractionDigits: d, maximumFractionDigits: d,
    })}`);
  const cls = (v) => (v === null || v === undefined ? ''
    : (Number(v) >= 0 ? 'pos' : 'neg'));

  const totals = `
    <div class="grid grid--4" data-paper-summary>
      ${statTile('Virtual capital', money(a.starting_capital, 0), 'starting capital')}
      ${statTile('Available cash', money(a.cash), 'virtual, spendable')}
      ${statTile('Total P/L', `<span class="${cls(a.total_pnl)}">${money(a.total_pnl)}</span>`,
    a.unpriced_positions ? 'withheld - a price is missing' : 'realised plus unrealised')}
      ${statTile('Open paper positions', String(a.open_positions), 'simulated')}
    </div>`;

  if (!a.positions.length) {
    return card('Paper Trading', `${totals}
      <p class="muted">No simulated positions are open.</p>`, { note: PAPER_NOTE });
  }

  const rows = a.positions.map((p) => `
    <tr data-paper-position="${esc(p.symbol)}">
      <td>
        <a href="#/analysis/${encodeURIComponent(p.symbol)}/intraday${
      p.exchange === 'BSE' ? '/BSE' : ''
    }"><strong>${esc(p.symbol)}</strong></a>
        <span class="muted">${esc(p.exchange)}</span>
      </td>
      <td class="num">${Number(p.quantity).toLocaleString('en-IN')}</td>
      <td class="num">${money(p.average_entry, 4)}</td>
      <td class="num">${money(p.current_price)}</td>
      <td class="num">${money(p.invested_value)}</td>
      <td class="num">${money(p.current_value)}</td>
      <td class="num ${cls(p.unrealised_pnl)}">${money(p.unrealised_pnl)}</td>
      <td class="num ${cls(p.unrealised_pct)}">${p.unrealised_pct === null
    || p.unrealised_pct === undefined ? '&mdash;'
    : fmt.signedPercent(p.unrealised_pct)}</td>
      <td>${p.data_status === 'live'
    ? '<span class="badge badge--live">LIVE</span>'
    : `<span class="badge badge--${String(p.data_status).replace(/\s+/g, '-')}">`
      + `${esc(String(p.data_status).toUpperCase())}</span>`}</td>
    </tr>`).join('');

  return card('Paper Trading', `
    ${totals}
    <div class="table-wrap">
      <table class="table" data-paper-positions>
        <thead><tr>
          <th>Stock</th><th class="num">Paper qty</th><th class="num">Average entry</th>
          <th class="num">Current price</th><th class="num">Invested value</th>
          <th class="num">Current value</th><th class="num">Unrealised P/L</th>
          <th class="num">Return</th><th>Price</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
    <p class="card__note">
      These are SIMULATED fills against real prices, with modelled charges and a stated
      slippage assumption. They are separate from the recorded positions below, which
      are the ones you entered yourself.
    </p>`, { note: PAPER_NOTE });
}

const PAPER_NOTE = 'VIRTUAL MONEY. No broker, no Demat account, no real orders.';

/* ------------------------------------------------------------------ render */

function addPanel() {
  const options = horizons
    .map((h) => `<option value="${h.key}"${h.key === 'swing' ? ' selected' : ''}>${h.name}</option>`)
    .join('');

  return card('Record a position', `
    <form class="toolbar" style="margin:0;border:none;background:none;padding:0" data-form="add">
      <div class="field">
        <label class="field__label" for="pf-symbol">Symbol</label>
        <input class="input input--symbol" id="pf-symbol" name="symbol"
               placeholder="RELIANCE" spellcheck="false" autocomplete="off" required>
      </div>
      <div class="field">
        <label class="field__label" for="pf-exchange">Exchange</label>
        <select class="input" id="pf-exchange" name="exchange">
          <option value="NSE">NSE</option>
          <option value="BSE">BSE</option>
        </select>
      </div>
      <div class="field">
        <label class="field__label" for="pf-quantity">Quantity</label>
        <input class="input" id="pf-quantity" name="quantity" type="number"
               step="any" min="0" placeholder="10" required>
      </div>
      <div class="field">
        <label class="field__label" for="pf-average">Average price (₹)</label>
        <input class="input" id="pf-average" name="average_price" type="number"
               step="any" min="0" placeholder="1180.50" required>
      </div>
      <div class="field">
        <label class="field__label" for="pf-timeframe">Timeframe</label>
        <select class="input" id="pf-timeframe" name="timeframe">${options}</select>
      </div>
      <div class="toolbar__spacer"></div>
      <button class="btn btn--primary" type="submit">Record</button>
    </form>
  `, {
    note: state.items.length >= state.limit
      ? `The portfolio already holds ${state.limit} positions.`
      : 'Recording the same symbol again adds to the position at a weighted average cost.',
  });
}

function totalsPanel() {
  const t = state.totals ?? {};
  const priced = t.priced_positions ?? 0;
  const unpriced = t.unpriced_positions ?? 0;
  const cls = fmt.directionClass(t.pnl);

  return `<div class="grid grid--4" style="margin-bottom:var(--sp-4)">
    <div class="stat">
      <p class="stat__label">Market value</p>
      <p class="stat__value">${t.market_value != null ? fmt.rupees(t.market_value) : '<span class="badge badge--nodata">no data</span>'}</p>
      <p class="stat__meta">${priced} priced${unpriced ? ` · ${unpriced} unpriced` : ''}</p>
    </div>
    <div class="stat">
      <p class="stat__label">Cost basis</p>
      <p class="stat__value">${t.cost_basis != null ? fmt.rupees(t.cost_basis) : '<span class="badge badge--nodata">no data</span>'}</p>
      <p class="stat__meta">what you recorded paying</p>
    </div>
    <div class="stat">
      <p class="stat__label">Unrealised P/L</p>
      <p class="stat__value ${cls}">${t.pnl != null ? fmt.rupees(t.pnl) : '<span class="badge badge--nodata">no data</span>'}</p>
      <p class="stat__meta">before charges and tax</p>
    </div>
    <div class="stat">
      <p class="stat__label">P/L %</p>
      <p class="stat__value ${cls}">${t.pnl_pct != null ? fmt.signedPercent(t.pnl_pct) : '<span class="badge badge--nodata">no data</span>'}</p>
      <p class="stat__meta">on the positions that could be priced</p>
    </div>
  </div>
  ${unpriced ? `<p class="note note--warn" style="margin-bottom:var(--sp-4)">
    <span class="note__icon" aria-hidden="true">!</span>
    <span>${unpriced} position(s) could not be priced and are EXCLUDED from these totals.
    They are not counted as zero — the totals above do not represent your whole portfolio.</span>
  </p>` : ''}`;
}

function tablePanel() {
  if (!state.items.length) {
    return card('Your positions', emptyState(
      'No positions recorded',
      'Record one above. NEXUS will value it against a live price.',
    ));
  }

  const rows = state.items.map((p) => {
    const cls = fmt.directionClass(p.pnl_pct);
    const failed = p.error !== null && p.error !== undefined;
    return `
      <tr>
        <td>
          <a href="#/analysis/${encodeURIComponent(p.symbol)}/${encodeURIComponent(p.timeframe || 'swing')}${
            p.exchange === 'BSE' ? '/BSE' : ''
          }">
            ${esc(p.symbol)}
          </a>
          <div class="index-row__meta">${esc(p.exchange)}${p.timeframe ? ` · ${esc(horizonName(p.timeframe))}` : ''}</div>
        </td>
        <td class="num">${fmt.num(p.quantity, 0)}</td>
        <td class="num">${fmt.price(p.average_price)}</td>
        <td class="num">
          ${failed
            ? '<span class="badge badge--nodata" title="The data source could not price this position">no price</span>'
            : fmt.price(p.price)}
        </td>
        <td class="num">${failed ? '—' : fmt.rupees(p.market_value)}</td>
        <td class="num ${cls}">${failed ? '—' : fmt.rupees(p.pnl)}</td>
        <td class="num ${cls}">${failed ? '—' : fmt.signedPercent(p.pnl_pct)}</td>
        <td class="num">
          <button class="btn btn--ghost btn--sm" data-remove="${esc(p.symbol)}"
                  data-exchange="${esc(p.exchange)}" title="Remove this position">Remove</button>
        </td>
      </tr>
      ${failed ? `<tr><td colspan="8" style="padding-top:0;border:none">
        <p class="finding__caveat">${esc(p.error)}</p></td></tr>` : ''}`;
  }).join('');

  return card('Your positions', `
    <div class="toolbar" style="margin:0 0 var(--sp-3);border:none;background:none;padding:0">
      <button class="btn btn--ghost" data-action="refresh">Refresh now</button>
      <button class="btn btn--ghost" data-action="auto" aria-pressed="${Boolean(state.timer)}">
        ${state.timer ? `Auto-refresh every ${REFRESH_FLOOR_SECONDS}s — stop` : `Auto-refresh (min ${REFRESH_FLOOR_SECONDS}s)`}
      </button>
      <div class="toolbar__spacer"></div>
      <span class="index-row__meta">${fmt.timeOnly(state.lastLoaded)}</span>
    </div>
    <div class="table-wrap">
      <table class="table">
        <thead><tr>
          <th>Symbol</th><th class="num">Qty</th><th class="num">Avg price</th>
          <th class="num">Price</th><th class="num">Value</th>
          <th class="num">P/L</th><th class="num">P/L %</th><th></th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  `);
}

function brokerNote() {
  return `<p class="disclaimer">
    These positions are recorded by you. NEXUS does not connect to a broker and
    cannot place, modify or close a trade. P/L shown is the difference between a
    fetched price and the average cost you entered — before brokerage, STT, GST and
    tax, none of which are deducted.
  </p>`;
}

/* ------------------------------------------------------------------- wiring */

function wire(mount) {
  mount.querySelector('[data-form="add"]')?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;

    const quantity = Number(form.quantity.value);
    const average = Number(form.average_price.value);

    // Validate before spending a request. The server validates too; this just
    // gives a faster, clearer message for the obvious mistakes.
    if (!Number.isFinite(quantity) || quantity <= 0) {
      toast('Quantity must be greater than zero.', 'warn');
      return;
    }
    if (!Number.isFinite(average) || average <= 0) {
      toast('Average price must be greater than zero — P/L is measured against it.', 'warn');
      return;
    }

    const result = await api.addPosition({
      symbol: form.symbol.value.trim().toUpperCase(),
      exchange: form.exchange.value,
      quantity,
      average_price: average,
      timeframe: form.timeframe.value,
      note: '',
    });

    if (!result.ok) {
      toast(result.message || 'Could not record that position.', 'error', 7000);
      return;
    }
    toast('Position recorded.', 'info', 3000);
    await load(mount, { quiet: true });
  });

  mount.querySelector('[data-action="refresh"]')?.addEventListener('click', async () => {
    stopAuto();
    await load(mount, { quiet: true });
    toast('Portfolio refreshed.', 'info', 2500);
  });

  mount.querySelector('[data-action="auto"]')?.addEventListener('click', () => {
    if (state.timer) stopAuto();
    else state.timer = setInterval(() => load(mount, { quiet: true }), REFRESH_FLOOR_SECONDS * 1000);
    mount.innerHTML = addPanel() + totalsPanel() + tablePanel() + brokerNote();
    wire(mount);
  });

  mount.querySelector('[data-action="retry"]')?.addEventListener('click', () => load(mount));

  mount.querySelectorAll('[data-remove]').forEach((button) => {
    button.addEventListener('click', async () => {
      const result = await api.removePosition(button.dataset.remove, button.dataset.exchange);
      if (!result.ok) {
        toast(result.message || 'Could not remove that position.', 'error');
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

export function teardown() {
  stopAuto();
}

const esc = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

function horizonName(key) {
  return horizons.find((h) => h.key === key)?.name ?? key ?? '—';
}