/**
 * Dependency-free SVG charts.
 *
 * WHY HAND-WRITTEN RATHER THAN A LIBRARY
 * --------------------------------------
 * Chart.js is around 200 KB and Plotly is several megabytes; on a 4 GB machine
 * that is memory the browser takes away from the page, for two charts. These
 * render a candlestick chart in a few hundred lines, work with no network at
 * all, and cost nothing to load.
 *
 * THE RULE THAT SHAPES THE CODE
 * -----------------------------
 * A chart must never imply precision it does not have. So:
 *   - a price axis always starts near zero-relative to the data range, never
 *     silently truncated without saying so,
 *   - a crosshair reports only values actually present in the payload,
 *   - an empty or degenerate series draws an explicit empty state rather than
 *     an axis with no content,
 *   - when bars are too thin to draw individually they are aggregated, because
 *     1,400 sub-pixel candles is a grey smear pretending to be data.
 *
 * All output is escaped. Symbol names and provider messages reach the DOM.
 */

const NS = 'http://www.w3.org/2000/svg';

/* ---------------------------------------------------------------- helpers */

export const esc = (value) =>
  String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');

const el = (tag, attrs = {}) => {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, String(value));
  }
  return node;
};

const finite = (v) => typeof v === 'number' && Number.isFinite(v);

/** "Nice" axis step: 1/2/5 x 10^n, so gridlines land on readable numbers. */
function niceStep(range, targetTicks) {
  if (!(range > 0) || !targetTicks) return 1;
  const rough = range / targetTicks;
  const magnitude = Math.pow(10, Math.floor(Math.log10(rough)));
  const normalised = rough / magnitude;
  const step = normalised >= 5 ? 10 : normalised >= 2 ? 5 : normalised >= 1 ? 2 : 1;
  return step * magnitude;
}

/**
 * Thin out bars that would be sub-pixel.
 *
 * 1,400 five-minute bars in a 900px chart is 0.64px each. Drawing them
 * individually looks like a solid block and reads as continuous data when it
 * is not. Aggregating into buckets preserves the shape honestly and labels the
 * fact that it has been done.
 */
function bucketBars(bars, maxBuckets) {
  if (bars.length <= maxBuckets) return { rows: bars, buckets: 1, aggregated: false };
  const size = Math.ceil(bars.length / maxBuckets);
  const rows = [];
  for (let i = 0; i < bars.length; i += size) {
    const slice = bars.slice(i, i + size);
    if (!slice.length) continue;
    rows.push({
      t: slice[0].t,
      o: slice[0].o,
      c: slice[slice.length - 1].c,
      h: Math.max(...slice.map((b) => b.h ?? b.c)),
      l: Math.min(...slice.map((b) => b.l ?? b.c)),
      v: slice.reduce((sum, b) => sum + (b.v ?? 0), 0),
      count: slice.length,
    });
  }
  return { rows, buckets: size, aggregated: true };
}

