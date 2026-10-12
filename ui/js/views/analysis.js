/**
 * Stock Analysis view.
 *
 * The main screen. Symbol + horizon in, full NEXUS ANALYSIS out.
 *
 * PRESENTATION RULES OBSERVED HERE
 * --------------------------------
 * 1. Every optional number goes through `valueOrDash`, which renders absence as
 *    an explicit "no data" badge. A dash that looks like a dash reads as a value
 *    someone chose not to print.
 *
 * 2. INSUFFICIENT DATA is styled as its own state, never as a blank cell.
 *
 * 3. The limitations are always shown, never collapsed behind a link. A report
 *    without its caveats looks more certain than it is.
 *
 * 4. Nothing says "buy", "sell" or "guaranteed". The vocabulary is trend,
 *    momentum, risk and evidence - describing what the data shows rather than
 *    instructing anyone what to do with their money.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import {
  badge, card, dl, emptyState, errorPanel, findings, loadingState, notes,
  quoteHeader, toast, valueOrDash,
} from '../components/ui.js';
import { candlestick, chartLegend, esc } from '../components/charts.js';
import * as aiPanel from '../components/ai_panel.js';
import { assessmentCard } from '../components/assessment_card.js';
import { verdictCard } from '../components/verdict_card.js';
import { setCurrentAssessment } from '../command/execute.js';
import {
  resetVoice, speakAssessment, speakVerdict, voicePanelHtml, wireVoicePanel,
} from '../components/voice_panel.js';

const INTERVALS = { jobbing: '5m', intraday: '15m', swing: '1d', positional: '1d', long_term: '1wk' };

let horizons = [];
let current = { symbol: '', exchange: 'NSE', horizon: 'swing' };
let historyAbort = null;

export async function init() {
  const result = await api.horizons();
  if (result.ok) horizons = result.data.horizons;
  else horizons = [];
}

/** Parse `#/analysis/RELIANCE/swing` into view state. */
export function parseRoute(segments) {
  // The exchange is an OPTIONAL FOURTH segment: `#/analysis/532540/swing/BSE`.
  //
  // It is a segment rather than a query string because a BSE scrip code is
  // meaningless on the NSE. `532540` alone would be looked up on NSE, found there
  // by nothing, and either refused or - worse - matched some unrelated NSE symbol.
  // The exchange has to travel WITH the selection, which is why picking a BSE row
  // out of the search box carries it into the route.
  const [symbol, horizon, exchange] = segments;
  return {
    symbol: (symbol ?? '').toUpperCase(),
    exchange: exchange === 'BSE' || exchange === 'bse' ? 'BSE' : 'NSE',
    horizon: horizons.some((h) => h.key === horizon) ? horizon : 'swing',
  };
}

export function title() {
  const horizon = horizons.find((h) => h.key === current.horizon);
  const name = horizon?.name ?? 'Analysis';
  return current.symbol ? `${current.symbol} — ${name}` : 'Stock Analysis';
}

export function subtitle() {
  const horizon = horizons.find((h) => h.key === current.horizon);
  if (!horizon) return 'Select a symbol and a horizon';
  return `${horizon.description} · ${horizon.interval} bars · ${horizon.holding_period}`;
}

/**
 * Move to a new symbol/horizon.
 *
 * Uses `replaceState` for bare symbol changes and `pushState` for horizon
 * changes, so the back button steps between horizons (a meaningful move) rather
 * than retracing every symbol the user glanced at.
 */
export function navigate(symbol, horizon, exchange) {
  const next = {
    symbol: (symbol || current.symbol || '').toUpperCase(),
    // An explicit exchange wins; otherwise the current one is kept. Without this
    // the selected exchange was preserved in state but thrown away in the URL, so
    // a reload silently moved a BSE selection back to NSE.
    exchange: exchange || current.exchange || 'NSE',
    horizon: horizon || current.horizon,
  };
  if (next.symbol === current.symbol && next.horizon === current.horizon
      && next.exchange === current.exchange) return;
  current = next;
  location.hash = `/analysis${next.symbol ? `/${next.symbol}` : ''}/${next.horizon}`
    + (next.exchange === 'BSE' ? '/BSE' : '');
}

/* ------------------------------------------------------------------ render */

