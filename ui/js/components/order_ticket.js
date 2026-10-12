/**
 * THE PAPER ORDER TICKET
 * ======================
 *
 * VIRTUAL MONEY. There is no broker, no Demat account and no real money behind
 * anything on this screen. A "fill" is a line in a local JSON file.
 *
 * WHY THIS IS TWO STEPS AND NOT ONE
 * ---------------------------------
 * The ticket is priced, shown, and only then confirmed. That is not a
 * confirmation-dialog nicety - it is the only thing standing between a slip and a
 * position, and more importantly it is what makes the displayed numbers provable:
 *
 *   1. `api.paperTicket()` prices the order and writes NOTHING.
 *   2. The dialog shows what the simulation would do, using that response.
 *   3. `api.paperOrder()` re-prices at the price as it is NOW and fills it.
 *
 * Step 3 re-prices on purpose. The dialog may have been open for a minute, and
 * filling at the price from a stale dialog would quietly disagree with the number
 * the user agreed to. The re-price is labelled, so if the price moved they see
 * that it moved.
 *
 * WHAT IS SHOWN
 * -------------
 * Everything the simulation did, with nothing hidden:
 *   - the reference price and HOW CURRENT IT IS (live / delayed / cached /
 *     market closed / data unavailable), because a cached price must never be
 *     shown as a live one;
 *   - the execution price, which differs from the quote BY DESIGN, and why;
 *   - every charge broken out, not one opaque total;
 *   - the cash before and after, and the position before and after;
 *   - the realised P/L a sell would lock in.
 *
 * A missing price is refused by the server and reported here verbatim. The client
 * never invents, defaults or interpolates a price - there is nothing here that
 * could, because the ticket renders whatever the server sent and nothing else.
 */

import { api, describeFailure } from '../api.js';
import { esc, dl, toast } from './ui.js';

/** The words that must appear near every rupee figure. */
const VIRTUAL_BADGE = 'PAPER TRADING &middot; VIRTUAL MONEY';
const NO_REAL_MONEY = 'VIRTUAL ORDER &mdash; NO REAL MONEY';

/**
 * Render a freshness label honestly.
 *
 * `DELAYED` and `CACHED` are the two that matter most, and they are given a
 * distinct class from `live` so the styling cannot blur them together.
 */
export function dataStatusBadge(status, note = '') {
  const known = ['live', 'delayed', 'cached', 'market closed', 'data unavailable'];
  const label = known.includes(status) ? status : 'data unavailable';
  const cls = `badge badge--${label.replace(/\s+/g, '-')}`;
  const title = note ? ` title="${esc(note)}"` : '';
  return `<span class="${cls}" data-status="${esc(label)}"${title}>${esc(label.toUpperCase())}</span>`;
}

/**
 * One charge line from the server's own breakdown.
 *
 * The label names what the charge IS rather than indenting with `&nbsp;`, because
 * `dl()` escapes its keys - an `&nbsp;` indent arrives as a literal `&amp;nbsp;`
 * and shows the reader a fragment of markup. Naming the charge is both correct and
 * more useful than an indent.
 */
function chargeRow(label, value) {
  return [label, `<span class="mono">&#8377;${Number(value).toFixed(2)}</span>`];
}

/**
 * The order body: the full priced preview.
 *
 * Exported because the history view renders the same figures from a stored trade,
 * and two renderers for one set of numbers is two chances to show one thing and
 * mean another.
 */
