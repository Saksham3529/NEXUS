/**
 * Dashboard.
 *
 * What someone wants on opening NEXUS: is the market open, which way is it
 * leaning, and how are the main names doing. Nothing that requires a decision.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import { badge, card, emptyState, errorPanel, loadingState, notes, statTile } from '../components/ui.js';
// `esc` is the HTML escaper, exported by charts.js and shared by ui.js. It was
// used in this file from Phase 4 but never imported, so every render threw
// `ReferenceError: esc is not defined` and the view never drew. Static checks
// cannot see this - `node --check` validates syntax, not unresolved references,
// and a function body is never executed - so it survived nine phases until it
// was opened in a browser. See tests/frontend/check_render.mjs, which actually
// renders each view and would have failed on it.
import { esc } from '../components/charts.js';

const HEADLINES = ['RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'ICICIBANK', 'SBIN'];

export function title() { return 'Dashboard'; }

export function subtitle() { return 'Market overview and headline movements'; }

export async function render(mount) {
  mount.innerHTML = loadingState('Loading market overview…');

  const [contextResult, quotes, paperResult] = await Promise.all([
    api.context(),
    Promise.all(HEADLINES.map((symbol) => api.quote(symbol))),
    // The paper account is fetched in the same batch, so the summary adds no extra
    // round trip. A failure here must not break the dashboard - it is one section,
    // and the market overview is the point of this page.
    api.paper().catch((e) => ({ ok: false, message: String(e) })),
  ]);

  const rows = quotes
    .map((result, i) => ({ symbol: HEADLINES[i], result }))
    .filter((row) => row.result.ok);

  const failures = quotes.length - rows.length;

  mount.innerHTML = `
    ${contextBlock(contextResult)}
    ${paperBlock(paperResult)}
    ${headlineBlock(rows, failures)}
    ${aboutBlock()}
  `;
}

/**
 * The virtual paper account, in six figures.
 *
 * Deliberately small: this is a dashboard, and the paper view carries the detail.
 *
 * Two honesty rules it must not break:
 *   - A figure that could not be computed renders as a dash, never as zero. An
 *     open position with no current price withholds the portfolio total and the
 *     return rather than reporting a number derived from a partial book.
 *   - The badge says VIRTUAL on the same line as the cash. A balance with no label
 *     beside it could be mistaken for a brokerage balance.
 */
function paperBlock(result) {
  // `data.account` is read defensively. A response that claims `ok` but carries no
  // account is a malformed response, and rendering it must degrade to "unreadable"
  // rather than throw - which is exactly what happened when this view was first
  // handed a stubbed `{ ok: true }` with no body.
  const account = result?.data?.account;
  if (!result || !result.ok || !account) {
    return card('Paper Trading', `
      <p class="muted" data-paper-summary-error>
        The virtual account could not be read, so no figures are shown.
      </p>`, {
      note: 'VIRTUAL MONEY. No broker, no Demat account, no real orders.',
    });
  }

  const a = account;
  const unpriced = a.unpriced_positions > 0;
  const money = (v, digits = 2) => (v === null || v === undefined
    ? '<span class="muted">&mdash;</span>'
    : `&#8377;${Number(v).toLocaleString('en-IN', {
      minimumFractionDigits: digits, maximumFractionDigits: digits,
    })}`);
  const cls = (v) => (v === null || v === undefined ? ''
    : (Number(v) >= 0 ? 'pos' : 'neg'));

  return card('Paper Trading', `
    <div class="grid grid--4" data-paper-summary>
      ${statTile('Virtual capital', money(a.starting_capital, 0), 'starting capital')}
      ${statTile('Available cash', money(a.cash), 'virtual, spendable')}
      ${statTile('Portfolio value', money(a.portfolio_value),
    unpriced ? 'withheld - a price is missing' : 'cash plus current value')}
      ${statTile(`Total P/L <span class="badge badge--virtual">VIRTUAL</span>`,
    `<span class="${cls(a.total_pnl)}">${money(a.total_pnl)}</span>`,
    unpriced ? 'withheld - a price is missing' : 'realised plus unrealised')}
      ${statTile('Return',
    a.total_return_pct === null || a.total_return_pct === undefined
      ? '<span class="muted">&mdash;</span>'
      : `<span class="${cls(a.total_return_pct)}">${fmt.signedPercent(a.total_return_pct)}</span>`,
    'against the starting capital')}
      ${statTile('Open positions', String(a.open_positions), 'paper holdings')}
    </div>
    ${unpriced ? `<p class="card__note">${a.unpriced_positions} open position(s) have no
      current price, so the portfolio total and the return are withheld rather than
      computed from an incomplete book.</p>` : ''}
    <p class="card__note">
      <a href="#/paper">Open paper trading</a> &mdash; virtual money only. No broker,
      no Demat account, no real orders, no deposits or withdrawals.
    </p>`, {
    note: `${a.completed_trades} simulated fill(s) recorded. Nothing here is advice.`,
  });
}

