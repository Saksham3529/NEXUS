/**
 * AI explanation panel.
 *
 * Shows a plain-English paraphrase of the analysis, written by a remote model.
 *
 * WHAT THIS WIDGET REFUSES TO DO
 * ------------------------------
 * It has no fallback text. If the AI layer is off, unconfigured, offline,
 * unreachable, or returns something NEXUS will not display, this panel shows the
 * reason and nothing else.
 *
 * That is a deliberate and slightly unfashionable choice. An "AI summary" that
 * silently substitutes a canned paragraph when the call fails is worse than no
 * summary at all, because the paragraph is indistinguishable from a real one at
 * a glance and the user has no way to know which they are reading. A missing
 * explanation is honest; a fake one is not.
 *
 * The state is read from /api/health so the panel can state up front that the
 * layer is switched off, rather than letting someone click and fail.
 *
 * Verification is reported, never hidden. When NEXUS removes a figure the model
 * invented, the panel says so, because a reader who has had text edited should
 * know it happened.
 */

import { api, describeFailure } from '../api.js';
import * as fmt from '../format.js';
import { badge, card, loadingState, notes, toast } from '../components/ui.js';

let aiState = null;

/** Called by app.js health check so the panel knows the state before any click. */
export function setAiState(state) {
  aiState = state ?? null;
}

export function aiStatusBadge() {
  if (!aiState) return badge('unknown', 'muted');
  if (aiState.available) return badge('ready', 'muted');
  return badge(aiState.reason ?? 'unavailable', 'muted');
}

/**
 * Render the panel into `mount`.
 *
 * @param {HTMLElement} mount  the card body
 * @param {object}      ctx    { symbol, horizon }
 */
export function render(mount, ctx) {
  const state = aiState ?? { available: false, reason: 'unknown', message: 'AI state not read yet.', hint: '' };

  if (!state.available) {
    // The honest state, not a disabled button and not a placeholder. A user who
    // has switched the feature off should be told what would turn it on.
    mount.innerHTML = `
      <p style="margin-bottom:var(--sp-3)">
        ${badge(state.reason ?? 'unavailable', 'muted')}
        <span style="margin-left:var(--sp-2);color:var(--text-muted)">${esc(state.message ?? '')}</span>
      </p>
      ${state.hint ? `<p class="empty__hint">${esc(state.hint)}</p>` : ''}
      <p class="empty__hint" style="margin-top:var(--sp-3)">
        NEXUS computed everything above locally and does not need this. Turning it on
        sends a summary of the analysis to a third party and costs money.
      </p>`;
    return;
  }

  mount.innerHTML = `
    <p style="color:var(--text-muted);margin-bottom:var(--sp-3)">
      A language model will paraphrase the findings above. It will not be given any
      price data to work from, and any figure it invents is removed before you see it.
    </p>
    <button class="btn btn--primary" data-action="explain">Explain this analysis</button>
    <div data-result style="margin-top:var(--sp-4)"></div>`;

  mount.querySelector('[data-action="explain"]')?.addEventListener('click', () => {
    run(mount, ctx);
  });
}

async function run(mount, ctx) {
  const button = mount.querySelector('[data-action="explain"]');
  const out = mount.querySelector('[data-result]');
  if (!out) return;

  if (button) {
    button.disabled = true;
    button.textContent = 'Asking…';
  }
  out.innerHTML = loadingState('Asking the model. This can take a few seconds.');

  const result = await api.explain(ctx.symbol, ctx.horizon);

  if (button) {
    button.disabled = false;
    button.textContent = 'Explain this analysis';
  }

  if (!result.ok) {
    // No fallback. The reason is the entire content of this panel.
    out.innerHTML = `
      <div class="notes">
        <div class="note note--muted">
          <span class="note__icon" aria-hidden="true">✕</span>
          <span><strong>No explanation.</strong> ${esc(result.message ?? 'The AI layer did not respond.')}</span>
        </div>
        ${result.hint ? `<div class="note note--muted">
          <span class="note__icon" aria-hidden="true">•</span><span>${esc(result.hint)}</span>
        </div>` : ''}
      </div>`;
    toast('No AI explanation was returned.', 'warn');
    return;
  }

  const body = result.data;
  out.innerHTML = `
    <div class="ai-note">
      ${body.cached ? badge('cached', 'muted') : ''}
      ${badge(body.model ?? 'model', 'muted')}
      ${body.sanitised ? badge(`${body.stripped_figures.length} figure(s) removed`, 'warn') : ''}
    </div>
    <div class="ai-text">${paragraphs(body.text)}</div>
    ${body.sanitised ? `<div class="notes" style="margin-top:var(--sp-3)">
      <div class="note">
        <span class="note__icon" aria-hidden="true">!</span>
        <span>NEXUS removed ${body.stripped_figures.length} figure(s) the model produced
        that do not appear in the analysis above: ${esc(body.stripped_figures.join(', '))}.
        Nothing it said was taken on trust.</span>
      </div>
    </div>` : ''}
    <p class="disclaimer" style="margin-top:var(--sp-3)">${esc(body.disclaimer ?? '')}</p>`;
}

/**
 * Render the reply as paragraphs.
 *
 * Sentences are split rather than lines trusted: a model asked for plain text
 * returns newlines in unpredictable places, and a single blob is hard to read.
 * Anything wrapped in blank-line-separated blocks is kept as its own paragraph.
 */
function paragraphs(text) {
  return String(text ?? '')
    .split(/\n\s*\n|\n/)
    .map((block) => block.trim())
    .filter(Boolean)
    .map((block) => `<p>${esc(block)}</p>`)
    .join('');
}

const esc = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

/** The card shell, built by the analysis view so both halves stay in one place. */
export function panelCard(id = 'ai-mount') {
  return card('In plain English', `<div id="${id}"></div>`, {
    note: 'Written by a language model from the findings above. It adds readability, '
        + 'never confidence, and the numbers on this page are the authoritative ones.',
  });
}