/**
 * PAPER TRADING - the virtual account.
 *
 * VIRTUAL MONEY. No broker. No Demat account. No real money. Nothing on this page
 * can reach an exchange, and nothing here can be withdrawn.
 *
 * WHAT THIS VIEW IS FOR
 * ---------------------
 * A realistic loop: analyse a stock, read NEXUS's own verdict, take a paper
 * position against a real price, watch the P/L move, and close it. The realism
 * comes from honest bookkeeping - real prices with honest freshness labels, a
 * modelled charge schedule, an explicit slippage assumption - not from a
 * friendly outcome.
 *
 * WHAT IT WILL NOT DO
 * -------------------
 *   - Place an order without an explicit confirmation. Opening the ticket prices
 *     it; only clicking CONFIRM fills it.
 *   - Show a price it does not have. A position whose price could not be fetched
 *     is reported DATA UNAVAILABLE and the account totals are WITHHELD rather
 *     than computed from a partial book, because a portfolio that silently drops
 *     one holding looks smaller than it is.
 *   - Reset itself. RESET PAPER ACCOUNT is behind a confirmation that names what
 *     it deletes.
 *
 * A missing figure renders as a dash with a reason, never as a zero.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import {
  card, dl, emptyState, errorPanel, loadingState, statTile,
} from '../components/ui.js';
import { esc } from '../components/charts.js';
import { dataStatusBadge, openOrderTicket } from '../components/order_ticket.js';
import { session } from '../command/execute.js';

const SYMBOLS = ['RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'SBIN', 'ICICIBANK'];

/** One rupee figure, or a dash with a reason. Never a zero standing in for "unknown". */
function rupees(value, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '<span class="muted">&mdash;</span>';
  }
  return `&#8377;${Number(value).toLocaleString('en-IN', {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  })}`;
}

function shares(value) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '<span class="muted">&mdash;</span>';
  }
  return Number(value).toLocaleString('en-IN');
}

function pnlClass(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return '';
  return Number(value) >= 0 ? 'pos' : 'neg';
}

export function title() { return 'Paper Trading'; }

export function subtitle() {
  return 'Virtual money only. No broker, no Demat account, no real orders.';
}

export async function init() {
  const result = await api.horizons();
  if (!result.ok) return;
  // Nothing is stored here; the view reads what it needs per render. This exists
  // only so the shell's init hook has something valid to call.
}

export async function render(mount) {
  mount.innerHTML = loadingState('Loading the virtual account.');

  const result = await api.paper();
  const account = result?.data?.account;
  // Defensive on purpose: a response that claims `ok` but carries no account is
  // malformed, and this must render a stated failure rather than throw. Without
  // the guard, `account.positions` below threw a TypeError and the view showed an
  // error panel with no explanation of what had actually gone wrong.
  if (!result || !result.ok || !account) {
    mount.innerHTML = card('Paper Trading', errorPanel(
      describeFailure(result),
      result?.message || 'The paper account came back empty.',
      result?.hint || 'The virtual account could not be read from disk.',
    ));
    return;
  }

  mount.innerHTML = `
    ${disclaimerCard(account)}
    ${summaryCard(account)}
    ${positionsCard(account)}
    ${historyCard(account)}
    ${tradeCard()}
  `;

  wire(mount, account);
  applyPrefill(mount, account);
}

/**
 * Open on the stock a command asked for.
 *
 * `execute.js` sets `session.paperPrefill` when someone says "simulate a paper buy
 * for TCS".
 *
 * This OPENS THE TICKET for that stock, which is what the command asked for. It
 * still does not fill anything: `openOrderTicket` renders a priced preview and
 * waits for a click on CONFIRM PAPER BUY. So the path from a spoken command to a
 * real position is
 *
 *     speak -> ticket opens -> a person clicks CONFIRM -> simulated fill
 *
 * and the middle step cannot be skipped by voice. Requiring two clicks instead -
 * prefill, then find and press PAPER BUY - would be marginally safer and much
 * worse to use, with no extra safety gained: the confirmation is the gate, and it
 * is the one that matters.
 */
