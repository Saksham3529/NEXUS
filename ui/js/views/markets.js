/**
 * Markets.
 *
 * Index detail and the horizon reference. Deliberately does not attempt a
 * full market screener - free data sources have no reliable list of all NSE
 * instruments, and a "market overview" built from the twenty names in config
 * would be a misleading thing to call a market view.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import { badge, card, emptyState, errorPanel, loadingState, notes } from '../components/ui.js';
import { candlestick, chartLegend, esc } from '../components/charts.js';

export function title() { return 'Markets'; }
export function subtitle() { return 'Index context and horizon reference'; }

export async function render(mount) {
  mount.innerHTML = loadingState('Loading market data…');

  const [contextResult, horizonsResult] = await Promise.all([api.context(), api.horizons()]);
  const horizons = horizonsResult.ok ? horizonsResult.data.horizons : [];

  mount.innerHTML = `
    ${contextBlock(contextResult)}
    <div id="index-chart-card"></div>
    ${horizonsBlock(horizons)}
  `;

  const cardHost = mount.querySelector('#index-chart-card');
  if (cardHost && contextResult.ok) {
    const first = Object.entries(contextResult.data.indices ?? {})[0];
    if (first) await loadIndexChart(cardHost, first[0], first[1].name);
    else cardHost.remove();
  }
}

function contextBlock(result) {
  if (!result.ok) {
    return card('Index Context', errorPanel(describeFailure(result), result.message, result.hint));
  }
  const d = result.data;
  const entries = Object.entries(d.indices ?? {});

  if (!entries.length) {
    return card('Index Context', emptyState(
      'No index data',
      (d.notes ?? []).join(' ') || 'The data source returned nothing for the benchmarks.',
    ));
  }

  const rows = entries.map(([alias, index]) => `
    <div class="index-row">
      <div>
        <div class="index-row__name">${esc(index.name)}</div>
        <div class="index-row__meta">${esc(alias)} · ${esc(fmt.relative(index.as_of))}</div>
      </div>
      <div>
        <div class="index-row__value ${fmt.directionClass(index.change_pct)}">${fmt.num(index.last, 2)}</div>
        <div class="index-row__value ${fmt.directionClass(index.change_pct)}">${fmt.signedPercent(index.change_pct)}</div>
      </div>
      <div>${badge(index.trend)}</div>
    </div>`).join('');

  return card('Index Context', rows + notes(d.notes, { emptyText: 'Both benchmarks reported.' }), {
    flush: true,
    note: 'Trend is derived from the index against its own 50 and 200 period averages. It is a coarse label, not a forecast.',
  });
}

async function loadIndexChart(host, alias, name) {
  const result = await api.history(alias, 'NSE', '1d', '1y', 220);
  const wrapper = document.createElement('div');
  wrapper.innerHTML = card(`${name} — one year`, `
    <div class="chart-legend" id="idx-legend"></div>
    <div id="idx-mount"><div class="skeleton skeleton--block"></div></div>
  `);
  host.replaceWith(wrapper);

  const mount = wrapper.querySelector('#idx-mount');
  const legend = wrapper.querySelector('#idx-legend');

  if (!result.ok) {
    mount.innerHTML = emptyState('Chart unavailable', result.message);
    return;
  }
  legend.innerHTML = chartLegend(result.data.overlays);
  candlestick(mount, {
    bars: result.data.bars,
    overlays: result.data.overlays,
    symbol: name,
    interval: '1d',
  });
}

function horizonsBlock(horizons) {
  if (!horizons.length) {
    return card('Horizons', emptyState('Horizon reference unavailable', 'Could not load the horizon list.'));
  }

  const body = horizons.map((h) => `
    <div class="index-row" style="align-items:flex-start">
      <div style="flex:1;min-width:0">
        <div class="index-row__name">${esc(h.name)}</div>
        <div class="index-row__meta" style="margin-top:2px">${esc(h.description)}</div>
        <p style="margin-top:var(--sp-2);font-size:var(--fs-xs);color:var(--text-dim)">
          <strong>Needs:</strong> ${esc(h.interval)} bars, at least ${h.min_bars} ·
          holds ${esc(h.holding_period)} ·
          ${h.requires_intraday ? 'intraday data required' : 'daily or longer data'} ·
          risk/trade ${(h.risk_per_trade_pct * 100).toFixed(2)}%
        </p>
        <p style="margin-top:var(--sp-1);font-size:var(--fs-xs);color:var(--text-dim)">
          <strong>Modules:</strong> ${h.modules.map(esc).join(' → ')}
        </p>
      </div>
      <a class="btn btn--ghost btn--sm" href="#/analysis/${''}">Open</a>
    </div>`).join('');

  return card('Horizons', body, {
    flush: true,
    note: 'Selecting a horizon changes which analysis runs, which data is needed, and what NEXUS states it cannot do.',
  });
}