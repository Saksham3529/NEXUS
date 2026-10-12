/**
 * Trade Setup view.
 *
 * Shows the analytical scenario for one symbol at one horizon: entry zone,
 * stop zone, targets, risk/reward and the conditions that would have to hold.
 *
 * WHAT THIS VIEW IS FOR, AND WHAT IT REFUSES TO BE
 * ------------------------------------------------
 * The temptation with a screen like this is to make it look like a ticket to
 * trade. It is not one, and the layout is built to make that obvious rather
 * than to work against it:
 *
 * 1. **The stop is never presented as a floor.** The words "guaranteed",
 *    "sure" and "risk free" do not appear anywhere in NEXUS. Every stop is
 *    labelled as a level the market may trade through, and the gap caveat is
 *    repeated next to the number rather than filed at the bottom.
 *
 * 2. **The headline risk/reward is the pessimistic one** - to the nearest
 *    structural level price has actually reacted at. The optimistic R ladder is
 *    shown beside it, clearly marked as a plan rather than an expectation.
 *
 * 3. **"Insufficient data" gets a full panel, not an empty box.** A stock with
 *    no support below it has no long setup to describe. Saying so is the useful
 *    answer; drawing a plausible line would be the failure.
 *
 * 4. **Position sizing is arithmetic, shown with its own caveat** next to it.
 *    It answers "how much capital would this risk", never "how much should I buy".
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import {
  badge, card, dl, emptyState, errorPanel, loadingState, notes, statTile, toast, valueOrDash,
} from '../components/ui.js';

const INTERVALS = { jobbing: '5m', intraday: '15m', swing: '1d', positional: '1d', long_term: '1wk' };

// ONE UNIT, USED EVERYWHERE
// -------------------------
// `riskPct` is a FRACTION of capital: 0.02 means 2%. That is the unit
// `config.RISK_PER_TRADE_PCT`, every horizon's `risk_per_trade_pct`, the
// `risk_pct` query parameter and `analysis/setup.py`'s position sizing all use.
//
// It is deliberately NOT a percentage here. An earlier version labelled the field
// "(%)", accepted 0.1-10 and divided by 100 on the way out, which meant a typed
// 0.02 reached the server as 0.0002 - two hundred times smaller than intended,
// and a typed 2 became 0.02. One field, two meanings, and nothing said so.
// The field now takes the same fraction the server takes and sends it unchanged.
const DEFAULTS = { account: 100000, riskPct: 0.02, exchange: 'NSE', horizon: 'swing' };

let horizons = [];
let current = { symbol: '', ...DEFAULTS };

export async function init() {
  const result = await api.horizons();
  horizons = result.ok ? result.data.horizons : [];
}

/** Parse `#/setup/RELIANCE/swing` into view state. */
export function parseRoute(segments) {
  // The exchange is an optional FOURTH segment, so a BSE scrip code chosen from
  // search stays a BSE listing all the way to the setup screen.
  const [symbol, horizon, exchange] = segments;
  // `current` is spread FIRST, deliberately.
  //
  // The capital and risk figures are not in the route - they are user choices
  // held in module state. Returning only the route-derived keys replaced
  // `current` wholesale and dropped them, so `account` and `riskPct` became
  // undefined, `undefined / 100` evaluated to NaN, and NaN was sent as
  // `risk_pct`. The server rejected every single Trade Setup request with
  // "risk_pct must be between 0 and 0.10", so this screen failed on every load.
  //
  // A throw-check cannot see this: the view handles the failure gracefully and
  // renders an error panel. It was found by rendering against the live server.
  return {
    ...current,
    symbol: (symbol ?? '').toUpperCase(),
    // An explicit segment wins; otherwise the current exchange is kept, exactly as
    // before this route grew a fourth segment.
    exchange: (exchange === 'BSE' || exchange === 'bse') ? 'BSE'
      : (current.exchange || DEFAULTS.exchange),
    horizon: horizons.some((h) => h.key === horizon) ? horizon
      : (current.horizon || DEFAULTS.horizon),
  };
}

export function title() {
  return current.symbol ? `${current.symbol} — Trade Setup` : 'Trade Setup';
}

export function subtitle() {
  const horizon = horizons.find((h) => h.key === current.horizon);
  if (!horizon) return 'Select a symbol and a horizon';
  return `${horizon.description} · ${horizon.interval} bars · ${horizon.holding_period}`;
}

export function navigate(symbol, horizon) {
  const next = {
    symbol: (symbol || '').toUpperCase(),
    exchange: current.exchange,
    horizon: horizon || current.horizon,
  };
  if (next.symbol === current.symbol && next.horizon === current.horizon) return;
  current = next;
  location.hash = `/setup${next.symbol ? `/${next.symbol}` : ''}/${next.horizon}`;
}

