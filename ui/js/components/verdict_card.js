/**
 * NEXUS VERDICT CARD
 * ==================
 *
 * Renders one word - FAVOURABLE, NEUTRAL, UNFAVOURABLE or INSUFFICIENT EVIDENCE -
 * with the measured numbers behind it and the limits on it.
 *
 * WHAT IS DELIBERATELY NOT HERE
 * -----------------------------
 * There is no BUY, SELL or HOLD button, and no execution control of any kind.
 * This card reports what the historical comparable cases did. Acting on it is the
 * reader's decision, made with their own risk tolerance, and a button that said
 * otherwise would be NEXUS advising when it has only measured.
 *
 * A WITHHELD PERCENTAGE IS SHOWN AS WITHHELD
 * -----------------------------------------
 * When the engine declined to produce a percentage it sends `null`, and this card
 * prints "not published" rather than a zero, a dash or a 50%. The engine withholds
 * those numbers precisely so that a twelve-observation count cannot be read as a
 * frequency; a UI that filled the blank would undo that. `tests/frontend/
 * check_voice.mjs` asserts the card never renders a number the payload did not
 * contain.
 */

import { esc } from './charts.js';
import { badge, card, notes, statTile } from './ui.js';

const TONE = {
  favourable: 'bull',
  neutral: 'flat',
  unfavourable: 'bear',
  'insufficient evidence': 'nodata',
};

const HEADLINE = {
  favourable: 'FAVOURABLE',
  neutral: 'NEUTRAL',
  unfavourable: 'UNFAVOURABLE',
  'insufficient evidence': 'INSUFFICIENT EVIDENCE',
};

/** A percentage the payload published, or an explicit statement that it did not. */
function pct(value) {
  if (value === null || value === undefined) return 'not published';
  return `${Number(value).toFixed(1)}%`;
}

/**
 * The three-segment strip.
 *
 * Widths come only from published percentages, so a withheld conditional draws
 * an empty bar. That is the honest rendering - a full-width bar would imply a
 * measurement that was never made.
 */
function splitBar(conditional) {
  const up = Number(conditional?.favourable_pct);
  const down = Number(conditional?.unfavourable_pct);
  const flat = Number(conditional?.neutral_pct);
  const safe = (v) => (Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : 0);
  return `
    <div class="prob-bar" role="img"
         aria-label="positive ${pct(conditional?.favourable_pct)}, negative ${pct(conditional?.unfavourable_pct)}, neutral ${pct(conditional?.neutral_pct)}">
      <span class="prob-bar__up"   style="width:${safe(up)}%"></span>
      <span class="prob-bar__flat" style="width:${safe(flat)}%"></span>
      <span class="prob-bar__down" style="width:${safe(down)}%"></span>
    </div>`;
}

function factorList(title, items, kind) {
  if (!Array.isArray(items) || !items.length) return '';
  return `
    <p class="field__label up">${esc(title)}</p>
    <ul class="prob-factors prob-factors--${kind}">
      ${items.map((item) => `<li>${esc(item)}</li>`).join('')}
    </ul>`;
}

function bulletList(title, items) {
  if (!Array.isArray(items) || !items.length) return '';
  return `
    <p class="field__label" style="margin-top:var(--sp-3)">${esc(title)}</p>
    <ul class="prob-reasons">${items.map((i) => `<li>${esc(i)}</li>`).join('')}</ul>`;
}

/**
 * The outcome definition, so "positive 68%" is never a bare number.
 *
 * Rendered from the payload's own `outcome_definition`, which was built for this
 * horizon's forward window. A static paragraph would be wrong for four horizons
 * out of five.
 */
function outcomeDefinition(definition) {
  if (!definition || definition.available === false) return '';
  return `
    <details class="prob-details">
      <summary>What counted as positive, negative and sideways</summary>
      <dl class="dl">
        <dt>Positive outcome</dt><dd>${esc(definition.favourable ?? '')}</dd>
        <dt>Negative outcome</dt><dd>${esc(definition.unfavourable ?? '')}</dd>
        <dt>Sideways</dt><dd>${esc(definition.neutral ?? '')}</dd>
        <dt>Measured on</dt><dd>${esc(definition.measured_on ?? '')}</dd>
        <dt>Sideways band</dt>
        <dd>${esc(definition.sideways_band_pct != null
    ? `${definition.sideways_band_pct}% (${definition.sideways_band_rule})`
    : (definition.sideways_band_rule ?? ''))}</dd>
        <dt>Minimum sample</dt>
        <dd>${esc(String(definition.min_samples_for_a_percentage ?? ''))} comparable
            bars before any percentage is published</dd>
      </dl>
      ${definition.note ? `<p class="index-row__meta">${esc(definition.note)}</p>` : ''}
    </details>`;
}

/**
 * How current the data is.
 *
 * Rendered prominently because a verdict built on stale bars is a different
 * claim from one built on today's. Cached and delayed are stated as themselves
 * and never as live.
 */
