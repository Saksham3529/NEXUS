/**
 * Formatting.
 *
 * Everything here is presentation only. No calculation that affects an analysis
 * decision happens in the browser - if a number is wrong, it is wrong on the
 * server, and re-rounding it here would only hide that.
 */

const INDIAN = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const INDIAN_0 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });

/** Rupees, grouped the Indian way (1,23,456.78). */
export const rupees = (value) =>
  typeof value === 'number' && Number.isFinite(value) ? `₹${INDIAN.format(value)}` : '—';

/** Price with the precision that suits its magnitude. */
export const price = (value) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const digits = value >= 1000 ? 2 : value >= 1 ? 2 : 4;
  return `₹${value.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
};

export const num = (value, digits = 2) =>
  typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
    : '—';

export const percent = (value, digits = 2) =>
  typeof value === 'number' && Number.isFinite(value) ? `${value.toFixed(digits)}%` : '—';

export const signedPercent = (value, digits = 2) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}%`;
};

/** Indian short scale: crore, lakh, thousand. */
export const compact = (value) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e7) return `${(value / 1e7).toFixed(2)} Cr`;
  if (abs >= 1e5) return `${(value / 1e5).toFixed(2)} L`;
  if (abs >= 1e3) return INDIAN_0.format(value);
  return INDIAN_0.format(value);
};

export const compactVolume = (value) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e7) return `${(value / 1e7).toFixed(2)}Cr`;
  if (abs >= 1e5) return `${(value / 1e5).toFixed(2)}L`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(1)}K`;
  return String(Math.round(value));
};

/* ------------------------------------------------------------- direction */

/**
 * CSS class for a value's direction.
 *
 * Anything null, undefined or non-numeric returns '' rather than 'flat'.
 *
 * That is deliberate. An absent number is NOT flat - flat is a real reading
 * meaning "unchanged". Rendering missing data as "flat" is exactly the
 * confusion this project is built to avoid, so absence gets no colour class
 * and is shown as an explicit dash elsewhere.
 */
export const directionClass = (value) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '';
  if (value > 0) return 'up';
  if (value < 0) return 'down';
  return 'flat';
};

/** Map an analysis state word onto a badge class. */
export const stateClass = (state) => {
  const text = String(state ?? '').toLowerCase();
  if (!text || text === 'insufficient data') return 'nodata';
  if (['bullish', 'confirmed', 'aligned', 'available', 'good', 'low', 'normal', 'strong',
       'moderate', 'positive', 'above signal'].some((t) => text.includes(t))) return 'bull';
  if (['bearish', 'contradicted', 'against', 'high', 'very high', 'negative',
       'below signal', 'declining'].some((t) => text.includes(t))) return 'bear';
  if (['mixed', 'sideways', 'neutral', 'unconfirmed'].some((t) => text.includes(t))) return 'flat';
  return 'muted';
};

/* ----------------------------------------------------------------- dates */

export const dateTime = (iso) => {
  if (!iso) return '—';
  const stamp = new Date(iso);
  if (Number.isNaN(stamp.getTime())) return String(iso);
  return stamp.toLocaleString(undefined, {
    day: '2-digit', month: 'short', year: 'numeric',
    hour: '2-digit', minute: '2-digit',
  });
};

export const timeOnly = (iso) => {
  if (!iso) return '—';
  const stamp = new Date(iso);
  if (Number.isNaN(stamp.getTime())) return String(iso);
  return stamp.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
};

/** "3 minutes ago", for cache-age and data-freshness hints. */
export const relative = (iso) => {
  if (!iso) return '—';
  const stamp = new Date(iso);
  if (Number.isNaN(stamp.getTime())) return String(iso);
  const seconds = Math.round((Date.now() - stamp.getTime()) / 1000);
  if (seconds < 45) return 'just now';
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 172_800) return `${Math.round(seconds / 3600)} hr ago`;
  return `${Math.round(seconds / 86400)} days ago`;
};

export const intervalLabel = (interval) => {
  const map = {
    '1m': '1 min', '5m': '5 min', '15m': '15 min', '30m': '30 min',
    '1h': '1 hour', '1d': 'Daily', '1wk': 'Weekly', '1mo': 'Monthly',
  };
  return map[interval] ?? String(interval ?? '—');
};