/* ------------------------------------------------------------------ render */

export async function render(mount, segments) {
  current = parseRoute(segments);

  if (!current.symbol) {
    mount.innerHTML = toolbar()
      + card('Choose a stock', emptyState(
        'Enter a symbol to begin',
        'Use the search box above, or pick one of these.',
      ))
      + `<div class="grid grid--4">
          ${['RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'ICICIBANK', 'SBIN', 'ITC', 'BHARTIARTL']
            .map((s) => `<button class="btn btn--ghost" data-symbol="${s}">${s}</button>`)
            .join('')}
        </div>`;
    wireToolbar(mount);
    mount.querySelectorAll('[data-symbol]').forEach((button) => {
      button.addEventListener('click', () => navigate(button.dataset.symbol));
    });
    return;
  }

  mount.innerHTML = toolbar() + loadingState(`Building the ${current.symbol} scenario…`);
  wireToolbar(mount);

  // Both requests go out together. The probability call is measured from the same
  // cached frame the setup is, so it costs one extra indicator pass rather than
  // another download, and waiting for them in sequence would add its latency to
  // the screen for no reason.
  const [result, evidence] = await Promise.all([
    api.setup(
      current.symbol, current.exchange, current.horizon,
      current.account, current.riskPct,
    ),
    api.probability(current.symbol, current.exchange, current.horizon),
  ]);

  if (!result.ok) {
    mount.innerHTML = toolbar()
      + errorPanel(
        describeFailure(result),
        result.message,
        result.hint,
        `<button class="btn btn--ghost btn--sm" data-action="retry">Try again</button>`,
      );
    wireToolbar(mount);
    return;
  }

  const setup = result.data;
  mount.innerHTML = toolbar()
    + (setup.available
      ? `<div class="grid grid--sidebar">
           <div>${leftColumn(setup)}</div>
           <div>${rightColumn(setup)}</div>
         </div>`
      : declined(setup))
    + probabilityBlock(evidence)
    + `<p class="disclaimer">${esc(setup.disclaimer ?? 'Research only. Not investment advice.')}</p>`;

  wireToolbar(mount);
}

function leftColumn(setup) {
  return [levelsBlock(setup), targetsBlock(setup)].join('');
}

function rightColumn(setup) {
  return [rewardBlock(setup), sizingBlock(setup), conditionsBlock(setup),
    warningsBlock(setup)].join('');
}

/* ----------------------------------------------------------------- toolbar */

function toolbar() {
  return `<div class="toolbar">
    <div class="field">
      <label class="field__label" for="symbol-input">Symbol</label>
      <input class="input input--symbol" id="symbol-input" value="${esc(current.symbol)}"
             placeholder="RELIANCE" spellcheck="false" autocomplete="off">
    </div>
    <div class="field">
      <span class="field__label">Horizon</span>
      <div class="segmented" role="group" aria-label="Market horizon">
        ${horizons.map((h) => `
          <button data-horizon="${h.key}" class="${h.key === current.horizon ? 'is-active' : ''}"
                  title="${esc(h.description)}">${esc(h.name)}</button>`).join('')}
      </div>
    </div>
    <div class="field">
      <label class="field__label" for="account-input">Capital (₹)</label>
      <input class="input" id="account-input" type="number" min="1" step="1000"
             value="${current.account}" inputmode="numeric">
    </div>
    <div class="field">
      <label class="field__label" for="risk-input">Risk per trade</label>
      <input class="input" id="risk-input" type="number" min="0.001" max="0.10"
             step="0.005" value="${esc(current.riskPct)}" inputmode="decimal">
    </div>
    <div class="toolbar__spacer"></div>
    <button class="btn btn--primary" data-action="analyse">Build setup</button>
  </div>
  <p class="toolbar__note">
    Risk per trade is a FRACTION of capital: <strong>0.02 means 2%</strong>. It is sent
    to the server exactly as typed, because the server, the horizons and the
    position-sizing arithmetic all use the same fraction. It must be above 0 and at
    most 0.10; beyond a tenth of your capital in one trade, the arithmetic stops
    being risk control.
    <br><br>
    Capital and risk are used only for the position-size arithmetic. NEXUS holds no
    money, connects to no broker and cannot place an order.
  </p>`;
}