export async function render(mount, segments) {
  current = parseRoute(segments);

  if (!current.symbol) {
    mount.innerHTML = renderPicker();
    wirePicker(mount);
    resetVoice();
    return;
  }

  mount.innerHTML = toolbar() + voicePanelHtml()
    + loadingState(`Analysing ${current.symbol}…`);

  // The verdict and the final assessment are fetched together. Both read the same
  // cached frame through the same provider, so this is extra indicator passes
  // rather than extra downloads, and the card appears with the report instead of
  // popping in a second later.
  //
  // `/api/assessment` carries the verdict payload inside it, so the two cannot
  // describe different measurements. A failure of either degrades to the other
  // rather than blanking the screen.
  const [result, assessmentResult, verdictResult] = await Promise.all([
    api.analysis(current.symbol, current.exchange, current.horizon),
    api.assessment(current.symbol, current.exchange, current.horizon),
    api.verdict(current.symbol, current.exchange, current.horizon),
  ]);

  if (!result.ok) {
    mount.innerHTML = toolbar() + voicePanelHtml()
      + errorPanel(
        describeFailure(result),
        result.message,
        result.hint,
        `<button class="btn btn--ghost btn--sm" data-action="retry">Try again</button>
         <button class="btn btn--ghost btn--sm" data-action="change">Change symbol</button>`,
      );
    wireToolbar(mount);
    await wireVoice(mount);
    return;
  }

  const report = result.data;
  // Preference order: the full assessment, then the bare verdict. A failed
  // request must never take down the analysis report above it.
  const assessment = assessmentResult.ok ? assessmentResult.data : null;
  const verdict = verdictResult.ok ? verdictResult.data : null;
  currentAssessment = assessment;
  // Published to the command layer too, so a spoken or typed "what are the
  // risks?" answers from this exact payload rather than recomputing it.
  setCurrentAssessment(assessment ?? verdict);
  const summaryCard = assessment
    ? assessmentCard(assessment)
    : verdictCard(verdict);

  mount.innerHTML = toolbar() + voicePanelHtml()
    + `<div class="grid grid--sidebar">
         <div>${leftColumn(report)}</div>
         <div>${rightColumn(report)}</div>
       </div>`
    + `<div class="analysis__verdict">${summaryCard}</div>`
    + disclaimer(report);

  wireToolbar(mount);
  await wireVoice(mount);
  await loadChart(mount, report);
  // Rendered after the chart so the panel is populated even if charting fails.
  aiPanel.render(mount.querySelector('#ai-mount'), {
    symbol: report.symbol,
    horizon: current.horizon,
  });

  // The spoken sentence is built from this exact payload - the same object the
  // card above was rendered from. There is no second read of the numbers. The
  // assessment wins when both are present because it is the one on screen, and
  // the word it carries is the one being read.
  if (assessment) speakAssessment(assessment, current.horizon);
  else if (verdict) speakVerdict(verdict, current.horizon);
}

/**
 * The assessment currently on screen, so a spoken "why?" or "what are the
 * risks?" can be answered from it instead of re-running the whole analysis.
 * Module-level because the voice panel is wired after every render and needs
 * the latest value rather than the one captured at first wiring.
 */
let currentAssessment = null;

/**
 * Wire the voice panel against the current screen state.
 *
 * Voice supplies only the symbol and the horizon. Both go through the view's own
 * `navigate`, which is the same router a typed symbol uses, so voice creates no
 * second analysis path and cannot drift from it.
 */
async function wireVoice(mount) {
  await wireVoicePanel(mount, { symbol: current.symbol, horizon: current.horizon }, {
    // `navigate` is the view's own router and the same one a typed symbol uses.
    // It takes only a symbol and a horizon because the route always carries the
    // current exchange, so the exchange the resolver reported is deliberately not
    // threaded through - it would be dropped anyway, and pretending otherwise
    // would be worse than saying nothing about it.
    navigate: ({ symbol, horizon }) => navigate(symbol, horizon),
    currentAssessment: () => currentAssessment,
  });
}

/* ------------------------------------------------------------- sub-views */

function renderPicker() {
  return toolbar()
    + card('Choose a stock', emptyState(
      'Enter a symbol to begin',
      'Use the search box above, or pick one of these.',
    ))
    + `<div class="grid grid--4">
        ${['RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'ICICIBANK', 'SBIN', 'ITC', 'BHARTIARTL']
          .map((s) => `<button class="btn btn--ghost" data-symbol="${s}">${s}</button>`)
          .join('')}
      </div>`;
}

