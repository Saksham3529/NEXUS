/**
 * NEXUS VOICE - SPOKEN SUMMARY
 * ============================
 *
 * Build the sentence NEXUS says out loud, from the verdict payload the card on
 * screen is already rendering.
 *
 * WHY THIS IS A SEPARATE, TINY MODULE
 * -----------------------------------
 * Because "the spoken answer is the displayed answer" is a promise that has to be
 * structurally true, not merely intended. If the sentence were assembled inline
 * in the click handler, the numbers would be a second reading of the payload
 * and could drift - a different rounding, a swapped pair, a default when a field
 * is null. Here, `composeSpokenSummary` takes the payload the UI was given and
 * returns BOTH the sentence and the figures it interpolated. `tests/frontend/
 * check_voice.mjs` asserts that those figures equal the ones the card rendered,
 * so a future edit that changes one without the other fails the build.
 *
 * WHAT IT WILL NOT SAY
 * --------------------
 * No guarantees, no predictions, no odds, no "will". A percentage is always
 * accompanied by the count it came from, because "69 percent" alone invites the
 * reader to treat it as a forecast and "69 percent of 91 measured cases" does
 * not. When the evidence was insufficient it says so and stops - it never fills
 * the gap with a number, and there is no fallback sentence that runs when the
 * payload is missing.
 *
 * PERSONA
 * -------
 * Professional, calm, brief. It may address the user as "Sir". It never pads,
 * never repeats a number twice, and never asks a question the UI has not already
 * answered.
 */

/** Fields the sentence quoted, so a test can compare them to the card. */
const FIGURES = ['positive', 'negative', 'neutral', 'sample', 'evidence', 'verdict'];

/** Words that must never appear in anything NEXUS says. */
const FORBIDDEN = [
  'guarantee', 'guaranteed', 'sure-shot', 'sureshot', 'will rise', 'will fall',
  'will go up', 'will go down', 'certain to', 'risk-free', 'riskfree',
  '100% accurate', "can't lose", 'no risk', 'is guaranteed', 'predicts',
];

/**
 * "16.5" -> "16 point 5 percent", which is how a number is read aloud.
 *
 * Speech synthesis handles "16.5%" inconsistently across engines - some say
 * "sixteen point five percent", some say "sixteen point five per cent", some
 * read the sign as a minus. Spelling the unit out removes the ambiguity.
 */
export function percentToSpeech(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return null;
  const fixed = Number(value).toFixed(1);
  return `${fixed.replace('.', ' point ')} percent`;
}

export function numberToSpeech(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return null;
  return String(Math.round(value));
}

/** Grade -> the word a person would use. LOW/MEDIUM/HIGH are read as letters. */
function evidenceToSpeech(grade) {
  const map = { HIGH: 'high', MEDIUM: 'medium', LOW: 'low' };
  return map[grade] ?? null;
}

function joinSentences(parts) {
  return parts.filter(Boolean).join(' ');
}

/**
 * Build the spoken summary.
 *
 * Args:
 *   verdict: the /api/verdict payload, exactly as the card received it.
 *   context: optional { intent } - used only to name the horizon in words.
 *
 * Returns { text, figures, refused, mentions }.
 *   `text`     what to say. Empty string only if there is nothing safe to say.
 *   `figures`  the values the sentence interpolated, for cross-checking.
 *   `refused`  true when the verdict was insufficient evidence.
 *   `mentions` true when the sentence contains no number at all.
 */