function wireToolbar(mount) {
  const symbolInput = mount.querySelector('#symbol-input');
  const accountInput = mount.querySelector('#account-input');
  const riskInput = mount.querySelector('#risk-input');

  const go = () => {
    const symbol = (symbolInput?.value ?? '').trim().toUpperCase();
    if (!symbol) {
      toast('Enter a symbol first.', 'warn');
      symbolInput?.focus();
      return;
    }
    // Read the sizing inputs but keep them local to this view. They are not
    // persisted anywhere, because a stored "risk per trade" would outlive the
    // reasoning behind it.
    const account = Number(accountInput?.value);
    const risk = Number(riskInput?.value);
    if (!Number.isFinite(account) || account <= 0) {
      toast('Enter a capital amount greater than zero.', 'warn');
      accountInput?.focus();
      return;
    }
    // The same bound the server enforces, so the user is told here rather than
    // being sent a request that comes back as an error panel. The unit is a
    // FRACTION and is passed through untouched - see the note under the field.
    if (!Number.isFinite(risk) || !(risk > 0 && risk <= 0.10)) {
      toast('Risk per trade must be more than 0 and at most 0.10 (10%).', 'warn', 7000);
      riskInput?.focus();
      return;
    }
    current.account = account;
    current.riskPct = risk;
    navigate(symbol, current.horizon);
  };

  mount.querySelector('[data-action="analyse"]')?.addEventListener('click', go);
  mount.querySelector('[data-action="retry"]')?.addEventListener('click', go);
  symbolInput?.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
  mount.querySelectorAll('[data-horizon]').forEach((button) => {
    button.addEventListener('click', () => navigate(current.symbol, button.dataset.horizon));
  });
}

/* ------------------------------------------------------------------ blocks */

/**
 * The refusal panel.
 *
 * `state` carries the actual reason the setup could not be built - "mixed" means
 * the trend is unresolved, which is a different fact from "no levels found" and
 * the user needs to be able to tell them apart.
 */
function declined(setup) {
  return card('No setup for these inputs', `
    <p style="margin-bottom:var(--sp-3)">${badge(setup.state, 'muted')}</p>
    ${notes(setup.notes ?? [], { emptyText: 'No reason was recorded.' })}
  `, { note: 'This is a real answer, not a failure. NEXUS will not draw a setup it cannot justify.' });
}

/* ------------------------------------------------------------- probability */

/**
 * The historical-frequency card.
 *
 * TWO THINGS THIS REFUSES TO DO
 * -----------------------------
 * It never shows a percentage the server did not publish. `favourable_pct` is
 * null whenever the sample was too small, and this card prints "not reported"
 * in that case rather than a zero or a 50%. The server withholds those numbers
 * precisely so that a twelve-observation count cannot be read as a frequency,
 * and a UI that filled the gap would undo that.
 *
 * It never shows a percentage without its sample size and its evidence grade
 * beside it. A bare "62%" is the failure mode here, not a missing feature.
 */