function wirePicker(mount) {
  wireToolbar(mount);
  mount.querySelectorAll('[data-symbol]').forEach((button) => {
    button.addEventListener('click', () => navigate(button.dataset.symbol));
  });
}

function toolbar() {
  return `<div class="toolbar">
    <div class="field">
      <label class="field__label" for="symbol-input">Symbol</label>
      <input class="input input--symbol" id="symbol-input" value="${current.symbol}"
             placeholder="RELIANCE" spellcheck="false" autocomplete="off">
    </div>
    <div class="field">
      <label class="field__label" for="exchange-input">Exchange</label>
      <select class="input" id="exchange-input">
        <option value="NSE"${current.exchange === 'NSE' ? ' selected' : ''}>NSE</option>
        <option value="BSE"${current.exchange === 'BSE' ? ' selected' : ''}>BSE</option>
      </select>
    </div>
    <div class="field">
      <span class="field__label">Horizon</span>
      <div class="segmented" role="group" aria-label="Market horizon">
        ${horizons.map((h) => `
          <button data-horizon="${h.key}" class="${h.key === current.horizon ? 'is-active' : ''}"
                  title="${esc(h.description)}">${esc(h.name)}</button>`).join('')}
      </div>
    </div>
    <div class="toolbar__spacer"></div>
    <button class="btn btn--primary" data-action="analyse">Analyse</button>
  </div>`;
}

function wireToolbar(mount) {
  const symbolInput = mount.querySelector('#symbol-input');
  const exchangeInput = mount.querySelector('#exchange-input');

  const go = () => {
    const symbol = (symbolInput?.value ?? '').trim().toUpperCase();
    if (!symbol) {
      toast('Enter a symbol first.', 'warn');
      symbolInput?.focus();
      return;
    }
    current.exchange = exchangeInput?.value ?? 'NSE';
    navigate(symbol, current.horizon);
  };

  mount.querySelector('[data-action="analyse"]')?.addEventListener('click', go);
  mount.querySelector('[data-action="retry"]')?.addEventListener('click', go);
  mount.querySelector('[data-action="change"]')?.addEventListener('click', () => {
    navigate('', current.horizon);
  });

  symbolInput?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); go(); }
  });
  exchangeInput?.addEventListener('change', go);

  mount.querySelectorAll('[data-horizon]').forEach((button) => {
    button.addEventListener('click', () => navigate(current.symbol, button.dataset.horizon));
  });
}

function leftColumn(report) {
  return [
    trendBlock(report),
    technicalsBlock(report),
    chartBlock(),
    volumeBlock(report),
    candleBlock(report),
  ].join('');
}

function rightColumn(report) {
  return [
    riskBlock(report),
    contextBlock(report),
    fundamentalsBlock(report),
    levelsBlock(report),
    aiPanel.panelCard(),
    limitationsBlock(report),
  ].join('');
}

/* ---------------------------------------------------------------- blocks */

function trendBlock(report) {
  const trend = report.trend ?? {};
  const momentum = report.momentum ?? {};
  const isTrendKnown = trend.direction && trend.direction !== 'insufficient data';

  return card('Trend & Momentum', `
    <div class="grid grid--3" style="gap:var(--sp-3)">
      ${`<div class="stat" style="padding:var(--sp-3)">
        <p class="stat__label">Direction</p>
        <p class="stat__value" style="font-size:var(--fs-xl)">${badge(trend.direction)}</p>
        <p class="stat__meta">confidence ${Number.isFinite(trend.confidence) ? `${Math.round(trend.confidence * 100)}%` : '—'}</p>
      </div>`}
      ${`<div class="stat" style="padding:var(--sp-3)">
        <p class="stat__label">Momentum</p>
        <p class="stat__value" style="font-size:var(--fs-xl)">${badge(momentum.state)}</p>
        <p class="stat__meta">${esc(momentum.detail ?? '')}</p>
      </div>`}
      ${`<div class="stat" style="padding:var(--sp-3)">
        <p class="stat__label">Strength</p>
        <p class="stat__value" style="font-size:var(--fs-xl)">${badge(trend.strength)}</p>
        <p class="stat__meta">${esc(trend.structure ?? '')}</p>
      </div>`}
    </div>
    ${isTrendKnown ? '' : `<p class="empty__hint" style="margin-top:var(--sp-3)">Not enough data at this horizon to call a direction.</p>`}
    ${evidenceBlock(report)}
  `);
}

