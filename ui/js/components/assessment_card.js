/**
 * FINAL NEXUS ASSESSMENT CARD
 * ===========================
 *
 * The one answer, after the analysis has finished. Prominent header, then four
 * expandable sections: WHY, RISKS, METHODOLOGY, DATA STATUS.
 *
 * WHAT IS VISIBLE WITHOUT EXPANDING ANYTHING
 * -------------------------------------------
 *   NEXUS VERDICT — the word, in large type
 *   the one-sentence statement
 *   Positive %   Negative %   Evidence strength   Sample size
 *   Data status
 *
 * That is the set of numbers somebody should be able to read in three seconds.
 * Everything else in this project is behind it.
 *
 * THE VERDICT WORD IS NOT COMPUTED HERE
 * --------------------------------------
 * It arrives in the payload. This card has no thresholds and no arithmetic of its
 * own beyond formatting, so the card and the spoken answer cannot disagree, and
 * neither can drift from the engine that produced them.
 *
 * A WITHHELD PERCENTAGE IS SHOWN AS WITHHELD
 * -----------------------------------------
 * When the evidence was insufficient the engine sends `null`. This prints "not
 * published", never 0%, never 50%. The engine withholds those numbers precisely
 * so a zero-observation count cannot read as a frequency.
 *
 * NO EXECUTION CONTROL
 * --------------------
 * There is no button anywhere in this card. Nothing here places an order, and a
 * test asserts the rendered HTML contains no buy/sell/order attribute.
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

const DATA_TONE = {
  live: 'bull',
  delayed: 'muted',
  cached: 'warn',
  'market closed': 'muted',
  'data unavailable': 'nodata',
};

/** A published percentage, or an explicit statement that none was. */
function pct(value) {
  if (value === null || value === undefined) return 'not published';
  return `${Number(value).toFixed(1)}%`;
}

function factorItems(items, tone) {
  if (!Array.isArray(items) || !items.length) {
    return `<li class="prob-factors__empty">None of the modules NEXUS ran pointed this way.</li>`;
  }
  return items.map((f) => `
    <li class="prob-factor prob-factor--${tone}">
      <span class="prob-factor__label">${esc(f.label)}</span>
      <span class="prob-factor__detail">${esc(f.detail)}</span>
    </li>`).join('');
}

/** One collapsible section. Closed by default except WHY, which is the point. */
function section(id, title, bodyHtml, open = false) {
  if (!bodyHtml || !bodyHtml.trim()) return '';
  return `
    <details class="prob-details"${open ? ' open' : ''}>
      <summary>${esc(title)}</summary>
      ${bodyHtml}
    </details>`;
}

/**
 * WHY: the supporting and opposing factors, plus any conflict between them.
 *
 * The conflict block is deliberately the same visual weight as the factors. It
 * is the most useful thing on the card when the module evidence and the measured
 * history disagree, and hiding it in a collapsible would bury exactly the
 * information a reader needs.
 */
function whySection(assessment) {
  const conflicts = (assessment.conflicts ?? []).map(
    (c) => `<li>${esc(c)}</li>`).join('');

  return `
    <p class="field__label up">Supporting</p>
    <ul class="prob-factors prob-factors--pro">${factorItems(assessment.supporting, 'pro')}</ul>
    <p class="field__label" style="margin-top:var(--sp-3)">Opposing</p>
    <ul class="prob-factors prob-factors--con">${factorItems(assessment.opposing, 'con')}</ul>
    ${conflicts ? `
      <p class="field__label" style="margin-top:var(--sp-4)">Where the evidence disagrees</p>
      <ul class="prob-conflicts">${conflicts}</ul>` : ''}`;
}

/** RISKS: measured limitations, plus anything NEXUS does not have at all. */
function riskSection(assessment) {
  const limits = (assessment.limitations ?? []).map(
    (l) => `<li>${esc(l)}</li>`).join('');
  const missing = (assessment.not_available ?? []).map(
    (m) => `<li>${esc(m)}</li>`).join('');
  if (!limits && !missing) return '';
  return `
    ${limits ? `<p class="field__label up">Limitations of this reading</p>
      <ul class="prob-reasons">${limits}</ul>` : ''}
    ${missing ? `<p class="field__label" style="margin-top:var(--sp-4)">Not available</p>
      <ul class="prob-reasons prob-reasons--missing">${missing}</ul>` : ''}`;
}