function probabilityBlock(evidence) {
  if (!evidence || !evidence.ok) {
    // A failed probability call must not take down the setup screen it sits
    // under. The setup above is still valid and still useful.
    return card('Historical frequency', `
      <p class="empty__hint" style="padding:var(--sp-3)">
        Not measured${evidence && evidence.message
          ? ` — ${esc(evidence.message)}` : '.'}
      </p>
    `, {
      note: 'The setup above does not depend on this. It is shown as additional '
          + 'evidence, never as a condition for the setup.',
    });
  }

  const p = evidence.data;
  const available = p.available === true;
  // The tones that actually exist in components.css. A HIGH grade is green and
  // a LOW one is grey on purpose: green here means "the evidence is solid", not
  // "the outlook is good". Those are different claims and the colour must not
  // blur them - a well-evidenced 71% unfavourable still renders green.
  const tone = { HIGH: 'bull', MEDIUM: 'warn', LOW: 'flat' }[p.evidence] || 'muted';

  const splitRow = (pop) => {
    if (!pop) return '';
    const c = pop.counts ?? {};
    // A withheld percentage is stated as withheld. Never rounded to zero.
    const pct = (v) => (v == null ? 'not reported' : `${v.toFixed(1)}%`);
    const bar = (v) => (v == null ? 0 : Math.max(0, Math.min(100, v)));
    return `
      <div class="index-row">
        <div>
          <div class="index-row__name">${esc(pop.name ?? 'Outcomes')}</div>
          <div class="index-row__meta">${esc(pop.description ?? '')}</div>
        </div>
        <div class="index-row__value">
          <div>${pct(pop.favourable_pct)} up</div>
          <div class="index-row__meta">
            ${pct(pop.unfavourable_pct)} down &middot; ${pct(pop.neutral_pct)} sideways
          </div>
          <div class="index-row__meta">n = ${esc(pop.sample_size)} measured bars</div>
        </div>
      </div>
      <div class="prob-bar" role="img"
           aria-label="up ${pct(pop.favourable_pct)}, down ${pct(pop.unfavourable_pct)}, sideways ${pct(pop.neutral_pct)}">
        <span class="prob-bar__up"   style="width:${bar(pop.favourable_pct)}%"></span>
        <span class="prob-bar__flat" style="width:${bar(pop.neutral_pct)}%"></span>
        <span class="prob-bar__down" style="width:${bar(pop.unfavourable_pct)}%"></span>
      </div>`;
  };

  const range = p.outcome_range_pct;
  const window = p.window ?? {};
  const methods = p.method ?? '';
  const band = p.neutral_band_pct;

  const reasons = (p.reasons ?? []).map(
    (r) => `<li>${esc(r)}</li>`).join('');

  const factorList = (title, items, kind) => {
    if (!items || !items.length) return '';
    return `
      <p class="field__label up">${title}</p>
      <ul class="prob-factors prob-factors--${kind}">
        ${items.map((i) => `<li>${esc(i)}</li>`).join('')}
      </ul>`;
  };

  return card('Historical frequency', `
    <div class="grid grid--3" style="gap:var(--sp-3);margin-bottom:var(--sp-4)">
      ${statTile('Evidence', badge(p.evidence ?? 'LOW', tone),
                 `${esc(p.forward_bars ?? 0)}-bar forward move`)}
      ${statTile('Measured over',
                 valueOrDash(window.bars, (v) => `${v} bars`),
                 window.start ? `${esc(String(window.start).slice(0, 10))} to ${
                   esc(String(window.end ?? '').slice(0, 10))}` : '')}
      ${statTile('Rule fired on',
                 valueOrDash(window.signal_bars, (v) => `${v} bars`),
                 band != null ? `sideways band ${band}%` : '')}
    </div>

    ${available ? '' : `<p class="prob-refused">
      <strong>Probability unavailable — insufficient evidence.</strong>
      The counts below are what was measured; they are not a percentage.
    </p>`}

    ${splitRow(p.conditional)}
    ${splitRow(p.baseline)}

    ${reasons ? `<p class="field__label" style="margin-top:var(--sp-4)">Why</p>
      <ul class="prob-reasons">${reasons}</ul>` : ''}

    ${(p.evidence_rules ?? []).length ? `
      <p class="field__label" style="margin-top:var(--sp-4)">How the evidence grade was decided</p>
      <ul class="prob-reasons">
        ${p.evidence_rules.map((r) => `<li>${esc(r)}</li>`).join('')}
      </ul>` : ''}

    ${range ? `
      <p class="field__label" style="margin-top:var(--sp-4)">Range of measured outcomes (${range.samples} bars)</p>
      <div class="grid grid--2" style="gap:var(--sp-3)">
        ${statTile('Middle half of outcomes',
                   `${range.p25}% to ${range.p75}%`,
                   `median ${range.median}%`)}
        ${statTile('Wider spread',
                   `${range.p10}% to ${range.p90}%`,
                   'the tails are where risk lives')}
      </div>` : ''}

    ${factorList('Working for it', p.supporting, 'pro')}
    ${factorList('Working against it', p.opposing, 'con')}

    ${methods ? `<p class="field__label" style="margin-top:var(--sp-4)">How this was measured</p>
      <p class="index-row__meta">${esc(methods)}</p>` : ''}
  `, {
    note: p.disclaimer ?? 'A historical frequency, not a forecast.',
  });
}

function zoneRow(label, zone, kind) {
  if (!zone) return '';
  return `
    <div class="index-row">
      <div>
        <div class="index-row__name">${esc(zone.label)}</div>
        <div class="index-row__meta">${esc(zone.rationale)}</div>
      </div>
      <div>
        <div class="index-row__value ${kind}">
          ${fmt.price(zone.low)} – ${fmt.price(zone.high)}
        </div>
        <div class="index-row__meta">mid ${fmt.price(zone.mid)}</div>
      </div>
    </div>`;
}

function levelsBlock(setup) {
  return card('Entry & Stop', `
    <div class="grid grid--3" style="gap:var(--sp-3);margin-bottom:var(--sp-4)">
      ${statTile('Direction', badge(setup.direction), `${esc(setup.symbol)} · ${esc(setup.horizon)}`)}
      ${statTile('Risk per share', valueOrDash(setup.risk_per_share, fmt.price),
                 'worst case across both zones')}
      ${statTile('Stop distance', valueOrDash(setup.stop_pct, (v) => `${v.toFixed(2)}%`),
                 'of entry, worst case')}
    </div>
    ${zoneRow('entry', setup.entry, fmt.directionClass(setup.direction))}
    ${zoneRow('stop', setup.stop, fmt.directionClass(
      setup.direction === 'bullish' ? 'bearish' : 'bullish'))}
  `, {
    note: 'A stop is an instruction to exit if the market trades there. A gap opens '
        + 'beyond it and the exit fills at the gap, not the level.',
  });
}