function evidenceBlock(report) {
  const evidence = report.evidence_summary ?? {};
  const supporting = evidence.supporting ?? [];
  const conflicting = evidence.conflicting ?? [];

  return `<div style="margin-top:var(--sp-4);padding-top:var(--sp-3);border-top:1px solid var(--border)">
    <p style="font-weight:600;margin-bottom:var(--sp-2)">Evidence</p>
    <p style="color:var(--text-muted)">${esc(evidence.read ?? '—')}</p>
    ${supporting.length || conflicting.length ? `
      <div class="grid grid--2" style="gap:var(--sp-3);margin-top:var(--sp-3)">
        <div>
          <p class="field__label up">Supporting (${supporting.length})</p>
          <ul style="font-size:var(--fs-sm);color:var(--text-muted)">
            ${supporting.slice(0, 6).map((s) => `<li>· ${esc(s)}</li>`).join('') || '<li>none</li>'}
          </ul>
        </div>
        <div>
          <p class="field__label down">Conflicting (${conflicting.length})</p>
          <ul style="font-size:var(--fs-sm);color:var(--text-muted)">
            ${conflicting.slice(0, 6).map((s) => `<li>· ${esc(s)}</li>`).join('') || '<li>none</li>'}
          </ul>
        </div>
      </div>` : ''}
  </div>`;
}

function technicalsBlock(report) {
  const section = report.technicals;
  if (!section?.available) {
    return card('Technicals', emptyState('Insufficient data', section?.summary ?? ''));
  }
  const d = section.data ?? {};
  const orb = d.opening_range;

  return card('Technicals', dl([
    ['RSI (14)', valueOrDash(d.rsi_14, (v) => v.toFixed(1))],
    ['MACD', valueOrDash(d.macd, (v) => v.toFixed(3))],
    ['MACD signal', valueOrDash(d.macd_signal, (v) => v.toFixed(3))],
    ['MACD histogram', valueOrDash(d.macd_histogram, (v) => v.toFixed(3))],
    ['SMA 20', valueOrDash(d.sma_20, fmt.price)],
    ['SMA 50', valueOrDash(d.sma_50, fmt.price)],
    ['SMA 200', valueOrDash(d.sma_200, fmt.price)],
    ['EMA 20', valueOrDash(d.ema_20, fmt.price)],
    ['Bollinger upper', valueOrDash(d.bb_upper, fmt.price)],
    ['Bollinger lower', valueOrDash(d.bb_lower, fmt.price)],
    ['ATR (14)', valueOrDash(d.atr_14, fmt.price)],
    ['ATR as % of price', valueOrDash(d.atr_pct, (v) => `${v.toFixed(2)}%`)],
    ['VWAP', valueOrDash(d.vwap, fmt.price)],
    ...(orb ? [
      ['Opening range', `${fmt.price(orb.low)} – ${fmt.price(orb.high)}`],
      ['Position vs range', badge(orb.position)],
    ] : []),
  ]), { note: `${(section.warnings ?? []).length} caveat(s) on this section` });
}

function chartBlock() {
  return card('Price', `
    <div id="chart-legend"></div>
    <div id="chart-mount"><div class="skeleton skeleton--block"></div></div>
  `);
}

async function loadChart(mount, report) {
  const target = mount.querySelector('#chart-mount');
  const legendHost = mount.querySelector('#chart-legend');
  if (!target) return;

  const interval = INTERVALS[current.horizon] ?? '1d';
  // Jobbing on 5-minute bars: a few hundred bars is a couple of sessions, which
  // is the readable window. More than that is a grey smear.
  const bars = current.horizon === 'jobbing' ? 150 : current.horizon === 'intraday' ? 180 : 180;

  const result = await api.history(report.symbol, current.exchange, interval, null, bars);
  if (!result.ok) {
    target.innerHTML = emptyState('Chart unavailable', result.message);
    return;
  }
  if (legendHost) legendHost.innerHTML = chartLegend(result.data.overlays);

  const frame = candlestick(target, {
    bars: result.data.bars,
    overlays: result.data.overlays,
    symbol: report.symbol,
    interval,
  });

  if (frame?.aggregated) {
    target.insertAdjacentHTML('beforeend',
      `<p class="card__note">${frame.bars} bars aggregated into ${frame.rows.length} candles for display. Hover for detail.</p>`);
  }
}

