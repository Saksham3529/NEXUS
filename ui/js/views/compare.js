/**
 * COMPARE
 * =======
 *
 * Two or more stocks, one horizon, side by side.
 *
 * WHAT IT REUSES
 * --------------
 * One `api.verdict` request per stock. That is the same endpoint the assessment
 * card is built from, and it already carries the measured shares, the sample
 * size, the evidence grade, the data status, the supporting factors and the
 * opposing factors. So there is no comparison engine here - the comparison is a
 * table over results that were computed independently and already exist.
 *
 * It deliberately does NOT call `/api/assessment`, which would also run a
 * backtest per stock. A comparison is about the evidence for the horizons, and
 * a backtest is not part of what the columns promise; spending 50-90 ms plus a
 * full strategy run per symbol on data the table never shows would be the wrong
 * trade on a 4 GB machine.
 *
 * WHAT IT REFUSES
 * ---------------
 * Withheld probabilities print "not published", never 0%. A refused verdict keeps
 * its row and its reason, because "NEXUS could not measure this" is information.
 * A row is never dropped because its number was inconvenient.
 */

import { api, describeFailure } from '../api.js';
import { badge, card, errorPanel, loadingState, statTile, valueOrDash } from '../components/ui.js';
import { esc } from '../components/charts.js';
import { voicePanelHtml, wireVoicePanel } from '../components/voice_panel.js';

let current = { symbols: [], horizon: 'swing' };
let voiceHandlers = {};

export async function init() {
  // The compare view has no horizon picker of its own; the route carries it.
}

/** Parse `#/compare/TCS,INFY/swing`. */
export function parseRoute(segments) {
  const [raw, horizon] = segments;
  const symbols = String(raw ?? '')
    .split(',')
    .map((s) => s.trim().toUpperCase())
    .filter(Boolean);
  return { symbols, horizon: horizon || 'swing' };
}

export function title() {
  return current.symbols.length
    ? `Compare ${current.symbols.join(' · ')}`
    : 'Compare';
}

export function subtitle() {
  if (!current.symbols.length) return 'Pick two or more stocks.';
  return `${current.symbols.length} stocks · ${String(current.horizon).replace('_', ' ')} · `
    + 'one measured verdict each, from the same engine.';
}

/** The route is the only source of state, so there is nothing to navigate to. */
export function navigate() {}

export async function render(mount, segments) {
  current = parseRoute(segments);
  voiceHandlers = {};

  if (!current.symbols.length) {
    mount.innerHTML = card('Compare', `
      <p class="empty__hint" style="padding:var(--sp-3)">
        Ask for a comparison, for example: compare TCS and Infosys for swing.
      </p>
    `);
    return;
  }

  mount.innerHTML = voicePanelHtml()
    + loadingState(`Measuring ${current.symbols.join(', ')} on the same basis.`);

  // Sequential, not parallel. Six providers at once on a 4 GB machine is how you
  // get an out-of-memory on the box that matters; and the cache means the
  // requests are already warm for anything the user has looked at today.
  const rows = [];
  for (const symbol of current.symbols) {
    const result = await api.verdict(symbol, 'NSE', current.horizon);
    rows.push({
      symbol,
      ok: result.ok === true,
      data: result.ok ? result.data : null,
      error: result.ok ? null : describeFailure(result),
    });
  }

  mount.innerHTML = voicePanelHtml() + `<div class="prob-compare">${
    rows.map(compareRow).join('')
  }</div>` + methodologyNote(rows);

  await wireVoicePanel(mount, { symbol: current.symbols[0], horizon: current.horizon },
    voiceHandlers);

  // A comparison is read, not narrated, so nothing is spoken unless asked.
}

