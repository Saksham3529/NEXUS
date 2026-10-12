/**
 * API client.
 *
 * One place that talks to the server, so error handling is uniform and every
 * view behaves the same way when something is unavailable.
 *
 * THE IMPORTANT BEHAVIOUR
 * -----------------------
 * Every response - success or failure - resolves to a plain object with an
 * `ok` boolean. Nothing throws.
 *
 * A thrown error in a view would leave a half-rendered page and an unhandled
 * rejection in the console, and the user would see a broken screen rather than
 * a sentence explaining that the data source is rate-limiting them. Views are
 * written as if the network might fail, because it will.
 */

/** Thrown-shaped values kept as plain data so views stay simple. */
export class ApiResult {
  constructor({ ok, status, data, kind, message, hint }) {
    this.ok = ok;
    this.status = status;
    this.data = data ?? null;
    this.kind = kind ?? (ok ? 'ok' : 'unknown_error');
    this.message = message ?? '';
    this.hint = hint ?? '';
  }
}

async function request(path, params = {}) {
  const url = new URL(path, window.location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === '') continue;
    url.searchParams.set(key, String(value));
  }

  let response;
  try {
    response = await fetch(url, {
      headers: { Accept: 'application/json' },
      // No credentials: this is a single-user local tool with no session.
      credentials: 'omit',
    });
  } catch (cause) {
    return new ApiResult({
      ok: false,
      status: 0,
      kind: 'network',
      message: 'Could not reach NEXUS.',
      hint: 'The server may have stopped. Check the terminal it was started from.',
    });
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    return new ApiResult({
      ok: false,
      status: response.status,
      kind: 'bad_response',
      message: `The server returned an unreadable response (HTTP ${response.status}).`,
      hint: 'This is a bug in NEXUS rather than a data problem.',
    });
  }

  if (!response.ok || payload?.ok === false) {
    return new ApiResult({
      ok: false,
      status: response.status,
      data: payload,
      kind: payload?.kind ?? 'unknown_error',
      message: payload?.message ?? `Request failed (HTTP ${response.status}).`,
      hint: payload?.hint ?? '',
    });
  }

  return new ApiResult({ ok: true, status: response.status, data: payload });
}

/* ------------------------------------------------------------------ calls */