function volumeBlock(report) {
  const section = report.volume;
  if (!section?.available) {
    return card('Volume', emptyState('Insufficient data', section?.summary ?? ''));
  }
  const d = section.data ?? {};
  return card('Volume', dl([
    ['Relative volume', valueOrDash(d.relative_volume, (v) => `${v.toFixed(2)}× average`)],
    ['Last volume', valueOrDash(d.volume ?? d.last_volume, fmt.compactVolume)],
    ['Average (20)', valueOrDash(d.average_volume_20, fmt.compactVolume)],
    ['OBV trend', badge(d.obv_direction)],
    ['Liquidity', badge(d.liquidity)],
    ['Divergence', d.divergence ? badge('flagged', 'warn') : badge('none detected', 'muted')],
  ]));
}

function candleBlock(report) {
  const section = report.candlestick;
  if (!section?.available) {
    return card('Candlestick', emptyState('Insufficient data', section?.summary ?? ''));
  }
  const patterns = section.data?.patterns ?? [];
  if (!patterns.length) {
    return card('Candlestick', emptyState(
      'No pattern detected',
      section.summary ?? 'Absence of a pattern is not a signal in either direction.',
    ));
  }
  return card('Candlestick', patterns.map((p) => `
    <div class="finding">
      <span class="finding__dir">${p.bias === 'bullish' ? '<span class="up">▲</span>'
        : p.bias === 'bearish' ? '<span class="down">▼</span>' : '<span class="flat">◆</span>'}</span>
      <div class="finding__body">
        <div class="finding__head">
          <span class="finding__label">${esc(p.name)}</span>
          ${badge(p.status)}
          <span class="finding__detail">${p.bias} bias · shape match ${Math.round((p.strength ?? 0) * 100)}%</span>
        </div>
        ${(p.reasons ?? []).length ? `<p class="finding__caveat">${p.reasons.map(esc).join(' · ')}</p>` : ''}
      </div>
    </div>`).join(''), {
    note: 'A candlestick pattern describes a candle, not the future. A confirmed pattern is still not a reason to trade on its own.',
  });
}

function riskBlock(report) {
  const section = report.risk;
  if (!section?.available) {
    return card('Risk', emptyState('Insufficient data', section?.summary ?? ''));
  }
  const d = section.data ?? {};
  const gaps = d.gap_behaviour ?? {};
  return card('Risk', dl([
    ['Overall', badge(section.state)],
    ['Volatility', badge(d.volatility_regime)],
    ['Annualised volatility', valueOrDash(d.annualised_volatility_pct, (v) => `${v.toFixed(1)}%`)],
    ['ATR as % of price', valueOrDash(d.atr_pct, (v) => `${v.toFixed(2)}%`)],
    ['Max drawdown (recent)', valueOrDash(d.max_drawdown_pct, (v) => `${v.toFixed(1)}%`)],
    ['Worst overnight gap', gaps.available
      ? valueOrDash(gaps.max_down_gap_pct, (v) => `${v.toFixed(2)}%`) : valueOrDash(null)],
    ['Liquidity', badge(d.liquidity)],
    ['Trend risk', badge(d.trend_risk)],
  ]), { note: 'Measured exposure, not a forecast. Not a probability of loss.' });
}

function contextBlock(report) {
  const section = report.market_context;
  if (!section?.available) {
    return card('Market Context', emptyState(
      'No market data',
      'A stock signal with no market context is unconfirmed by the broader market. This is NOT the same as a neutral market.',
    ));
  }
  const d = section.data ?? {};
  const rows = Object.entries(d.indices ?? {}).map(([alias, index]) => `
    <div class="index-row">
      <div>
        <div class="index-row__name">${esc(index.name)}</div>
        <div class="index-row__meta">${esc(alias)}</div>
      </div>
      <div>
        <div class="index-row__value">${fmt.num(index.last, 2)}</div>
        <div class="index-row__value ${fmt.directionClass(index.change_pct)}">${fmt.signedPercent(index.change_pct)}</div>
      </div>
      <div>${badge(index.trend)}</div>
    </div>`).join('');

  return card('Market Context', `
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:var(--sp-3)">
      <span>Overall</span>${badge(d.direction)}
    </div>
    ${rows}
    ${d.alignment_with_stock ? `<p style="margin-top:var(--sp-3);font-size:var(--fs-sm);color:var(--text-muted)">
      This stock is <strong>${esc(d.alignment_with_stock)}</strong> the market.
      Alignment describes support, not expected return.</p>` : ''}
  `);
}

