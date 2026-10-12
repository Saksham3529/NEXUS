/**
 * Backtest view.
 *
 * Runs the horizon's strategy over real history and shows the result next to a
 * buy-and-hold benchmark.
 *
 * WHY THIS SCREEN IS BUILT THE WAY IT IS
 * --------------------------------------
 * A backtest result looks like proof. It is not. It is one strategy, on one
 * symbol, over one period, with costs modelled but slippage and market impact
 * guessed. The temptation is to make the numbers big and prominent and the
 * caveats small.
 *
 * This view does the opposite, deliberately:
 *
 * 1. **The verdict is the first thing on the page**, above the chart and the
 *    metrics. A user who reads only the first line should read the conclusion,
 *    not the most flattering number.
 *
 * 2. **The benchmark is shown on the same axes as the strategy.** A strategy
 *    that returned 6% while holding the stock returned 14% has demonstrated
 *    nothing except that it was in the market less often, and that fact is
 *    impossible to miss when both lines are on one chart.
 *
 * 3. **Costs are shown, not netted away silently.** Charges and slippage take
 *    money on every round trip in Indian delivery. A strategy that is profitable
 *    gross and unprofitable net is a different strategy, and the difference is
 *    the whole story for short holding periods.
 *
 * 4. **There are no parameter sliders.** Deliberately. A grid that searches
 *    thresholds until a backtest looks good will always find one; that is
 *    overfitting, and showing the winner as a result is how money gets lost.
 *    Only capital and the optional stop/target are exposed, because those are
 *    risk decisions rather than things to be tuned.
 *
 * 5. **"All five strategies currently lose money" is stated on the screen**,
 *    not buried in a README. It is true as of the data checked, and a view that
 *    let someone conclude otherwise would be the dishonest part.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import {
  badge, card, dl, emptyState, errorPanel, loadingState, notes, statTile, toast, valueOrDash,
} from '../components/ui.js';
import { equityCurve } from '../components/charts.js';

let horizons = [];
let current = { symbol: '', capital: 100000, stopPct: '', targetPct: '' };

export async function init() {
  const result = await api.horizons();
  horizons = result.ok ? result.data.horizons : [];
}

export function parseRoute(segments) {
  const [symbol, horizon] = segments;
  // `current` is spread FIRST, deliberately. Capital, stop and target are user
  // choices held in module state, not route segments. Returning only the route
  // keys replaced `current` wholesale and silently reset all three to undefined
  // on every navigation - so a capital of 500,000 became the 100,000 default
  // with no visible error, because the missing values are simply omitted from
  // the query string rather than rejected.
  return {
    ...current,
    symbol: (symbol ?? '').toUpperCase(),
    horizon: horizons.some((h) => h.key === horizon) ? horizon : current.horizon,
  };
}

export function title() {
  return current.symbol ? `${current.symbol} — Backtest` : 'Backtest';
}

export function subtitle() {
  const horizon = horizons.find((h) => h.key === current.horizon);
  if (!horizon) return 'Select a symbol and a horizon';
  return `${horizon.description} · ${horizon.interval} bars`;
}

export function navigate(symbol, horizon) {
  const next = {
    symbol: (symbol || '').toUpperCase(),
    horizon: horizon || current.horizon,
    capital: current.capital,
    stopPct: current.stopPct,
    targetPct: current.targetPct,
  };
  if (next.symbol === current.symbol && next.horizon === current.horizon) return;
  current = next;
  location.hash = `/backtest${next.symbol ? `/${next.symbol}` : ''}/${next.horizon}`;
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

  mount.innerHTML = toolbar() + loadingState(`Backtesting ${current.symbol}…`);
  wireToolbar(mount);

  const result = await api.backtest(
    current.symbol, current.horizon, current.capital,
    current.stopPct, current.targetPct,
  );

  if (!result.ok) {
    // A refusal is not a failure state. `INSUFFICIENT DATA` comes back with the
    // reason attached, and it gets the same panel as a genuine error so the
    // user can read what was actually wrong.
    const insufficient = result.kind === 'insufficient_data';
    mount.innerHTML = toolbar()
      + errorPanel(
        insufficient ? 'Insufficient data for a backtest' : describeFailure(result),
        result.message,
        result.hint,
        `<button class="btn btn--ghost btn--sm" data-action="retry">Try again</button>`,
      )
      + (insufficient && result.assessment
        ? card('What that means', notes(result.assessment.caveats))
        : '');
    wireToolbar(mount);
    return;
  }

  const run = result.data;
  mount.innerHTML = toolbar()
    + verdictPanel(run)
    + `<div class="grid grid--sidebar">
         <div>${leftColumn(run)}</div>
         <div>${rightColumn(run)}</div>
       </div>`
    + footer(run);

  wireToolbar(mount);
  drawChart(mount, run);
}

function leftColumn(run) {
  return [chartCard(run), metricsCard(run), costsCard(run)].join('');
}

function rightColumn(run) {
  return [benchmarkCard(run), caveatsCard(run), tradesCard(run)].join('');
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
      <span class="field__label">Horizon / strategy</span>
      <div class="segmented" role="group" aria-label="Market horizon">
        ${horizons.map((h) => `
          <button data-horizon="${h.key}" class="${h.key === current.horizon ? 'is-active' : ''}"
                  title="${esc(h.description)}">${esc(h.name)}</button>`).join('')}
      </div>
    </div>
    <div class="field">
      <label class="field__label" for="capital-input">Capital (₹)</label>
      <input class="input" id="capital-input" type="number" min="1000" step="1000"
             value="${current.capital}" inputmode="numeric">
    </div>
    <div class="field">
      <label class="field__label" for="stop-input">Stop %</label>
      <input class="input" id="stop-input" type="number" min="0.1" max="99" step="0.5"
             value="${esc(current.stopPct)}" placeholder="none" inputmode="decimal">
    </div>
    <div class="field">
      <label class="field__label" for="target-input">Target %</label>
      <input class="input" id="target-input" type="number" min="0.1" max="99" step="0.5"
             value="${esc(current.targetPct)}" placeholder="none" inputmode="decimal">
    </div>
    <div class="toolbar__spacer"></div>
    <button class="btn btn--primary" data-action="run">Run backtest</button>
  </div>
  <p class="toolbar__note">
    Strategy thresholds are fixed and cannot be tuned here. Stop and target are
    optional percentages of the fill price; leaving them empty lets the
    strategy's own exit rule decide. Tuning parameters until a backtest looks
    good is overfitting, not research.
  </p>`;
}

function wireToolbar(mount) {
  const symbolInput = mount.querySelector('#symbol-input');
  const capitalInput = mount.querySelector('#capital-input');
  const stopInput = mount.querySelector('#stop-input');
  const targetInput = mount.querySelector('#target-input');

  const go = () => {
    const symbol = (symbolInput?.value ?? '').trim().toUpperCase();
    if (!symbol) {
      toast('Enter a symbol first.', 'warn');
      symbolInput?.focus();
      return;
    }
    const capital = Number(capitalInput?.value);
    if (!Number.isFinite(capital) || capital <= 0) {
      toast('Enter a capital amount greater than zero.', 'warn');
      capitalInput?.focus();
      return;
    }
    // Percentages become fractions here. A stop of 5 means 0.05, and the server
    // rejects anything outside 0-1 precisely so this conversion cannot be
    // silently wrong.
    current.capital = capital;
    current.stopPct = pct(stopInput);
    current.targetPct = pct(targetInput);
    navigate(symbol, current.horizon);
  };

  mount.querySelector('[data-action="run"]')?.addEventListener('click', go);
  mount.querySelector('[data-action="retry"]')?.addEventListener('click', go);
  symbolInput?.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
  mount.querySelectorAll('[data-horizon]').forEach((button) => {
    button.addEventListener('click', () => navigate(current.symbol, button.dataset.horizon));
  });
}

function pct(input) {
  const raw = (input?.value ?? '').trim();
  if (!raw) return '';
  const value = Number(raw);
  if (!Number.isFinite(value) || value <= 0 || value >= 100) return '';
  return String(value / 100);
}

/* ------------------------------------------------------------------ panels */