function applyPrefill(mount, account) {
  const prefill = session.paperPrefill;
  if (!prefill) return;
  session.paperPrefill = null;

  const symbolSelect = mount.querySelector('#paper-symbol');
  const exchangeSelect = mount.querySelector('#paper-exchange');
  const quantityInput = mount.querySelector('#paper-quantity');
  const ticketMount = mount.querySelector('#paper-ticket-mount');

  if (symbolSelect && ![...symbolSelect.options].some((o) => o.value === prefill.symbol)) {
    const option = document.createElement('option');
    option.value = prefill.symbol;
    option.textContent = prefill.symbol;
    symbolSelect.appendChild(option);
  }
  if (symbolSelect) symbolSelect.value = prefill.symbol;
  if (exchangeSelect) exchangeSelect.value = prefill.exchange;
  if (quantityInput) quantityInput.value = prefill.quantity;

  const heading = mount.querySelector('[data-paper-prefill]');
  if (heading) {
    heading.hidden = false;
    heading.textContent = `Ready for a PAPER ${prefill.side.toUpperCase()} of `
      + `${prefill.symbol} (${prefill.exchange}). Review the assumptions below and `
      + 'confirm to simulate the fill. Nothing is placed until you do.';
  }

  if (!ticketMount) return;
  const product = mount.querySelector('#paper-product')?.value || 'intraday';
  openOrderTicket(ticketMount, {
    side: prefill.side,
    symbol: prefill.symbol,
    exchange: prefill.exchange,
    quantity: prefill.quantity,
    product,
    // Links the fill back to whatever NEXUS's own assessment said about this
    // stock, so the trade history records the reading it was taken on.
    analysis_ref: assessmentRef(account, prefill.symbol),
  }, () => { render(mount); });
}

/** A short reference to the current assessment, if there is one for this stock. */
function assessmentRef(account, symbol) {
  const source = session.assessment;
  if (!source || source.symbol !== symbol) return '';
  const verdict = (source.verdict_word ?? '').toLowerCase();
  return verdict ? `${symbol}: ${verdict}` : '';
}

/* -------------------------------------------------------------------------- */

function disclaimerCard(account) {
  // Deliberately impossible to miss. A simulator whose only warning is a grey
  // footnote is a simulator people will mistake for a brokerage screen.
  return `
    <section class="card paper__banner" data-paper-banner>
      <p class="paper__banner-title">PAPER TRADING &mdash; VIRTUAL MONEY</p>
      <p class="paper__banner-body">
        No broker connection. No Demat account. No real-money order execution. No
        deposits and no withdrawals. Prices are real and labelled with how current
        they are; fills, charges and slippage are modelled assumptions. A simulation
        cannot guarantee an outcome.
      </p>
    </section>`;
}

function summaryCard(account) {
  const unpriced = account.unpriced_positions > 0;
  const withheld = unpriced
    ? `<p class="paper__notice">
         ${account.unpriced_positions} open position(s) have no current price, so the
         portfolio total and the return are <strong>withheld</strong> rather than
         computed from an incomplete book. Each position below says which.
       </p>`
    : '';

  return card('Virtual Account', `
    <div class="grid grid--4" data-paper-summary>
      ${statTile('Virtual capital', rupees(account.starting_capital, 0), 'starting capital')}
      ${statTile('Available cash', rupees(account.cash), 'virtual, spendable')}
      ${statTile('Invested value', rupees(account.invested_value), 'cost basis of open positions')}
      ${statTile('Portfolio value', rupees(account.portfolio_value),
    unpriced ? 'withheld - a price is missing' : 'cash plus current value')}
      ${statTile('Realised P/L', `<span class="${pnlClass(account.realised_pnl)}">${rupees(account.realised_pnl)}</span>`,
    'locked in by closed paper trades')}
      ${statTile('Unrealised P/L', `<span class="${pnlClass(account.unrealised_pnl)}">${rupees(account.unrealised_pnl)}</span>`,
    unpriced ? 'withheld - a price is missing' : 'on open positions at current prices')}
      ${statTile('Total P/L', `<span class="${pnlClass(account.total_pnl)}">${rupees(account.total_pnl)}</span>`,
    unpriced ? 'withheld - a price is missing' : 'realised plus unrealised')}
      ${statTile('Return',
    account.total_return_pct === null || account.total_return_pct === undefined
      ? '<span class="muted">&mdash;</span>'
      : `<span class="${pnlClass(account.total_return_pct)}">${fmt.signedPercent(account.total_return_pct)}</span>`,
    'against the starting capital')}
      ${statTile('Open positions', shares(account.open_positions), 'paper holdings')}
      ${statTile('Completed trades', shares(account.completed_trades), 'simulated fills')}
      ${statTile('Simulated slippage',
    `${(Number(account.slippage_rate) * 100).toFixed(4)}%`,
    'adverse fill assumption, stated not hidden')}
    </div>
    ${withheld}
  `);
}