/** One row. Always rendered, even when the measurement was refused. */
function compareRow(row) {
  if (!row.ok || !row.data) {
    return `
      <div class="card prob-compare__card">
        <div class="card__head"><span class="card__title">${esc(row.symbol)}</span>
          ${badge('DATA UNAVAILABLE', 'nodata')}</div>
        <p class="empty__hint">${esc(row.error ?? 'Not measured.')}</p>
        <p class="index-row__meta">
          NEXUS cannot get data for this ticker from the current provider. That is
          not the same as the company not existing.
        </p>
      </div>`;
  }

  const d = row.data;
  const state = String(d.state ?? '');
  const tone = {
    favourable: 'bull', neutral: 'flat',
    unfavourable: 'bear', 'insufficient evidence': 'nodata',
  }[state] ?? 'muted';
  const headline = state.toUpperCase();
  const available = d.available === true && d.favourable_pct !== null;

  const support = (d.supporting ?? [])[0];
  const against = (d.opposing ?? [])[0];

  return `
    <div class="card prob-compare__card">
      <div class="card__head">
        <span class="card__title">${esc(d.symbol ?? row.symbol)}</span>
        ${badge(headline, tone)}
        ${d.data_status ? badge(String(d.data_status).toUpperCase(), 'muted') : ''}
      </div>

      <div class="grid grid--3" style="gap:var(--sp-3)">
        ${statTile('Positive', valueOrDash(d.favourable_pct, (v) => `${v.toFixed(1)}%`),
                   available ? 'favourable outcome' : 'not published')}
        ${statTile('Negative', valueOrDash(d.unfavourable_pct, (v) => `${v.toFixed(1)}%`),
                   available ? 'adverse outcome' : 'not published')}
        ${statTile('Sample', String(d.sample_size ?? 0),
                   `evidence ${d.evidence ?? 'LOW'}`)}
      </div>

      ${available && Number.isFinite(Number(d.separation)) ? `
        <p class="index-row__meta">
          Gap between the two shares: ${Number(d.separation).toFixed(1)} points,
          against ${esc(String(d.margin_applied))} points required for a
          directional reading at ${esc(d.evidence ?? 'LOW')} evidence.
        </p>` : ''}

      ${available ? '' : `<p class="prob-refused">
        <strong>Probability unavailable.</strong>
        ${esc((d.reasons ?? [])[0] ?? 'The evidence was insufficient.')}
      </p>`}

      <p class="field__label" style="margin-top:var(--sp-3)">Key supporting factor</p>
      <p class="index-row__meta">${support ? esc(support) : 'None recorded.'}</p>

      <p class="field__label" style="margin-top:var(--sp-3)">Key risk</p>
      <p class="index-row__meta">${against ? esc(against) : 'None recorded.'}</p>

      ${(d.data_status_note) ? `
        <p class="index-row__meta" style="margin-top:var(--sp-3)">${esc(d.data_status_note)}</p>` : ''}
    </div>`;
}

/**
 * The note under the table.
 *
 * Says how many rows were refused, because a comparison where two of three rows
 * read "not published" is a very different thing from one where all three have
 * numbers, and a reader should not have to count the table to notice.
 */
function methodologyNote(rows) {
  const refused = rows.filter((r) => !r.ok || r.data?.available !== true);
  const providers = new Set(rows.map((r) => r.data?.data_status).filter(Boolean));

  return `
    <div class="prob-compare__note">
      <p class="field__label">How this table was produced</p>
      <p class="index-row__meta">
        Each row is one independent measurement from the same evidence engine, at the
        same horizon. There is no combined score and no ranking: the stocks are not
        weighted against each other, because averaging several verdicts would produce
        a number with no sample size attached.
      </p>
      ${refused.length ? `<p class="index-row__meta">
        ${refused.length} of ${rows.length} rows published no percentage
        (${refused.map((r) => r.symbol).join(', ')}). Those rows are kept rather than
        dropped, because "NEXUS could not measure this" is a result too.
      </p>` : ''}
      ${providers.size > 1 ? `<p class="index-row__meta">
        The rows report ${providers.size} different data statuses
        (${[...providers].join(', ')}), so they are not all describing the same
        freshness. Read them with that in mind.
      </p>` : ''}
      <p class="index-row__meta">
        Research tool. Not a recommendation, not a prediction, and NEXUS cannot
        place an order.
      </p>
    </div>`;
}