/**
 * The verdict, first on the page.
 *
 * `verdict()` in the engine produces the headline judgement; the caveats below
 * it are why that judgement should be held loosely. Both are above the fold so
 * the conclusion is read before the numbers.
 */
function verdictPanel(run) {
  const a = run.assessment ?? {};
  const strong = a.strong === true;
  const tone = strong ? 'ok' : (run.metrics?.total_trades ? 'warn' : 'flat');

  return card('', `
    <div class="verdict verdict--${tone}">
      <p class="verdict__head">${esc(a.verdict ?? 'No verdict recorded.')}</p>
      ${a.beats_benchmark === false ? `
        <p class="verdict__sub">This strategy did not beat simply holding the stock.</p>` : ''}
      ${a.beats_benchmark === true ? `
        <p class="verdict__sub">It beat buy-and-hold by ${fmt.percent(a.edge_over_benchmark_pct)} —
          on one symbol, over one period.</p>` : ''}
    </div>
    <div class="grid grid--4" style="margin-top:var(--sp-4);gap:var(--sp-3)">
      ${statTile('Net return', valueOrDash(run.metrics.total_return_pct, fmt.signedPercent),
                 `buy & hold ${fmt.signedPercent(run.benchmark.metrics.total_return_pct)}`,
                 fmt.directionClass(run.metrics.total_return_pct))}
      ${statTile('Trades', String(run.metrics.total_trades ?? 0),
                 run.metrics.total_trades >= 30 ? 'enough to be meaningful' : `below ${a.min_trades ?? 30}`)}
      ${statTile('Max drawdown', valueOrDash(run.metrics.max_drawdown_pct, fmt.percent),
                 'peak to trough, exact')}
      ${statTile('Time in market', valueOrDash(run.metrics.exposure_pct, (v) => `${v.toFixed(1)}%`),
                 'of all bars')}
    </div>
  `, { note: run.standstill_note ?? '' });
}