export function ticketBody(ticket) {
  const isBuy = ticket.side === 'buy';
  const c = ticket.charges || {};
  const rows = [];

  rows.push(['Reference price', `<span class="mono">&#8377;${Number(ticket.reference_price).toFixed(2)}</span> `
    + dataStatusBadge(ticket.data_status, ticket.data_status_note)]);
  rows.push(['Execution price (simulated)',
    `<span class="mono">&#8377;${Number(ticket.execution_price).toFixed(4)}</span>`]);
  rows.push(['Quantity', `<span class="mono">${Number(ticket.quantity).toLocaleString('en-IN')}</span>`]);
  // `order_value` and `gross_value` are the same number under two names, which is
  // a smell; the fallback means a response carrying only one of them still renders
  // a figure instead of a very visible NaN on an order ticket.
  const orderValue = ticket.order_value ?? ticket.gross_value;
  rows.push(['Order value',
    `<span class="mono">&#8377;${Number(orderValue).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>`]);

  rows.push(chargeRow('STT (securities transaction tax)', c.stt));
  rows.push(chargeRow('Brokerage', c.brokerage));
  rows.push(chargeRow('Exchange transaction charges', c.exchange));
  rows.push(chargeRow('SEBI charges', c.sebi));
  rows.push(chargeRow('Stamp duty', c.stamp_duty));
  rows.push(chargeRow('GST', c.gst));
  rows.push(['Simulated transaction costs',
    `<strong class="mono">&#8377;${Number(ticket.charges_total).toFixed(2)}</strong>`]);
  rows.push(['Simulation slippage',
    `<span class="mono">&#8377;${Number(ticket.slippage_rupees).toFixed(2)}</span> `
    + `<span class="muted">(${(Number(ticket.slippage_rate) * 100).toFixed(4)}% adverse fill)</span>`]);

  rows.push([isBuy ? 'Total virtual debit' : 'Net virtual proceeds',
    `<strong class="mono">&#8377;${Number(isBuy ? ticket.total_debit : ticket.net_proceeds)
      .toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>`]);
  rows.push(['Available virtual cash',
    `<span class="mono">&#8377;${Number(ticket.available_cash).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>`]);
  rows.push(['Virtual cash after',
    `<span class="mono">&#8377;${Number(ticket.cash_after).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>`]);

  if (!isBuy) {
    rows.push(['Held quantity',
      `<span class="mono">${Number(ticket.held_quantity).toLocaleString('en-IN')}</span>`]);
    rows.push(['Cost basis removed',
      `<span class="mono">&#8377;${Number(ticket.cost_basis_removed).toFixed(2)}</span>`]);
    rows.push(['Expected realised P/L',
      `<strong class="${Number(ticket.expected_realised_pnl) >= 0 ? 'pos' : 'neg'}">`
      + `&#8377;${Number(ticket.expected_realised_pnl).toFixed(2)}</strong>`]);
  }

  rows.push(['Position after',
    `<span class="mono">${Number(ticket.position_after_quantity).toLocaleString('en-IN')}</span> shares`
    + (Number(ticket.position_after_quantity) > 0
      ? ` at &#8377;${Number(ticket.position_after_average).toFixed(4)}`
      : ' <span class="muted">(closed)</span>')]);

  // Risk is MEASURED or ABSENT. The server sends null rather than a guess when no
  // stop was supplied, and a null is rendered as an explanation, never as a zero.
  if (ticket.estimated_risk_rupees === null || ticket.estimated_risk_rupees === undefined) {
    rows.push(['Estimated risk', '<span class="muted">not measured &mdash; '
      + esc(ticket.estimated_risk_basis || 'no stop was supplied.') + '</span>']);
  } else {
    rows.push(['Estimated risk',
      `<strong class="mono">&#8377;${Number(ticket.estimated_risk_rupees).toFixed(2)}</strong> `
      + `<span class="muted">${esc(ticket.estimated_risk_basis || '')}</span>`]);
  }

  return dl(rows);
}

/** The assumptions, stated in full and in words. */
function assumptionsBlock(ticket) {
  const a = ticket.assumptions || {};
  return `
    <details class="paper__assumptions">
      <summary>Simulation assumptions &mdash; read these before you trade</summary>
      <p class="paper__assumption"><strong>Charges.</strong> ${esc(a.charge_note || '')}</p>
      <p class="paper__assumption"><strong>Slippage.</strong> ${esc(a.slippage_note || '')}</p>
      <p class="paper__assumption"><strong>Product.</strong> ${esc(a.product || '')} &mdash;
        simulated on this product's charge schedule.</p>
      <p class="paper__assumption muted">NEXUS cannot predict a fill, a charge or an
        outcome. Nothing here is a broker's quote and nothing here is a promise.</p>
    </details>`;
}