export function composeSpokenSummary(verdict, context = {}) {
  if (!verdict || typeof verdict !== 'object' || verdict.ok === false) {
    // No fallback sentence. Saying something reassuring here would be inventing
    // a result, which is the one thing this feature must never do.
    return {
      text: '',
      figures: {},
      refused: false,
      mentions: true,
      empty: true,
    };
  }

  const symbol = String(verdict.symbol ?? '').toUpperCase() || 'that stock';
  const horizon = String(context.horizon || verdict.horizon || '')
    .replace(/_/g, ' ');

  const state = String(verdict.state ?? '');
  const evidence = String(verdict.evidence ?? '');
  const positive = verdict.favourable_pct ?? null;
  const negative = verdict.unfavourable_pct ?? null;
  const neutral = verdict.neutral_pct ?? null;
  const sample = verdict.sample_size ?? 0;

  const spokenEvidence = evidenceToSpeech(evidence);
  const spokenPositive = percentToSpeech(positive);
  const spokenNegative = percentToSpeech(negative);
  const spokenNeutral = percentToSpeech(neutral);
  const spokenSample = numberToSpeech(sample);

  const scope = horizon ? `${symbol} ${horizon}` : symbol;

  // ---- the refusal: say what is missing, never fill it in ----------------
  if (state === 'insufficient evidence' || positive === null) {
    const reason = firstReason(verdict);
    const text = joinSentences([
      `Sir, ${scope} analysis is complete, but NEXUS does not have enough evidence.`,
      reason ? toSpeech(reason) : null,
      'No percentage is available, and NEXUS will not estimate one.',
    ]);
    return finish(text, {
      verdict: state || 'insufficient evidence',
      evidence: spokenEvidence,
      sample: spokenSample,
      positive: null,
      negative: null,
    }, true);
  }

  // ---- the measured case -------------------------------------------------
  const verdictWord = {
    favourable: 'The evidence reads favourable.',
    neutral: 'The evidence reads neutral.',
    unfavourable: 'The evidence reads unfavourable.',
  }[state] ?? null;

  const figuresSentence = joinSentences([
    `In ${spokenSample} comparable cases, the favourable outcome was ${spokenPositive}`,
    `and the adverse outcome was ${spokenNegative}.`,
    neutral === null ? null : `The rest were sideways at ${spokenNeutral}.`,
  ]);

  const strength = spokenEvidence
    ? `Evidence strength is ${spokenEvidence}.`
    : null;

  const lead = leadFactor(verdict);

  const text = joinSentences([
    `Sir, ${scope} analysis is complete.`,
    verdictWord,
    figuresSentence,
    strength,
    lead,
    'This is a reading of past cases, not a prediction, and not advice.',
  ]);

  return finish(text, {
    verdict: state,
    evidence: spokenEvidence,
    sample: spokenSample,
    positive: spokenPositive,
    negative: spokenNegative,
    neutral: spokenNeutral,
  }, false);
}

/**
 * The single most important factor, restated short.
 *
 * One factor only. Reading out a full list would turn the answer into a wall of
 * text, and a spoken summary nobody listens to is worse than none.
 */
function leadFactor(verdict) {
  const factors = Array.isArray(verdict.opposing) && verdict.opposing.length
    ? verdict.opposing
    : (Array.isArray(verdict.supporting) ? verdict.supporting : []);
  const first = factors.find((f) => typeof f === 'string' && f.trim().length);
  if (!first) return null;
  const prefix = verdict.state === 'favourable'
    ? 'The main point supporting it is'
    : 'The main point against it is';
  // Trailing punctuation is stripped before the full stop is added, so a factor
  // that already ends in a period does not come out as "average..".
  const clause = sentenceCase(first).replace(/[.\s]+$/, '');
  return `${prefix} ${toSpeech(clause)}.`;
}

/** First reason, trimmed. The engine's reasons are full sentences already. */
function firstReason(verdict) {
  const reasons = Array.isArray(verdict.reasons) ? verdict.reasons : [];
  const reason = reasons.find((r) => typeof r === 'string' && r.trim().length);
  if (!reason) return null;
  return sentenceCase(reason).replace(/[.\s]+$/, '') + '.';
}

/** Capitalise the first letter, leave the rest alone. */
function sentenceCase(text) {
  const trimmed = String(text).trim();
  if (!trimmed) return trimmed;
  return trimmed[0].toUpperCase() + trimmed.slice(1);
}

/**
 * Make a written reason speakable.
 *
 * Strips the display punctuation that sounds wrong aloud and expands the one
 * symbol that is genuinely ambiguous in speech: "%" is already spelled out by the
 * engine, but "-" inside a number would otherwise be read as the word "to".
 */