function chartCard(run) {
  return card('Equity vs buy and hold', `
    <div class="chart-legend">
      <span class="chart-legend__item">
        <span class="chart-legend__swatch" style="background:var(--accent)"></span>Strategy
      </span>
      <span class="chart-legend__item">
        <span class="chart-legend__swatch" style="background:var(--text-dim)"></span>Buy and hold
      </span>
    </div>
    <div id="equity-mount"><div class="skeleton skeleton--block"></div></div>
    <p class="card__note">
      The vertical axis starts at zero, so the slope shows the true size of the move
      rather than a fitted one. The shaded band underneath is the drawdown from the
      running peak.
    </p>
  `);
}

function drawChart(mount, run) {
  const target = mount.querySelector('#equity-mount');
  if (!target) return;
  equityCurve(target, {
    strategy: run.equity?.strategy ?? [],
    benchmark: run.equity?.benchmark ?? [],
    initialCapital: run.initial_capital,
    bucket: run.equity?.bucket ?? 1,
    downsampled: run.equity?.downsampled ?? false,
  });
}

function metricsCard(run) {
  const m = run.metrics;
  const basis = m.sharpe_basis === 'intraday' ? 'from intraday bars' : 'from daily or longer bars';
  return card('Metrics', dl([
    ['Starting capital', fmt.rupees(run.initial_capital)],
    ['Final equity', fmt.rupees(m.final_equity)],
    ['Net profit', valueOrDash(m.net_profit, fmt.rupees)],
    ['Total return', valueOrDash(m.total_return_pct, fmt.signedPercent)],
    ['CAGR', valueOrDash(m.cagr_pct, fmt.signedPercent)],
    ['Sharpe', valueOrDash(m.sharpe, (v) => v.toFixed(2)), ],
    ['Sharpe basis', valueOrDash(m.sharpe_basis, (v) => String(v))],
    ['Sortino', valueOrDash(m.sortino, (v) => v.toFixed(2))],
    ['Max drawdown', valueOrDash(m.max_drawdown_pct, fmt.percent)],
    ['Longest losing run', valueOrDash(m.longest_losing_streak, (v) => `${v} trades`)],
    ['Win rate', valueOrDash(m.win_rate_pct, (v) => `${v.toFixed(1)}%`)],
    ['Profit factor', valueOrDash(m.profit_factor, (v) => (Number.isFinite(v) ? v.toFixed(2) : '∞'))],
    ['Expectancy', valueOrDash(m.expectancy, fmt.rupees)],
  ]), { note: `Sharpe is ${basis}. Intraday and daily Sharpe are not comparable.` });
}