function positionsCard(account) {
  if (!account.positions.length) {
    return card('Paper Portfolio', emptyState(
      'No paper positions open',
      'Virtual capital is ' + `&#8377;${Number(account.starting_capital).toLocaleString('en-IN')}`
      + '. Take a PAPER BUY below, or analyse a stock first and use its verdict.',
    ));
  }

  const rows = account.positions.map((p) => {
    const priced = p.current_value !== null && p.current_value !== undefined;
    return `
      <tr data-paper-position="${esc(p.symbol)}">
        <td>
          <strong>${esc(p.symbol)}</strong>
          <span class="muted">${esc(p.exchange)}</span>
          <br><span class="muted">${esc(p.product)}</span>
        </td>
        <td class="mono">${shares(p.quantity)}</td>
        <td class="mono">${rupees(p.average_entry, 4)}</td>
        <td class="mono">
          ${priced ? rupees(p.current_price) : '<span class="muted">&mdash;</span>'}
          ${priced ? dataStatusBadge(p.data_status, p.data_status_note) : ''}
        </td>
        <td class="mono">${rupees(p.invested_value)}</td>
        <td class="mono">${rupees(p.current_value)}</td>
        <td class="mono ${pnlClass(p.unrealised_pnl)}">${rupees(p.unrealised_pnl)}</td>
        <td class="mono ${pnlClass(p.unrealised_pct)}">
          ${p.unrealised_pct === null || p.unrealised_pct === undefined
    ? '<span class="muted">&mdash;</span>'
    : fmt.signedPercent(p.unrealised_pct)}
        </td>
        <td>
          <button type="button" class="btn btn--small" data-sell="${esc(p.symbol)}"
                  data-exchange="${esc(p.exchange)}">PAPER SELL</button>
        </td>
      </tr>
      ${priced ? '' : `<tr class="paper__unpriced"><td colspan="9">${esc(p.data_status_note)}</td></tr>`}`;
  }).join('');

  return card('Paper Portfolio', `
    <p class="muted">
      Every figure is computed from the stored position and the price shown beside it.
      Nothing here is entered by hand.
    </p>
    <div class="table-wrap">
      <table class="table" data-paper-positions>
        <thead><tr>
          <th>Stock</th><th>Paper qty</th><th>Average entry</th><th>Current price</th>
          <th>Invested value</th><th>Current value</th><th>Unrealised P/L</th>
          <th>Return</th><th></th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`);
}