function contextBlock(result) {
  if (!result.ok) {
    return card('Market Context', errorPanel(
      describeFailure(result),
      result.message,
      result.hint || 'Individual stock analysis still works without it.',
    ));
  }

  const d = result.data;
  const indices = Object.entries(d.indices ?? {});

  if (!indices.length) {
    return card('Market Context', emptyState(
      'No index data available',
      'A stock signal with no market context is unconfirmed by the broader market. ' +
      'This is NOT the same as a neutral market.',
    ));
  }

  const tiles = indices.map(([alias, index]) => {
    const cls = fmt.directionClass(index.change_pct);
    return `<div class="stat">
      <p class="stat__label">${esc(index.name)}</p>
      <p class="stat__value ${cls}">${fmt.num(index.last, 2)}</p>
      <p class="stat__meta">
        <span class="${cls}">${fmt.signedPercent(index.change_pct)}</span>
        ${badge(index.trend)}
      </p>
    </div>`;
  }).join('');

  return card('Market Context', `
    <div class="grid grid--4" style="margin-bottom:var(--sp-3)">
      <div class="stat">
        <p class="stat__label">Overall direction</p>
        <p class="stat__value" style="font-size:var(--fs-xl)">${badge(marketDirection(indices))}</p>
      </div>
      ${tiles}
    </div>
    ${notes(d.notes, { emptyText: 'Full context available for every index.' })}
  `, { note: `Index level and change only. Breadth, advance/decline and sector rotation are not available from this source — see the limitations.` });
}

function marketDirection(indices) {
  const trends = indices.map(([, i]) => i.trend).filter(Boolean);
  if (!trends.length) return 'insufficient data';
  const bulls = trends.filter((t) => t === 'bullish').length;
  const bears = trends.filter((t) => t === 'bearish').length;
  if (bulls && !bears) return 'bullish';
  if (bears && !bulls) return 'bearish';
  if (bulls && bears) return 'mixed';
  return 'sideways';
}

function headlineBlock(rows, failures) {
  if (!rows.length) {
    return card('Headline Movements', emptyState(
      'No prices available',
      'The data source could not be reached, or every symbol failed.',
    ));
  }

  const body = rows.map(({ symbol, result }) => {
    const q = result.data.quote;
    const cls = fmt.directionClass(q.change_pct);
    return `
      <tr>
        <td>
          <a href="#/analysis/${symbol}/swing">${esc(symbol)}</a>
        </td>
        <td class="num ${cls}">${fmt.price(q.price)}</td>
        <td class="num ${cls}">${fmt.signedPercent(q.change_pct)}</td>
        <td class="num">${q.volume ? fmt.compactVolume(q.volume) : '—'}</td>
        <td>${q.is_stale ? '<span class="badge badge--warn">cached</span>' : badge(q.market_state ?? '—', 'muted')}</td>
      </tr>`;
  }).join('');

  return card('Headline Movements', `
    <div class="table-wrap">
      <table class="table">
        <thead><tr>
          <th>Symbol</th><th class="num">Price</th><th class="num">Change</th>
          <th class="num">Volume</th><th>Session</th>
        </tr></thead>
        <tbody>${body}</tbody>
      </table>
    </div>
    ${failures ? `<p class="card__note">${failures} symbol(s) could not be loaded and are omitted rather than shown as zero.</p>` : ''}
  `, {
    note: 'Prices refresh on request, not on a timer. Click a symbol to analyse it.',
  });
}

function aboutBlock() {
  return card('What NEXUS does here', `
    <p style="color:var(--text-muted)">
      NEXUS analyses Indian equities across five horizons — jobbing, intraday,
      swing, positional and long-term. Selecting a horizon changes which analysis
      runs, which data is needed, and what is stated as a limitation.
    </p>
    <p style="color:var(--text-muted)">
      Every reading is generated from price and financial data. Where something is
      unavailable it is reported as unavailable rather than estimated, and every
      report carries its own caveats.
    </p>
    <p class="disclaimer" style="margin-top:var(--sp-3)">
      Nothing in NEXUS is investment advice. Candlestick patterns are context, not
      prediction, and historical behaviour does not predict future prices.
    </p>
  `);
}