function costsCard(run) {
  const m = run.metrics;
  const gross = (run.trades ?? []).reduce((sum, t) => sum + (t.gross_pnl ?? 0), 0);
  const net = (run.trades ?? []).reduce((sum, t) => sum + (t.net_pnl ?? 0), 0);

  return card('Costs', dl([
    ['Gross profit on trades', fmt.rupees(gross)],
    ['Brokerage, STT, GST, stamp', fmt.rupees(m.total_charges)],
    ['Slippage', fmt.rupees(m.total_slippage)],
    ['Net profit on trades', fmt.rupees(net)],
    ['Per trade', valueOrDash(m.expectancy, fmt.rupees)],
  ]), {
    note: 'Indian delivery costs are why short holding periods are hard. '
        + 'A strategy that is profitable before costs and unprofitable after has '
        + 'no edge worth having.',
  });
}

function benchmarkCard(run) {
  const b = run.benchmark.metrics;
  const m = run.metrics;
  const edge = run.assessment?.edge_over_benchmark_pct;

  return card('Against doing nothing', `
    <div class="grid grid--2" style="gap:var(--sp-3)">
      ${statTile('Strategy', fmt.signedPercent(m.total_return_pct),
                 `${m.exposure_pct.toFixed(1)}% of bars invested`,
                 fmt.directionClass(m.total_return_pct))}
      ${statTile('Buy and hold', fmt.signedPercent(b.total_return_pct),
                 'always fully invested', fmt.directionClass(b.total_return_pct))}
    </div>
    ${edge != null ? `
      <p style="margin-top:var(--sp-3);font-size:var(--fs-sm);color:var(--text-muted)">
        Difference: <strong class="${fmt.directionClass(edge)}">${fmt.signedPercent(edge)}</strong>.
        ${edge > 0
          ? 'Beating the stock is necessary but not sufficient - it also has to survive the drawdown on the chart above.'
          : 'The strategy did not beat doing nothing over this period.'}
      </p>` : ''}
  `, {
    note: 'Both figures include the same charges and slippage, so the only thing '
        + 'that differs is when the strategy chose to hold something.',
  });
}

function caveatsCard(run) {
  const caveats = run.assessment?.caveats ?? [];
  return card('What this result does not show', notes(caveats)
    || emptyState('No caveats recorded', 'That would be unusual.'), {
    note: 'Read these before the numbers above, not after.',
  });
}

function tradesCard(run) {
  const trades = run.trades ?? [];
  if (!trades.length) {
    return card('Trades', emptyState(
      'No trades',
      'The strategy never signalled on this data. There is nothing to list, which is '
      + 'itself a finding about the entry conditions.',
    ));
  }

  const rows = trades.slice(0, 50).map((t) => `
    <div class="index-row">
      <div>
        <div class="index-row__name ${fmt.directionClass(t.net_pnl)}">
          ${fmt.rupees(t.net_pnl)}
        </div>
        <div class="index-row__meta">
          ${esc(String(t.entry_bar ?? '').slice(0, 10))} → ${esc(String(t.exit_bar ?? '').slice(0, 10))}
          · ${t.quantity} shares
        </div>
      </div>
      <div>
        <div class="index-row__value ${fmt.directionClass(t.net_pnl)}">
          ${fmt.percent(t.return_pct)}
        </div>
        <div class="index-row__meta">${esc(t.reason.replace(/_/g, ' '))}</div>
      </div>
    </div>`).join('');

  return card(`Trades (${run.trades_total})`, rows, {
    note: run.trades_truncated
      ? `Showing the first ${run.trades_returned} of ${run.trades_total}.`
      : 'Reason "end of data" means the window closed while the position was open, '
        + 'not that the strategy chose to sell.',
  });
}

function footer(run) {
  const d = run.data ?? {};
  const window_ = d.first_bar && d.last_bar
    ? `${String(d.first_bar).slice(0, 10)} to ${String(d.last_bar).slice(0, 10)}`
    : 'an unrecorded period';
  return `<p class="disclaimer">
    ${esc(window_)} · ${esc(d.bars ?? '?')} ${esc(d.interval ?? '')} bars
    (${esc(d.usable_bars ?? '?')} usable after a ${esc(d.warmup ?? '?')}-bar warm-up)
    · source ${esc(d.source ?? 'unknown')}.
    A backtest is not a forecast. It cannot model slippage in a fast market, partial
    fills, circuit limits, or your own reaction to a drawdown. All five NEXUS
    strategies currently lose money on the data checked — that is reported here
    rather than hidden.
  </p>`;
}

/* ------------------------------------------------------------------ helpers */

const esc = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');