function freshness(verdict) {
  const status = String(verdict?.data_status ?? '');
  if (!status) return '';
  const tone = status === 'live' ? 'bull'
    : status === 'data unavailable' ? 'nodata'
      : 'muted';
  return `
    <p class="prob-freshness">
      ${badge(status.toUpperCase(), tone)}
      ${verdict.data_status_note ? `<span class="index-row__meta">${esc(verdict.data_status_note)}</span>` : ''}
    </p>`;
}

/**
 * Render the card.
 *
 * Args:
 *   verdict:  the /api/verdict payload.
 *   options:  { compact } - compact drops the supporting/opposing lists for use
 *             inside the voice panel, where the numbers are the point and the
 *             factors are already on the screen underneath.
 */
export function verdictCard(verdict, options = {}) {
  if (!verdict || verdict.ok === false) {
    return card('NEXUS verdict', `
      <p class="empty__hint" style="padding:var(--sp-3)">
        No verdict${verdict?.message ? ` — ${esc(verdict.message)}` : '.'}
      </p>
    `);
  }

  const state = String(verdict.state ?? '');
  const available = verdict.available === true && verdict.favourable_pct !== null;
  const tone = TONE[state] ?? 'muted';
  const headline = HEADLINE[state] ?? String(state).toUpperCase();

  const probability = verdict.probability_payload
    ?? verdict.probability
    ?? {};
  const baseline = probability?.baseline ?? {};

  const body = `
    <div class="prob-verdict">
      <div class="prob-verdict__word">
        <span class="field__label">NEXUS VERDICT</span>
        <strong class="prob-verdict__value prob-verdict__value--${esc(tone)}">${esc(headline)}</strong>
      </div>
      ${freshness(verdict)}
    </div>

    ${available ? '' : `<p class="prob-refused">
      <strong>Probability unavailable.</strong>
      NEXUS did not publish a percentage for this stock at this horizon, and will
      not estimate one. The reasons are below.
    </p>`}

    <div class="grid grid--3" style="gap:var(--sp-3);margin:var(--sp-3) 0">
      ${statTile('Positive scenario', pct(verdict.favourable_pct),
                 available ? 'favourable outcome occurred' : 'not enough evidence')}
      ${statTile('Negative scenario', pct(verdict.unfavourable_pct),
                 available ? 'adverse outcome occurred' : 'not enough evidence')}
      ${statTile('Evidence strength', badge(verdict.evidence ?? 'LOW',
                                            (verdict.evidence === 'HIGH' ? 'bull'
  : verdict.evidence === 'MEDIUM' ? 'warn' : 'flat')),
                 `sample size ${esc(String(verdict.sample_size ?? 0))}`)}
    </div>

    ${available ? splitBar(probability?.conditional ?? {}) : ''}

    ${available && Number.isFinite(Number(verdict.separation)) ? `
      <p class="index-row__meta">
        The gap between the two shares is ${Number(verdict.separation).toFixed(1)}
        points, and ${esc(String(verdict.margin_applied))} points is what
        ${esc(verdict.evidence ?? 'LOW')} evidence requires before NEXUS calls a
        direction. Those are decision thresholds, not chances.
      </p>` : ''}

    ${baseline.sample_size ? `
      <p class="field__label" style="margin-top:var(--sp-4)">Against the baseline</p>
      <p class="index-row__meta">
        Every bar in the window went up by more than the sideways band
        ${esc(pct(baseline.favourable_pct))} of the time and down
        ${esc(pct(baseline.unfavourable_pct))} of the time, over
        ${esc(String(baseline.sample_size))} bars. This rule fires on
        ${esc(String(verdict.sample_size ?? 0))} of them, so the comparison shows
        how much the rule itself changes the picture.
      </p>` : ''}

    ${bulletList('Why NEXUS reached this result', verdict.reasons)}

    ${options.compact ? '' : factorList('Supporting', verdict.supporting, 'pro')}
    ${options.compact ? '' : factorList('Opposing and risk factors', verdict.opposing, 'con')}

    ${bulletList('Risk and limitations', verdict.limitations)}

    ${verdict.method ? `
      <p class="field__label" style="margin-top:var(--sp-4)">Method</p>
      <p class="index-row__meta">${esc(verdict.method)}</p>` : ''}

    ${outcomeDefinition(verdict.outcome_definition)}

    ${notes(verdict.disclaimer ? [verdict.disclaimer] : [])}
  `;

  return card(`NEXUS verdict — ${esc(verdict.symbol ?? '')}`, body, {
    note: 'A reading of comparable past cases. Not a recommendation, not a '
        + 'prediction, and no guaranteed outcome is possible or implied.',
  });
}

/** The bare word, for a chip or a toast. */
export function verdictChip(verdict) {
  if (!verdict || verdict.ok === false) return '';
  const state = String(verdict.state ?? '');
  return badge(HEADLINE[state] ?? state.toUpperCase(), TONE[state] ?? 'muted');
}

export { HEADLINE as VERDICT_HEADLINE, TONE as VERDICT_TONE };