function targetsBlock(setup) {
  const targets = setup.targets ?? [];
  const structural = targets.filter((t) => t.r_multiple == null);
  const ladder = targets.filter((t) => t.r_multiple != null);

  const row = (t) => `
    <div class="index-row">
      <div>
        <div class="index-row__name">${fmt.price(t.price)}</div>
        <div class="index-row__meta">${esc(t.rationale)}</div>
      </div>
      <div class="index-row__value">
        ${t.r_multiple != null ? badge(`${t.r_multiple}R`, 'muted') : badge('level', 'muted')}
      </div>
    </div>`;

  return card('Targets', `
    <p class="field__label up">Structural — levels price has reacted at</p>
    ${structural.map(row).join('') || `<p class="empty__hint" style="padding:var(--sp-3)">No structural level in this direction.</p>`}
    <p class="field__label" style="margin-top:var(--sp-4)">R ladder — arithmetic, not expectation</p>
    ${ladder.map(row).join('')}
  `, {
    note: 'Targets are price levels, not forecasts. The ladder simply multiplies the '
        + 'risk taken; whether price reaches it is not knowable from this data.',
  });
}

function rewardBlock(setup) {
  const rr = setup.risk_reward_first_target;
  const extreme = setup.risk_reward_to_extreme;
  const weak = rr != null && rr < 1;

  return card('Risk / Reward', `
    <div class="grid grid--2" style="gap:var(--sp-3)">
      ${statTile('To first structural target',
                 valueOrDash(rr, (v) => `${v.toFixed(2)}R`),
                 'the realistic figure', weak ? 'flat' : '')}
      ${statTile('To the furthest level shown',
                 valueOrDash(extreme, (v) => `${v.toFixed(2)}R`),
                 'the optimistic case')}
    </div>
    ${weak ? `<p class="empty__hint" style="margin-top:var(--sp-3)">
      The first level price has actually reacted at is closer than the risk taken.
      The setup does not pay for itself before reaching it.
    </p>` : ''}
  `, {
    note: 'A high ratio here can also mean the stop is unrealistically far away. '
        + 'Wide stops are cheap to place and expensive to survive.',
  });
}

function sizingBlock(setup) {
  const s = setup.position_sizing ?? {};
  if (!s.available) {
    return card('Position size', emptyState(
      'Cannot size this setup',
      s.reason ?? 'The account size or stop distance is unknown.',
    ));
  }
  const capitalAtRisk = (setup.risk_per_share ?? 0) * s.quantity;
  return card('Position size', dl([
    ['Risk budget', `${fmt.rupees(s.risk_budget)} (${fmt.percent(s.risk_pct)})`],
    ['Quantity', `${s.quantity} shares`],
    ['Capital required', fmt.rupees(s.capital_required)],
    ['Capital at risk at the stop', fmt.rupees(capitalAtRisk)],
  ]), { note: s.caveat ?? '' });
}

function conditionsBlock(setup) {
  return card('Validity & Invalidation', `
    <p class="field__label up">Must hold</p>
    ${(setup.validity ?? []).map((v) => `<p class="cond cond--valid">${esc(v)}</p>`).join('')
      || `<p class="empty__hint">None recorded.</p>`}
    <p class="field__label down" style="margin-top:var(--sp-4)">Invalidates the thesis</p>
    ${(setup.invalidation ?? []).map((v) => `<p class="cond cond--invalid">${esc(v)}</p>`).join('')
      || `<p class="empty__hint">None recorded.</p>`}
    ${(setup.notes ?? []).length ? `<div style="margin-top:var(--sp-4);padding-top:var(--sp-3);border-top:1px solid var(--border)">
      ${setup.notes.map((n) => `<p class="empty__hint">${esc(n)}</p>`).join('')}
    </div>` : ''}
  `, { note: 'Conditions describe what would have to be true. They are not triggers and not instructions.' });
}

function warningsBlock(setup) {
  const gaps = setup.data_gaps ?? [];
  return card('Warnings & Data Gaps',
    notes([...(setup.warnings ?? []), ...gaps])
      || emptyState('No warnings recorded'),
    { note: 'Read these before the levels. They are the reasons the setup may not work.' });
}

/* ------------------------------------------------------------------ helpers */

const esc = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');