function historyCard(account) {
  if (!account.completed_trades) {
    return card('Paper Trade History', emptyState(
      'No paper trades yet',
      'Every simulated fill is recorded here with the exact charges and slippage it used.',
    ));
  }

  // Newest first: the question is almost always "what did I just do".
  const trades = [...account.trades].reverse();
  const rows = trades.map((t) => {
    const c = t.charges;
    return `
      <tr data-paper-trade="${esc(t.symbol)}" data-side="${esc(t.side)}">
        <td class="mono">${esc(t.filled_at)}</td>
        <td><strong>${esc(t.symbol)}</strong> <span class="muted">${esc(t.exchange)}</span></td>
        <td><span class="badge badge--${t.side === 'buy' ? 'virtual' : 'cached'}">
          PAPER ${esc(t.side.toUpperCase())}</span></td>
        <td class="mono">${shares(t.quantity)}</td>
        <td class="mono">${rupees(t.reference_price)}</td>
        <td class="mono">${rupees(t.execution_price, 4)}</td>
        <td class="mono">${(Number(t.slippage_rate) * 100).toFixed(4)}%</td>
        <td class="mono">${rupees(t.charges)}</td>
        <td class="mono">${rupees(t.gross_value)}</td>
        <td class="mono">${rupees(t.cash_delta)}</td>
        <td class="mono">${rupees(t.cash_after)}</td>
        <td class="mono">${shares(t.position_after)}</td>
        <td>${dataStatusBadge(t.data_status, t.data_status_note)}</td>
      </tr>`;
  }).join('');

  return card('Paper Trade History', `
    <p class="muted">
      ${account.completed_trades} simulated fill(s). Reference price is what the market
      showed; execution price is what the simulation assumed it filled at, which
      differs by the slippage. Charges are the full modelled total for that side.
    </p>
    <div class="paper__history-controls">
      <label class="field">
        <span class="field__label">Filter by stock</span>
        <input class="input" id="paper-history-symbol" placeholder="TCS" spellcheck="false">
      </label>
      <label class="field">
        <span class="field__label">Filter by side</span>
        <select class="input" id="paper-history-side">
          <option value="">All</option>
          <option value="buy">Buys</option>
          <option value="sell">Sells</option>
        </select>
      </label>
      <button type="button" class="btn" id="paper-history-filter">Apply</button>
      <button type="button" class="btn" id="paper-history-clear">Clear</button>
    </div>
    <p class="muted" id="paper-history-count" data-history-count>
      Showing all ${account.completed_trades} fill(s).
    </p>
    <div class="table-wrap">
      <table class="table" data-paper-history>
        <thead><tr>
          <th>When</th><th>Stock</th><th>Side</th><th>Qty</th>
          <th>Reference</th><th>Execution</th><th>Slippage</th><th>Charges</th>
          <th>Value</th><th>Cash change</th><th>Cash after</th><th>Position after</th>
          <th>Data</th>
        </tr></thead>
        <tbody id="paper-history-body">${rows}</tbody>
      </table>
    </div>`);
}

function tradeCard() {
  return `
    <section class="card paper__trade" data-paper-trade-card>
      <h2 class="card__title">Place a Paper Order</h2>
      <p class="muted">
        Choose a stock, a side and a quantity. NEXUS prices the order first and shows
        you every assumption before anything is filled. Nothing is placed until you
        confirm.
      </p>
      <p class="paper__notice" data-paper-prefill hidden></p>
      <div class="paper__trade-form">
        <label class="field">
          <span class="field__label">Stock</span>
          <select class="input" id="paper-symbol">
            ${SYMBOLS.map((s) => `<option value="${s}">${s}</option>`).join('')}
          </select>
        </label>
        <label class="field">
          <span class="field__label">Exchange</span>
          <select class="input" id="paper-exchange">
            <option value="NSE" selected>NSE</option>
            <option value="BSE">BSE</option>
          </select>
        </label>
        <label class="field">
          <span class="field__label">Product</span>
          <select class="input" id="paper-product">
            <option value="intraday" selected>Intraday</option>
            <option value="delivery">Delivery</option>
          </select>
        </label>
        <label class="field">
          <span class="field__label">Quantity</span>
          <input class="input" id="paper-quantity" type="number" min="1" step="1" value="10">
        </label>
      </div>
      <div class="paper__actions">
        <button type="button" class="btn btn--primary" data-paper-buy>PAPER BUY</button>
        <button type="button" class="btn" data-paper-sell>PAPER SELL</button>
        <button type="button" class="btn btn--danger" data-paper-reset>RESET PAPER ACCOUNT</button>
      </div>
      <div id="paper-ticket-mount"></div>
    </section>`;
}

/* -------------------------------------------------------------------------- */