function toSpeech(text) {
  return String(text)
    .replace(/[—–]/g, ', ')
    .replace(/(\d)\s*-\s*(\d)/g, '$1 to $2')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

/**
 * Final guard, and the figures.
 *
 * The forbidden-word check is a last line of defence rather than a substitute for
 * writing careful sentences: it catches the case where a reason string coming
 * from the engine happens to contain a word that would be bad to read aloud.
 * If one is found, that sentence is dropped rather than the whole answer - losing
 * one factor is recoverable, refusing to speak at all is not.
 */
function finish(text, figures, refused) {
  const cleaned = text
    .split('. ')
    .filter((sentence) => {
      const lower = sentence.toLowerCase();
      return !FORBIDDEN.some((word) => lower.includes(word));
    })
    .join('. ')
    .replace(/\s{2,}/g, ' ')
    .trim();

  const mentionsNumber = /\d/.test(cleaned);
  // A refusal that somehow ended up quoting a percentage would be worse than
  // silence, so it is checked explicitly rather than trusted.
  const safe = refused ? !/\d+\s*percent/.test(cleaned) : true;

  return {
    text: safe ? cleaned : '',
    figures: Object.fromEntries(FIGURES.map((key) => [key, figures[key] ?? null])),
    refused,
    mentions: !mentionsNumber,
    empty: !safe,
  };
}

/**
 * Build the spoken FINAL ASSESSMENT.
 *
 * Same guarantee as `composeSpokenSummary`, one layer up: it takes the payload
 * the card was rendered from and returns the sentence plus the figures it
 * interpolated, so `tests/frontend/verify_assessment.mjs` can compare the spoken
 * numbers against the numbers on screen.
 *
 * It speaks the assessment's own one-line statement first, because that sentence
 * is what the card leads with and the voice should not paraphrase it into
 * something stronger. Every percentage is still accompanied by its sample size.
 */
export function composeAssessmentSpeech(assessment, context = {}) {
  if (!assessment || typeof assessment !== 'object' || assessment.ok === false) {
    return { text: '', figures: {}, refused: false, mentions: true, empty: true };
  }

  const symbol = String(assessment.symbol ?? '').toUpperCase() || 'that stock';
  const horizon = String(context.horizon || assessment.horizon || '').replace(/_/g, ' ');
  const scope = horizon ? `${symbol} ${horizon}` : symbol;
  const state = String(assessment.state ?? '');
  const evidence = String(assessment.evidence ?? '');
  const positive = assessment.favourable_pct ?? null;
  const negative = assessment.unfavourable_pct ?? null;
  const sample = assessment.sample_size ?? 0;

  const spokenEvidence = evidenceToSpeech(evidence);
  const spokenPositive = percentToSpeech(positive);
  const spokenNegative = percentToSpeech(negative);
  const spokenSample = numberToSpeech(sample);
  const insufficient = state === 'insufficient evidence' || positive === null;

  const header = `Sir, ${scope} analysis is complete.`;
  // The card's own sentence, spoken verbatim rather than reworded.
  const statement = toSpeech(String(assessment.statement ?? '').trim());

  if (insufficient) {
    const reason = firstReason({ reasons: assessment.reasons ?? [] });
    return finish(joinSentences([
      header,
      statement,
      reason,
      'Probability is unavailable, and NEXUS will not estimate one.',
    ]), {
      verdict: state || 'insufficient evidence',
      evidence: spokenEvidence,
      sample: spokenSample,
      positive: null,
      negative: null,
      neutral: null,
    }, true);
  }

  const figures = joinSentences([
    `The historical positive-outcome probability is ${spokenPositive}`,
    `and the negative-outcome probability is ${spokenNegative},`,
    `measured over ${spokenSample} comparable historical setups.`,
  ]);
  const strength = spokenEvidence ? `Evidence strength is ${spokenEvidence}.` : null;
  const lead = leadFactor(assessment);

  return finish(joinSentences([
    header,
    statement,
    figures,
    strength,
    lead,
    'This is a reading of past cases, not a prediction, and not advice.',
  ]), {
    verdict: state,
    evidence: spokenEvidence,
    sample: spokenSample,
    positive: spokenPositive,
    negative: spokenNegative,
    neutral: percentToSpeech(assessment.neutral_pct ?? null),
  }, false);
}

export { FORBIDDEN };