/** METHODOLOGY: what counted as an outcome, and the whole evidence block. */
function methodSection(assessment) {
  const q = assessment.evidence_quality ?? {};
  const definition = assessment.outcome_definition ?? {};
  const bt = assessment.backtest;

  const rows = [
    ['Horizon', q.horizon],
    ['Comparable set', q.comparable_set],
    ['Sample size', q.sample_size],
    ['Historical window', q.window_start && q.window_end
      ? `${String(q.window_start).slice(0, 10)} to ${String(q.window_end).slice(0, 10)} (${q.window_bars} bars)`
      : null],
    ['Rule fired on', q.signal_bars != null ? `${q.signal_bars} bars` : null],
    ['Evidence grade', q.evidence],
    ['Margin applied', q.margin_applied != null
      ? `${q.margin_applied} percentage points` : null],
    ['Minimum for a percentage', q.min_samples_for_a_percentage],
    ['Minimum for a baseline', q.min_samples_for_a_baseline],
  ].filter(([, value]) => value !== null && value !== undefined);

  return `
    ${definition && definition.available !== false ? `
      <p class="field__label up">What counted as each outcome</p>
      <dl class="dl">
        <dt>Positive outcome</dt><dd>${esc(definition.favourable ?? '')}</dd>
        <dt>Negative outcome</dt><dd>${esc(definition.unfavourable ?? '')}</dd>
        <dt>Sideways</dt><dd>${esc(definition.neutral ?? '')}</dd>
        <dt>Sideways band</dt>
        <dd>${esc(definition.sideways_band_pct != null
    ? `${definition.sideways_band_pct}% (${definition.sideways_band_rule})`
    : (definition.sideways_band_rule ?? ''))}</dd>
      </dl>
      ${definition.note ? `<p class="index-row__meta">${esc(definition.note)}</p>` : ''}`
    : `<p class="index-row__meta">No outcome definition: the forward window was not
        defined for this horizon, so nothing could be measured.</p>`}

    <p class="field__label" style="margin-top:var(--sp-4)">Evidence quality</p>
    <dl class="dl">
      ${rows.map(([label, value]) => `<dt>${esc(label)}</dt><dd>${esc(String(value))}</dd>`).join('')}
    </dl>

    ${(q.evidence_rules ?? []).length ? `
      <p class="field__label" style="margin-top:var(--sp-4)">How the evidence grade was decided</p>
      <ul class="prob-reasons">
        ${q.evidence_rules.map((r) => `<li>${esc(r)}</li>`).join('')}
      </ul>` : ''}

    ${assessment.method ? `
      <p class="field__label" style="margin-top:var(--sp-4)">Method</p>
      <p class="index-row__meta">${esc(assessment.method)}</p>` : ''}

    ${bt ? `
      <p class="field__label" style="margin-top:var(--sp-4)">Strategy backtest, same window</p>
      <p class="index-row__meta">${esc(String(bt.verdict ?? ''))}</p>
      <p class="index-row__meta">
        Benchmark comparison: ${bt.beats_benchmark === null || bt.beats_benchmark === undefined
    ? 'not measurable'
    : (bt.beats_benchmark ? 'strategy ahead of buy and hold' : 'strategy behind buy and hold')}
        ${bt.edge_over_benchmark_pct != null
    ? `by ${Math.abs(bt.edge_over_benchmark_pct).toFixed(2)} points` : ''}.
        This is the same engine and the same run the Backtesting screen shows.
      </p>` : ''}`;
}