function wire(mount, account) {
  const ticketMount = mount.querySelector('#paper-ticket-mount');

  const openTicket = async (side, symbol, exchange, quantity, product) => {
    await openOrderTicket(ticketMount, {
      side, symbol, exchange, quantity, product,
    }, () => {
      // Re-render rather than patch. The account totals, the position table and the
      // history all move together after a fill, and a partial patch is how a page
      // ends up showing a new balance beside a stale position.
      render(mount);
    });
  };

  mount.querySelector('[data-paper-buy]')?.addEventListener('click', () => {
    openTicket('buy',
      mount.querySelector('#paper-symbol').value,
      mount.querySelector('#paper-exchange').value,
      Number(mount.querySelector('#paper-quantity').value),
      mount.querySelector('#paper-product').value);
  });

  mount.querySelector('[data-paper-sell]')?.addEventListener('click', () => {
    openTicket('sell',
      mount.querySelector('#paper-symbol').value,
      mount.querySelector('#paper-exchange').value,
      Number(mount.querySelector('#paper-quantity').value),
      mount.querySelector('#paper-product').value);
  });

  mount.querySelectorAll('[data-sell]').forEach((button) => {
    button.addEventListener('click', () => {
      openTicket('sell', button.dataset.sell, button.dataset.exchange, 1,
        mount.querySelector('#paper-product')?.value || 'intraday');
    });
  });

  mount.querySelector('[data-paper-reset]')?.addEventListener('click', async () => {
    // Named in the prompt, because this is the only thing in NEXUS that destroys
    // something the user made.
    const ok = globalThis.confirm(
      'RESET PAPER ACCOUNT\n\n'
      + 'This will permanently delete the current virtual portfolio and paper-trading '
      + 'history.\n\n'
      + 'Starting capital returns to Rs 1,00,000. This cannot be undone.');
    if (!ok) return;
    const result = await api.paperReset();
    if (!result.ok) {
      const host = mount.querySelector('[data-paper-trade-card]');
      host.querySelector('.paper__error')?.remove();
      const error = document.createElement('p');
      error.className = 'paper__error error-panel';
      error.textContent = describeFailure(result) || 'The reset was refused.';
      host.querySelector('.paper__actions')?.before(error);
      return;
    }
    render(mount);
  });

  // History filter. Client-side over the already-loaded log, so filtering cannot
  // quietly rewrite or drop a row - the server's log stays the single record.
  const applyFilter = () => {
    const symbolInput = mount.querySelector('#paper-history-symbol');
    const sideInput = mount.querySelector('#paper-history-side');
    if (!symbolInput || !sideInput) return;
    const wanted = symbolInput.value.trim().toUpperCase();
    const side = sideInput.value;
    const rows = [...mount.querySelectorAll('#paper-history-body tr[data-paper-trade]')];
    let shown = 0;
    let droppedSymbols = new Set();
    rows.forEach((row) => {
      const matchSymbol = !wanted || row.dataset.paperTrade === wanted;
      const matchSide = !side || row.dataset.side === side;
      const visible = matchSymbol && matchSide;
      row.hidden = !visible;
      if (visible) shown += 1;
      if (wanted && !matchSymbol) droppedSymbols.add(row.dataset.paperTrade);
    });
    const count = mount.querySelector('#paper-history-count');
    if (count) {
      const missing = [...droppedSymbols].filter((s) => s === wanted);
      count.textContent = missing.length
        ? `Showing ${shown} of ${rows.length} fill(s). No paper trade for ${wanted}.`
        : `Showing ${shown} of ${rows.length} fill(s).`;
    }
  };

  mount.querySelector('#paper-history-filter')?.addEventListener('click', applyFilter);
  mount.querySelector('#paper-history-clear')?.addEventListener('click', () => {
    const symbolInput = mount.querySelector('#paper-history-symbol');
    const sideInput = mount.querySelector('#paper-history-side');
    if (symbolInput) symbolInput.value = '';
    if (sideInput) sideInput.value = '';
    applyFilter();
  });
}

export function teardown() {}