const formatCompact = (value) => {
  const abs = Math.abs(value);
  if (abs >= 1e7) return `${(value / 1e7).toFixed(2)}Cr`;
  if (abs >= 1e5) return `${(value / 1e5).toFixed(2)}L`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(1)}K`;
  return String(Math.round(value));
};

/* ------------------------------------------------------- candlestick chart */

/**
 * Render a candlestick + volume chart.
 *
 * @param {HTMLElement} mount      container; its contents are replaced
 * @param {object}      payload    { bars: [{t,o,h,l,c,v}], overlays: {...},
 *                                   symbol, interval }
 * @param {object}      [options]  { height, showVolume }
 * @returns {object|null}          the rendered frame, for later updates
 */
export function candlestick(mount, payload, options = {}) {
  const bars = Array.isArray(payload?.bars) ? payload.bars.filter((b) => b && finite(b.c)) : [];
  mount.innerHTML = '';

  if (bars.length < 2) {
    const empty = document.createElement('div');
    empty.className = 'chart-empty';
    empty.textContent = 'Not enough price history to draw a chart.';
    mount.appendChild(empty);
    return null;
  }

  const height = options.height ?? 380;
  const showVolume = options.showVolume !== false;
  const { rows, buckets, aggregated } = bucketBars(bars, 220);

  // Margins leave room for the price axis on the right and the date axis below.
  const margin = { top: 12, right: 62, bottom: 24, left: 8 };
  const volumeHeight = showVolume ? Math.round((height - margin.top - margin.bottom) * 0.22) : 0;
  const plotWidth = 1000;
  const plotHeight = height - margin.top - margin.bottom - volumeHeight;
  const innerWidth = plotWidth - margin.left - margin.right;
  const innerHeight = plotHeight - (showVolume ? 8 : 0);

  // ---- scales -------------------------------------------------------------
  const highs = rows.map((b) => (finite(b.h) ? b.h : b.c));
  const lows = rows.map((b) => (finite(b.l) ? b.l : b.c));
  let priceMax = Math.max(...highs);
  let priceMin = Math.min(...lows);

  // A flat series has zero range; give it one so the scale is not degenerate.
  if (!(priceMax > priceMin)) {
    const pad = Math.abs(priceMax) * 0.01 || 1;
    priceMax += pad;
    priceMin -= pad;
  }
  const pad = (priceMax - priceMin) * 0.06;
  priceMax += pad;
  priceMin -= pad;

  const maxVolume = showVolume ? Math.max(...rows.map((b) => b.v ?? 0), 1) : 1;

  const x = (i) => margin.left + (rows.length === 1 ? innerWidth / 2 : (i / (rows.length - 1)) * innerWidth);
  const yPrice = (p) => margin.top + innerHeight - ((p - priceMin) / (priceMax - priceMin)) * innerHeight;
  const yVolume = (v) =>
    margin.top + innerHeight + 8 + (1 - (v ?? 0) / maxVolume) * volumeHeight;

  // ---- build --------------------------------------------------------------
  const svg = el('svg', {
    viewBox: `0 0 ${plotWidth} ${height}`,
    preserveAspectRatio: 'xMidYMid meet',
    role: 'img',
    'aria-label': `${payload.symbol ?? ''} ${payload.interval ?? ''} candlestick chart, ${rows.length} bars`.trim(),
  });

  // Gridlines and price labels.
  const grid = el('g', { class: 'chart-grid' });
  const axis = el('g', { class: 'chart-axis' });
  const priceStep = niceStep(priceMax - priceMin, 5);
  for (let price = Math.ceil(priceMin / priceStep) * priceStep; price <= priceMax; price += priceStep) {
    const yy = yPrice(price);
    if (yy < margin.top || yy > margin.top + innerHeight) continue;
    grid.appendChild(el('line', { x1: margin.left, y1: yy, x2: margin.left + innerWidth, y2: yy }));
    const label = el('text', { x: margin.left + innerWidth + 6, y: yy + 3, 'text-anchor': 'start' });
    label.textContent = price >= 1000 ? price.toFixed(0) : price.toFixed(2);
    axis.appendChild(label);
  }
  svg.appendChild(grid);
  svg.appendChild(axis);

  // Date labels, roughly six.
  const labelCount = Math.min(6, rows.length);
  const dateAxis = el('g', { class: 'chart-axis' });
  const stride = Math.max(1, Math.floor(rows.length / labelCount));
  for (let i = 0; i < rows.length; i += stride) {
    const stamp = new Date(rows[i].t);
    const text = el('text', {
      x: x(i),
      y: height - 8,
      'text-anchor': i === 0 ? 'start' : 'middle',
    });
    text.textContent = Number.isNaN(stamp.getTime())
      ? ''
      : stamp.toLocaleDateString(undefined, { day: '2-digit', month: 'short' });
    dateAxis.appendChild(text);
  }
  svg.appendChild(dateAxis);

  // Volume.
  if (showVolume) {
    const volumeGroup = el('g');
    rows.forEach((bar, i) => {
      const rising = (bar.c ?? bar.o) >= (bar.o ?? bar.c);
      const barWidth = Math.max(0.7, (innerWidth / rows.length) * 0.7);
      volumeGroup.appendChild(el('rect', {
        x: x(i) - barWidth / 2,
        y: yVolume(bar.v),
        width: barWidth,
        height: Math.max(0.5, margin.top + innerHeight + 8 + volumeHeight - yVolume(bar.v)),
        class: rising ? 'chart-vol-up' : 'chart-vol-down',
      }));
    });
    svg.appendChild(volumeGroup);
  }

  // Candles. Wicks are lines and bodies are rects; at one-pixel bodies a rect
  // disappears, so the minimum height is 1.
  const candleGroup = el('g');
  const bodyWidth = Math.max(0.8, (innerWidth / rows.length) * 0.62);
  rows.forEach((bar, i) => {
    const open = finite(bar.o) ? bar.o : bar.c;
    const close = bar.c;
    const rising = close >= open;
    const cls = rising ? 'up' : 'down';

    const wickTop = yPrice(finite(bar.h) ? bar.h : Math.max(open, close));
    const wickBottom = yPrice(finite(bar.l) ? bar.l : Math.min(open, close));
    candleGroup.appendChild(el('line', {
      x1: x(i), y1: wickTop, x2: x(i), y2: wickBottom,
      class: `chart-wick-${cls}`,
      'stroke-width': 1,
    }));

    const bodyTop = yPrice(Math.max(open, close));
    const bodyBottom = yPrice(Math.min(open, close));
    candleGroup.appendChild(el('rect', {
      x: x(i) - bodyWidth / 2,
      y: bodyTop,
      width: bodyWidth,
      height: Math.max(1, bodyBottom - bodyTop),
      class: `chart-candle-${cls}`,
    }));
  });
  svg.appendChild(candleGroup);

  // Overlays. A line only starts where the indicator actually exists - a
  // 20-period average is undefined for the first 19 bars, and drawing it from
  // the first bar would invent 19 values.
  //
  // WHY POINTS ARE CLAMPED
  // ----------------------
  // The window returned by the API is a TAIL of a longer frame, so an overlay
  // computed over the full history can sit above every visible high at the left
  // edge - a 50-period average of a stock that has fallen for a year is often
  // well above the current price. Drawn raw, that line renders at a NEGATIVE y
  // and, because the SVG is allowed to overflow, escapes upward across the
  // price axis labels.
  //
  // Clamping to the plot rectangle pins it to the top edge until it enters the
  // visible range. The alternative - stretching the axis to fit - would squash
  // the candles to accommodate a moving average, which is the wrong trade for a
  // chart whose job is to show price action.
  const overlays = payload.overlays || {};
  const plotTop = margin.top;
  const plotBottom = margin.top + innerHeight;
  const clampY = (value) => Math.min(plotBottom, Math.max(plotTop, value));

  for (const [key, values] of Object.entries(overlays)) {
    if (!Array.isArray(values) || !values.length) continue;
    const points = [];
    for (let i = 0; i < values.length; i += 1) {
      if (finite(values[i])) points.push(`${x(i).toFixed(2)},${clampY(yPrice(values[i])).toFixed(2)}`);
    }
    if (points.length < 2) continue;
    svg.appendChild(el('polyline', {
      points: points.join(' '),
      class: `chart-line chart-line--${key}`,
    }));
  }

  // Crosshair, drawn on hover.
  const crosshair = el('g', { class: 'chart-crosshair', style: 'display:none' });
  const vLine = el('line', { y1: margin.top, y2: margin.top + innerHeight + (showVolume ? volumeHeight + 8 : 0) });
  const hLine = el('line', { x1: margin.left, x2: margin.left + innerWidth });
  crosshair.appendChild(vLine);
  crosshair.appendChild(hLine);
  svg.appendChild(crosshair);

  const tooltip = document.createElement('div');
  tooltip.className = 'chart-tooltip';
  tooltip.hidden = true;

  mount.classList.add('chart-frame');
  mount.appendChild(svg);
  mount.appendChild(tooltip);

  const onMove = (event) => {
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    // Map client pixels back into viewBox units, which the responsive scaling
    // may have stretched.
    const scale = plotWidth / rect.width;
    const localX = (event.clientX - rect.left) * scale;
    const ratio = (localX - margin.left) / innerWidth;
    const index = Math.round(ratio * (rows.length - 1));
    if (index < 0 || index >= rows.length) return;

    const bar = rows[index];
    const cx = x(index);
    const cy = yPrice(bar.c);

    crosshair.style.display = '';
    vLine.setAttribute('x1', cx);
    vLine.setAttribute('x2', cx);
    hLine.setAttribute('y1', cy);
    hLine.setAttribute('y2', cy);

    const stamp = new Date(bar.t);
    const change = finite(bar.o) && bar.o !== 0 ? ((bar.c - bar.o) / bar.o) * 100 : null;
    const rowsHtml = [
      ['O', bar.o], ['H', bar.h], ['L', bar.l], ['C', bar.c],
    ]
      .filter(([, v]) => finite(v))
      .map(([k, v]) => `<div class="chart-tooltip__row"><span>${k}</span><span>${v.toFixed(2)}</span></div>`)
      .join('');

    tooltip.innerHTML = `
      <div class="chart-tooltip__time">${esc(
        Number.isNaN(stamp.getTime()) ? bar.t : stamp.toLocaleString(undefined, {
          day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
        })
      )}</div>
      ${rowsHtml}
      ${finite(change) ? `<div class="chart-tooltip__row"><span>chg</span><span class="${change >= 0 ? 'up' : 'down'}">${change >= 0 ? '+' : ''}${change.toFixed(2)}%</span></div>` : ''}
      ${showVolume && finite(bar.v) ? `<div class="chart-tooltip__row"><span>vol</span><span>${formatCompact(bar.v)}</span></div>` : ''}
    `;
    tooltip.hidden = false;

    // Position within the mount, flipping before the edge so it never leaves it.
    const px = (cx / plotWidth) * rect.width;
    const py = (cy / plotHeight) * rect.height;
    const tipWidth = tooltip.offsetWidth || 160;
    const left = px + 14 + tipWidth > rect.width ? px - tipWidth - 14 : px + 14;
    tooltip.style.left = `${Math.max(0, left)}px`;
    tooltip.style.top = `${Math.max(0, py - 10)}px`;
  };

  const onLeave = () => {
    crosshair.style.display = 'none';
    tooltip.hidden = true;
  };

  svg.addEventListener('mousemove', onMove);
  svg.addEventListener('mouseleave', onLeave);

  return { svg, rows, aggregated, buckets };
}

/* -------------------------------------------------------------- sparkline */

/**
 * A minimal price line, no axes. For a dashboard tile where the SHAPE is the
 * point and the numbers are already shown beside it.
 */
export function sparkline(values, options = {}) {
  const clean = (values ?? []).filter(finite);
  if (clean.length < 2) return '<div class="chart-empty">no data</div>';

  const width = options.width ?? 160;
  const height = options.height ?? 40;
  const min = Math.min(...clean);
  const max = Math.max(...clean);
  const range = max - min || 1;
  const points = clean
    .map((v, i) => `${((i / (clean.length - 1)) * width).toFixed(1)},${(height - ((v - min) / range) * height).toFixed(1)}`)
    .join(' ');

  const rising = clean[clean.length - 1] >= clean[0];
  const colour = rising ? 'var(--bull)' : 'var(--bear)';

  return `<svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}"
               role="img" aria-label="price trend" style="width:100%;height:auto">
    <polyline points="${points}" fill="none" stroke="${colour}" stroke-width="1.5"
              stroke-linejoin="round" stroke-linecap="round"/>
  </svg>`;
}

/* ------------------------------------------------------- equity / drawdown */

/**
 * Backtest equity curve with a drawdown panel underneath.
 *
 * @param {HTMLElement} mount    container; contents replaced
 * @param {object}      payload  { strategy: [{t,e}], benchmark: [{t,e}],
 *                                 initialCapital, bucket, downsampled }
 * @param {object}      [options]
 * @returns {object|null}        the rendered frame
 *
 * WHY THE Y AXIS STARTS AT ZERO
 * -----------------------------
 * Every other instinct in chart design says "fit the axis to the data". Here
 * that instinct is wrong. An equity curve that goes from 100,000 to 104,000 is a
 * 4% move; fitted to the data it becomes a mountain range with cliffs, and the
 * slope on screen implies a volatility and a magnitude that do not exist. On the
 * one screen where a user is most likely to talk themselves into a trade, a
 * chart that exaggerates is the worst possible default.
 *
 * So the axis is anchored at 0 always. A 4% gain looks like a 4% gain. The
 * dashed line at the starting capital makes small moves legible without
 * distorting them, because it is a labelled reference rather than a rescaled
 * axis.
 *
 * WHY THERE IS A DRAWDOWN PANEL
 * -----------------------------
 * The equity line alone is a flattering picture. A strategy that finished at
 * 100,000 having fallen to 60,000 on the way looks like it did nothing; a
 * strategy that finished at 104,000 having never fallen more than 4,000 is
 * genuinely different. The shaded panel underneath is where that difference
 * becomes visible, and it is the reason to read the equity line at all.
 */
export function equityCurve(mount, payload, options = {}) {
  const strategy = Array.isArray(payload?.strategy)
    ? payload.strategy.filter((p) => p && finite(p.e)) : [];
  const benchmark = Array.isArray(payload?.benchmark)
    ? payload.benchmark.filter((p) => p && finite(p.e)) : [];

  mount.innerHTML = '';

  if (strategy.length < 2) {
    const empty = document.createElement('div');
    empty.className = 'chart-empty';
    empty.textContent = 'Not enough equity points to draw a curve.';
    mount.appendChild(empty);
    return null;
  }

  const height = options.height ?? 340;
  const drawdownHeight = 72;
  const margin = { top: 14, right: 74, bottom: 26, left: 10 };
  const width = 1000;
  const plotHeight = height - margin.top - margin.bottom - drawdownHeight - 10;
  const innerWidth = width - margin.left - margin.right;
  const innerHeight = plotHeight;

  const capital = finite(payload.initialCapital) ? payload.initialCapital : strategy[0].e;

  // Zero-anchored, padded only at the top so the final value is never clipped.
  const all = strategy.concat(benchmark).map((p) => p.e);
  const rawMax = Math.max(...all, capital);
  const rawMin = Math.min(...all, capital);
  const yMax = rawMax > 0 ? rawMax * 1.08 : rawMax + 1;
  // Never let the floor rise above zero; that is the whole point of the axis.
  const yMin = 0;
  const span = yMax - yMin || 1;

  const n = strategy.length;
  const x = (i) => margin.left + (n === 1 ? innerWidth / 2 : (i / (n - 1)) * innerWidth);
  const y = (v) => margin.top + innerHeight - ((v - yMin) / span) * innerHeight;
  const yDrawdown = (d) => margin.top + innerHeight + 10 + (d * drawdownHeight);

  const svg = el('svg', {
    viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: 'xMidYMid meet',
    role: 'img',
    'aria-label': `Backtest equity curve, ${n} points, strategy against buy and hold`,
  });

  // ---- gridlines and the value axis ---------------------------------------
  const grid = el('g', { class: 'chart-grid' });
  const axis = el('g', { class: 'chart-axis' });
  const step = niceStep(span, 5);
  for (let value = Math.ceil(yMin / step) * step; value <= yMax; value += step) {
    const yy = y(value);
    // Clamped to the plot rect. An unclamped overlay is how the moving-average
    // lines ended up painted over the price axis.
    if (yy < margin.top || yy > margin.top + innerHeight) continue;
    grid.appendChild(el('line', {
      x1: margin.left, y1: yy, x2: margin.left + innerWidth, y2: yy,
    }));
    const label = el('text', {
      x: margin.left + innerWidth + 6, y: yy + 3, 'text-anchor': 'start',
    });
    label.textContent = value >= 1000
      ? `${Math.round(value / 1000)}k`
      : value.toFixed(0);
    axis.appendChild(label);
  }
  svg.appendChild(grid);
  svg.appendChild(axis);

  // ---- the starting-capital reference -------------------------------------
  // Always drawn, because "did this end above where it started" is the first
  // question and the equity line alone answers it only obliquely.
  const capitalY = y(capital);
  if (capitalY >= margin.top && capitalY <= margin.top + innerHeight) {
    svg.appendChild(el('line', {
      class: 'chart-baseline',
      x1: margin.left, y1: capitalY, x2: margin.left + innerWidth, y2: capitalY,
    }));
    const capLabel = el('text', {
      class: 'chart-axis__muted',
      x: margin.left + 2, y: capitalY - 4, 'text-anchor': 'start',
    });
    capLabel.textContent = 'start';
    svg.appendChild(capLabel);
  }

  // ---- date labels ---------------------------------------------------------
  const dateAxis = el('g', { class: 'chart-axis' });
  const labelCount = Math.min(6, n);
  const stride = Math.max(1, Math.floor(n / labelCount));
  for (let i = 0; i < n; i += stride) {
    const stamp = strategy[i].t;
    if (stamp == null) continue;
    const text = el('text', {
      x: x(i), y: height - margin.bottom + 16,
      'text-anchor': i === 0 ? 'start' : 'middle',
    });
    text.textContent = new Date(stamp * 1000).toLocaleDateString(undefined,
      { month: 'short', year: '2-digit' });
    dateAxis.appendChild(text);
  }
  svg.appendChild(dateAxis);

  // ---- benchmark, drawn first so the strategy sits on top ------------------
  if (benchmark.length >= 2) {
    const pts = benchmark
      .map((p, i) => `${x(i).toFixed(1)},${y(p.e).toFixed(1)}`)
      .join(' ');
    svg.appendChild(el('polyline', {
      class: 'chart-line chart-line--benchmark',
      points: pts, fill: 'none',
    }));
  }

  const strategyPts = strategy
    .map((p, i) => `${x(i).toFixed(1)},${y(p.e).toFixed(1)}`)
    .join(' ');
  svg.appendChild(el('polyline', {
    class: 'chart-line chart-line--strategy',
    points: strategyPts, fill: 'none',
  }));

  // ---- drawdown panel ------------------------------------------------------
  // Recomputed from the points that survived thinning, so it is a picture of
  // what is on screen. The exact figure is in the metrics and is computed over
  // every bar; the note below the chart says which is which.
  let peak = strategy[0].e;
  const drawdowns = strategy.map((p) => {
    peak = Math.max(peak, p.e);
    return peak > 0 ? Math.max(0, (peak - p.e) / peak) : 0;
  });
  const worst = Math.max(...drawdowns, 0);
  // Always give the panel a visible scale, even at a 0.3% drawdown, so a flat
  // shaded area reads as "small" rather than as "nothing happened".
  const ddScale = worst > 0.02 ? worst : 0.02;

  const ddTop = margin.top + innerHeight + 10;
  svg.appendChild(el('line', {
    class: 'chart-grid',
    x1: margin.left, y1: ddTop, x2: margin.left + innerWidth, y2: ddTop,
  }));

  const ddPath = drawdowns
    .map((d, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${yDrawdown(d / ddScale).toFixed(1)}`)
    .join(' ');
  const area = `${ddPath} L${x(n - 1).toFixed(1)},${ddTop} L${margin.left},${ddTop} Z`;
  svg.appendChild(el('path', { class: 'chart-drawdown', d: area }));

  const ddLabel = el('text', { class: 'chart-axis', x: margin.left + innerWidth + 6, y: ddTop + 10 });
  ddLabel.textContent = `${(worst * 100).toFixed(1)}%`;
  axis.appendChild(ddLabel);
  const ddAxisLabel = el('text', { class: 'chart-axis__muted', x: margin.left + innerWidth + 6, y: ddTop + 22 });
  ddAxisLabel.textContent = 'peak to trough';
  axis.appendChild(ddAxisLabel);

  mount.appendChild(svg);

  const notes = [];
  if (payload.downsampled) {
    notes.push(`Every ${payload.bucket} bars. The drawdown above is from these points; `
      + `the exact figure on the metrics tile is computed over every bar.`);
  }
  if (notes.length) {
    const note = document.createElement('p');
    note.className = 'card__note';
    note.textContent = notes.join(' ');
    mount.appendChild(note);
  }

  return { points: n, worstDrawdown: worst };
}

/* ---------------------------------------------------------------- legend */

/** The overlay legend, shown only for lines that actually have points. */
export function chartLegend(overlays) {
  const names = { sma20: 'SMA 20', sma50: 'SMA 50', vwap: 'VWAP' };
  // Note the single-element destructure. `Object.entries` yields [key, value]
  // pairs, so `[key, label]` would bind the VALUE - an array of numbers - and
  // print it as the legend text.
  const shown = Object.keys(overlays ?? {}).filter((key) => {
    const values = overlays[key];
    return Array.isArray(values) && values.some((value) => typeof value === 'number' && Number.isFinite(value));
  });
  if (!shown.length) return '';
  return `<div class="chart-legend">${shown
    .map((key) => `
      <span class="chart-legend__item">
        <span class="chart-legend__swatch chart-legend__swatch--${esc(key)}"></span>${esc(names[key] ?? key)}
      </span>`)
    .join('')}</div>`;
}