/**
 * Open the ticket for one order.
 *
 * `mount` is the element to render into. Resolves to `null` if the user walked
 * away, or to the result of the fill if they confirmed.
 *
 * Nothing is placed without a deliberate click on the confirm button, so this
 * function is safe to call from anywhere - including the voice path, where a
 * misheard phrase must not turn into a position.
 */
export async function openOrderTicket(mount, order, onFilled = null) {
  const preview = await api.paperTicket(order);

  // Two guards, not one. A network/API failure is the common case and gets the
  // server's own message. A response that claims `ok: true` but carries NO ticket
  // is a different and more serious failure - and reading `preview.ticket.side`
  // straight through threw a TypeError here, which surfaced as an unhandled
  // rejection and left the page looking broken rather than wrong.
  if (!preview || !preview.ok || !preview.data?.ticket) {
    toast(describeFailure(preview) || preview?.message
      || 'The paper order could not be priced.', 'error');
    return null;
  }

  const ticket = preview.data.ticket;
  const isBuy = ticket.side === 'buy';
  const title = `${isBuy ? 'PAPER BUY' : 'PAPER SELL'} &mdash; ${esc(ticket.symbol)} `
    + `<span class="muted">${esc(ticket.exchange)}</span>`;

  mount.innerHTML = `
    <section class="card paper" data-paper-ticket>
      <header class="card__head">
        <h2 class="card__title">${title}</h2>
        <span class="badge badge--virtual" data-virtual-badge>${VIRTUAL_BADGE}</span>
      </header>

      <p class="paper__no-real" data-no-real-money>${NO_REAL_MONEY}</p>

      <div class="paper__grid">${ticketBody(ticket)}</div>

      ${ticket.warnings && ticket.warnings.length
    ? `<ul class="paper__warnings">${ticket.warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul>`
    : ''}

      ${assumptionsBlock(ticket)}

      <div class="paper__actions">
        <button type="button" class="btn btn--primary"
                data-confirm="${esc(isBuy ? 'buy' : 'sell')}">
          CONFIRM PAPER ${isBuy ? 'BUY' : 'SELL'}
        </button>
        <button type="button" class="btn" data-cancel>Cancel</button>
      </div>
      <p class="paper__fine muted">
        Clicking confirm simulates a fill at the price as it is <em>now</em>, using the
        charges and slippage above. Nothing reaches an exchange. No real money is
        involved, and no outcome is guaranteed.
      </p>
    </section>`;

  const host = mount.querySelector('[data-paper-ticket]') || mount;

  return new Promise((resolve) => {
    const finish = (value) => {
      host.innerHTML = '';
      resolve(value);
    };

    host.querySelector('[data-cancel]')?.addEventListener('click', () => finish(null));

    host.querySelector('[data-confirm]')?.addEventListener('click', async () => {
      const button = host.querySelector('[data-confirm]');
      // Disabled, not removed: the button stays visible so the layout does not
      // jump, and a double click cannot produce two fills.
      button.disabled = true;
      button.textContent = 'Filling at the current price...';

      const result = await api.paperOrder(order);
      if (!result.ok) {
        button.disabled = false;
        button.textContent = `CONFIRM PAPER ${isBuy ? 'BUY' : 'SELL'}`;
        host.querySelector('.paper__error')?.remove();
        const error = document.createElement('p');
        error.className = 'paper__error error-panel';
        error.setAttribute('data-paper-error', '');
        error.textContent = describeFailure(result) || 'The paper order was refused.';
        host.querySelector('.paper__actions')?.before(error);
        return;
      }

      if (typeof onFilled === 'function') onFilled(result);
      finish(result);
      return undefined;
    });
  });
}

export default { openOrderTicket, ticketBody, dataStatusBadge };