/** DATA STATUS: freshness, in the caller's own words, never softened. */
function dataSection(assessment) {
  const status = String(assessment.data_status ?? '');
  if (!status) return '';
  return `
    <p class="prob-freshness">
      ${badge(status.toUpperCase(), DATA_TONE[status] ?? 'muted')}
    </p>
    ${assessment.data_status_note
    ? `<p class="index-row__meta" style="margin-top:var(--sp-2)">${esc(assessment.data_status_note)}</p>`
    : ''}
    <p class="index-row__meta" style="margin-top:var(--sp-3)">
      Data status is never softened. A cached or daily-bar figure is labelled as
      such and is never presented as a live price.
    </p>`;
}

/**
 * Render the final assessment.
 *
 * Args:
 *   assessment: the /api/assessment payload.
 */
export function assessmentCard(assessment) {
  if (!assessment || assessment.ok === false) {
    return card('Final NEXUS assessment', `
      <p class="empty__hint" style="padding:var(--sp-3)">
        Not available${assessment?.message ? ` — ${esc(assessment.message)}` : '.'}
      </p>
    `, {
      note: 'The analysis above is unaffected. This card reports the combined '
          + 'assessment only.',
    });
  }

  const state = String(assessment.state ?? '');
  const tone = TONE[state] ?? 'muted';
  const headline = HEADLINE[state] ?? String(state).toUpperCase();
  const available = assessment.available === true && assessment.favourable_pct !== null;

  const body = `
    <div class="prob-verdict">
      <div class="prob-verdict__word">
        <span class="field__label">NEXUS VERDICT</span>
        <strong class="prob-verdict__value prob-verdict__value--${esc(tone)}">${esc(headline)}</strong>
      </div>
      ${assessment.data_status
    ? `<div class="prob-freshness">
             ${badge(String(assessment.data_status).toUpperCase(),
      DATA_TONE[assessment.data_status] ?? 'muted')}
           </div>`
    : ''}
    </div>

    <p class="prob-statement">${esc(assessment.statement ?? '')}</p>

    ${available ? '' : `<p class="prob-refused">
      <strong>Probability: unavailable.</strong>
      NEXUS did not publish a percentage for this stock at this horizon, and will
      not estimate one. The reason is in <em>Risks</em> below.
    </p>`}

    <div class="grid grid--4" style="gap:var(--sp-3);margin:var(--sp-3) 0">
      ${statTile('Positive scenario', pct(assessment.favourable_pct),
                 available ? 'favourable outcome' : 'not enough evidence')}
      ${statTile('Negative scenario', pct(assessment.unfavourable_pct),
                 available ? 'adverse outcome' : 'not enough evidence')}
      ${statTile('Evidence strength',
                 badge(assessment.evidence ?? 'LOW',
                       assessment.evidence === 'HIGH' ? 'bull'
                         : assessment.evidence === 'MEDIUM' ? 'warn' : 'flat'),
                 'graded by stated rules')}
      ${statTile('Sample size', String(assessment.sample_size ?? 0),
                 'comparable historical setups')}
    </div>

    ${available && Number.isFinite(Number(assessment.verdict?.separation)) ? `
      <p class="index-row__meta">
        The gap between the two shares is
        ${Number(assessment.verdict.separation).toFixed(1)} points, and
        ${esc(String(assessment.verdict.margin_applied))} points is what
        ${esc(assessment.evidence ?? 'LOW')} evidence requires before NEXUS calls
        a direction. That is a decision threshold, not a chance.
      </p>` : ''}

    ${section('why', 'Why', whySection(assessment), true)}
    ${section('risks', 'Risks', riskSection(assessment), true)}
    ${section('method', 'Methodology', methodSection(assessment))}
    ${section('data', 'Data status', dataSection(assessment))}

    ${notes(assessment.disclaimer ? [assessment.disclaimer] : [])}
  `;

  return card(`Final NEXUS assessment — ${esc(assessment.symbol ?? '')} · ${esc(assessment.horizon ?? '')}`, body, {
    note: 'An evidence-based paper assessment. Not a recommendation, not a '
        + 'prediction, and no guaranteed outcome is possible or implied. '
        + 'NEXUS cannot place an order.',
  });
}

export { HEADLINE as ASSESSMENT_HEADLINE, TONE as ASSESSMENT_TONE };