/** POST/DELETE need a body or a query string; both funnel through `request`. */
async function send(path, method, { body = null, params = {} } = {}) {
  const url = new URL(path, window.location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === '') continue;
    url.searchParams.set(key, String(value));
  }

  let response;
  try {
    response = await fetch(url, {
      method,
      headers: {
        Accept: 'application/json',
        ...(body ? { 'Content-Type': 'application/json' } : {}),
      },
      credentials: 'omit',
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    return new ApiResult({
      ok: false, status: 0, kind: 'network',
      message: 'Could not reach NEXUS.',
      hint: 'The server may have stopped. Check the terminal it was started from.',
    });
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    return new ApiResult({
      ok: false, status: response.status, kind: 'bad_response',
      message: `The server returned an unreadable response (HTTP ${response.status}).`,
      hint: 'This is a bug in NEXUS rather than a data problem.',
    });
  }

  if (!response.ok || payload?.ok === false) {
    return new ApiResult({
      ok: false, status: response.status, data: payload,
      kind: payload?.kind ?? 'unknown_error',
      message: payload?.message ?? `Request failed (HTTP ${response.status}).`,
      hint: payload?.hint ?? '',
    });
  }
  return new ApiResult({ ok: true, status: response.status, data: payload });
}

/**
 * POST a FormData body - a file upload.
 *
 * Separate from `send` on purpose: `send` serialises to JSON, and a file has to be
 * sent as multipart with its own boundary. Sending FormData through the JSON path
 * would arrive as the literal string "[object FormData]".
 */
async function postForm(path, formData) {
  try {
    const response = await fetch(new URL(path, window.location.origin), {
      method: 'POST',
      body: formData,
    });
    const payload = await response.json().catch(() => ({}));
    return new ApiResult({
      ok: response.ok && payload?.ok !== false,
      status: response.status,
      data: payload,
      kind: payload?.kind ?? (response.ok ? 'ok' : 'bad_response'),
      message: payload?.message ?? `Upload failed (HTTP ${response.status}).`,
      hint: payload?.hint ?? '',
    });
  } catch (error) {
    return new ApiResult({
      ok: false, status: 0, kind: 'network',
      message: 'The upload could not reach NEXUS.',
      hint: String(error),
    });
  }
}

export const api = {
  health:      ()               => request('/api/health'),
  horizons:    ()               => request('/api/horizons'),
  strategies:  ()               => request('/api/strategies'),
  search:      (q)              => request('/api/search', { q }),
  quote:       (symbol, exchange) => request('/api/quote', { symbol, exchange }),
  history:     (symbol, exchange, interval, period, bars) =>
                                request('/api/history', { symbol, exchange, interval, period, bars }),
  context:     ()               => request('/api/market/context'),
  analysis:    (symbol, exchange, horizon) =>
                                request('/api/analysis', { symbol, exchange, horizon }),
  setup:       (symbol, exchange, horizon, accountSize, riskPct) =>
                                request('/api/setup', {
                                  symbol, exchange, horizon, account_size: accountSize, risk_pct: riskPct,
                                }),
  // No account size and no risk figure: a historical frequency is measured from
  // the price history alone and would be unchanged by either of them. Sending
  // them anyway would imply the number depends on them.
  probability: (symbol, exchange, horizon) =>
                                request('/api/probability', { symbol, exchange, horizon }),
  verdict:     (symbol, exchange, horizon) =>
                                request('/api/verdict', { symbol, exchange, horizon }),
  // The final combined assessment. Carries the verdict payload too, so one
  // request serves the whole card and the spoken summary can never be built
  // from a different measurement than the one on screen.
  assessment: (symbol, exchange, horizon) =>
                                request('/api/assessment', { symbol, exchange, horizon }),
  // Spoken-phrase resolution. The server decides, never the client: a voice
  // interface that guessed a ticker would silently analyse the wrong company.
  resolve:     (phrase)         => request('/api/resolve', { q: phrase }),

  // ------------------------------------------------------------- universe
  // The official NSE and BSE security masters. A refresh replaces the saved
  // listing directory and never touches market data; provider coverage is a
  // separate action because it costs one request per stock.
  //
  // A failed refresh leaves the previous directory in place, so search keeps
  // working with whatever was last imported.
  universe:      ()  => request('/api/universe'),
  universeRefresh: () => send('/api/universe/refresh', 'POST', { body: {} }),
  universeVerify:  () => send('/api/universe/verify', 'POST', { body: { limit: 40 } }),
  // The import takes a FormData body because it may be a file upload, which
  // `send`'s JSON path cannot carry.
  universeImportFile: (formData) => postForm('/api/universe/import', formData),
  backtest:    (symbol, horizon, capital, stopLossPct, takeProfitPct) =>
                                request('/api/backtest', {
                                  symbol, horizon, capital,
                                  stop_loss_pct: stopLossPct, take_profit_pct: takeProfitPct,
                                }),
  explain:     (symbol, horizon) =>
                                request('/api/explain', { symbol, horizon }),

  settings:   ()  => request('/api/settings'),
  saveSettings: (values) => send('/api/settings', 'POST', { body: { values } }),
  resetSettings: (name) => send('/api/settings', 'DELETE', { params: name ? { name } : {} }),

  watchlist:    ()  => request('/api/watchlist'),
  addWatchlist:  (item) => send('/api/watchlist', 'POST', { body: item }),
  removeWatchlist: (symbol, exchange) => send('/api/watchlist', 'DELETE', { params: { symbol, exchange } }),

  portfolio:    ()  => request('/api/portfolio'),
  addPosition:  (position) => send('/api/portfolio', 'POST', { body: position }),
  removePosition: (symbol, exchange) => send('/api/portfolio', 'DELETE', { params: { symbol, exchange } }),

  // ---------------------------------------------------------------- paper
  // VIRTUAL MONEY. There is no broker, no Demat account and no exchange behind
  // any of these. `paperTicket` prices an order WITHOUT placing it and is the only
  // thing the confirmation dialog reads, so what is confirmed and what is charged
  // come from the same server-side calculation rather than two.
  //
  // `paperOrder` is the ONLY call that can change the account, and it needs a body
  // a person filled in. Reading the account is a GET, so rendering the page can
  // never place an order.
  paper:        ()  => request('/api/paper'),
  paperTicket:  (order) => send('/api/paper/ticket', 'POST', { body: order }),
  paperOrder:   (order) => send('/api/paper/order', 'POST', { body: order }),
  paperHistory: (symbol, side) => request('/api/paper/history', { symbol, side }),
  // `confirm: true` is required by the server. It is not decoration: this is the
  // one call that deletes a trading history.
  paperReset:   ()  => send('/api/paper/reset', 'POST', { body: { confirm: true } }),
};

/** A short, human sentence for any failure. Used in toasts and error panels. */
export function describeFailure(result) {
  if (result.ok) return '';
  switch (result.kind) {
    case 'network':
      return 'No connection to NEXUS.';
    case 'offline':
      return 'NEXUS is in offline mode — no data can be fetched.';
    case 'rate_limited':
      return 'The data source is rate-limiting requests. Wait a moment.';
    case 'invalid_symbol':
      return 'That symbol was not recognised.';
    case 'data_unavailable':
      return 'No data is available for that request.';
    case 'network_unavailable':
      return 'The data source could not be reached.';
    case 'provider_unavailable':
      return 'The data provider is not available.';
    case 'bad_request':
      return result.message || 'That request was not valid.';
    default:
      return result.message || 'Something went wrong.';
  }
}