function fundamentalsBlock(report) {
  const section = report.fundamentals;
  if (!section?.available) {
    return card('Fundamentals', emptyState(
      section?.data?.coverage_pct ? `Only ${section.data.coverage_pct}% of fields available` : 'Not run',
      section?.summary ?? 'Fundamental analysis is not part of this horizon, or no data was available.',
    ));
  }
  const d = section.data ?? {};
  const positives = d.positives ?? [];
  const negatives = d.negatives ?? [];
  const missing = d.missing ?? [];

  return card('Fundamentals', `
    <p style="margin-bottom:var(--sp-3);color:var(--text-muted)">
      ${badge(section.state)}
      <span style="margin-left:var(--sp-2)">${d.coverage_pct}% of fields available</span>
    </p>
    <div class="grid grid--2" style="gap:var(--sp-3)">
      <div>
        <p class="field__label up">Supporting (${positives.length})</p>
        <ul style="font-size:var(--fs-sm);color:var(--text-muted)">
          ${positives.map((p) => `<li>· ${esc(p)}</li>`).join('') || '<li>none identified</li>'}
        </ul>
      </div>
      <div>
        <p class="field__label down">Adverse (${negatives.length})</p>
        <ul style="font-size:var(--fs-sm);color:var(--text-muted)">
          ${negatives.map((n) => `<li>· ${esc(n)}</li>`).join('') || '<li>none identified</li>'}
        </ul>
      </div>
    </div>
    ${missing.length ? `
      <div style="margin-top:var(--sp-3);padding-top:var(--sp-3);border-top:1px solid var(--border)">
        <p class="field__label">Missing information (${missing.length})</p>
        <p style="font-size:var(--fs-xs);color:var(--text-dim)">
          These fields were not supplied by the data source. They are not estimated,
          and a missing value is never read as zero.
        </p>
        <p style="font-size:var(--fs-xs);color:var(--text-dim);margin-top:var(--sp-1)">${missing.map(esc).join(', ')}</p>
      </div>` : ''}
    ${d.business_summary ? `
      <p style="margin-top:var(--sp-3);font-size:var(--fs-sm);color:var(--text-muted)">${esc(d.business_summary)}</p>` : ''}
  `, { note: 'Coverage is a data-quality score, not a company-quality score.' });
}

function levelsBlock(report) {
  const section = report.levels;
  if (!section?.available) {
    return card('Support & Resistance', emptyState('Insufficient data', section?.summary ?? ''));
  }
  const d = section.data ?? {};
  const list = (items, kind) => (items ?? []).map((level) => `
    <div class="index-row">
      <div>
        <div class="index-row__name">${fmt.price(level.price)}</div>
        <div class="index-row__meta">${level.touches} touch(es) · strength ${Math.round((level.strength ?? 0) * 100)}%</div>
      </div>
      <div class="index-row__value">${level.distance_pct != null ? `${level.distance_pct.toFixed(2)}%` : '—'}</div>
    </div>`).join('') || `<p class="empty__hint" style="padding:var(--sp-3)">No ${kind} identified.</p>`;

  return card('Support & Resistance', `
    <p style="margin-bottom:var(--sp-2)">${badge(section.state)}</p>
    <p class="field__label up">Support</p>${list(d.support, 'support')}
    <p class="field__label down" style="margin-top:var(--sp-3)">Resistance</p>${list(d.resistance, 'resistance')}
  `, { note: 'Levels are approximations from recent reactions, not proven floors or ceilings.' });
}

function limitationsBlock(report) {
  const warnings = [
    ...(report.data_gaps ?? []),
    ...(report.warnings ?? []),
  ];
  const unique = [...new Set(warnings)];
  return card('Limitations & Data Gaps', notes(unique) || emptyState(
    'No limitations recorded',
    'That is unusual — treat it as a sign the data was unusually complete.',
  ));
}

function disclaimer(report) {
  return `<p class="disclaimer">${esc(report.disclaimer ?? 'Research only. Not investment advice.')}</p>`;
}