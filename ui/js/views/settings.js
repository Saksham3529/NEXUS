/**
 * Settings view.
 *
 * Edits the handful of values in `config.SETTINGS_SPEC`, which the Settings API
 * and the loader both read from - so this form cannot drift from what the server
 * actually accepts.
 *
 * THE RESTART IS SAID, NOT HIDDEN
 * -------------------------------
 * Settings are applied when NEXUS starts, because most modules capture config
 * values at import time. Saving therefore does not change anything immediately,
 * and pretending otherwise would be the worst thing this screen could do: the
 * user saves, sees a new value in the form, restarts, finds nothing changed, and
 * has no idea why. So every save returns `restart_required` and the banner stays
 * on screen until the next start.
 *
 * THE FLOOR CANNOT BE LOWERED
 * ---------------------------
 * The auto-refresh interval has a hard minimum of 60 seconds. The input's `min`
 * reflects it, the API enforces it independently, and the help text says why. A
 * slider that let someone pick 1 second would spend this machine's CPU
 * repainting a table nobody is looking at.
 */

import { api } from '../api.js';
import * as fmt from '../format.js';
import {
  badge, card, dl, emptyState, errorPanel, loadingState, notes, statTile, toast,
} from '../components/ui.js';
// NOTE: this module defines its own local `esc` further down. Do NOT import one -
// `ui.js` re-exports the shared escaper and charts.js owns it, and importing either
// here collides with the local definition with an "Identifier 'esc' has already
// been declared" SyntaxError.

let memory = null;

/** Fed from /api/health by app.js so the panel can show RAM without a request. */
export function setMemory(snapshot) {
  memory = snapshot ?? null;
}

export function title() { return 'Settings'; }

export function subtitle() {
  return 'Values applied when NEXUS starts';
}

export async function render(mount) {
  mount.innerHTML = loadingState('Reading settings…');
  // The settings read and the universe read are independent, so they are fetched
  // together. The universe panel renders whatever it got - including "not
  // imported" - because a failed universe read must not blank the settings form.
  const [result, universeResult] = await Promise.all([
    api.settings(),
    api.universe().catch((e) => ({ ok: false, message: String(e) })),
  ]);
  if (!result.ok) {
    mount.innerHTML = errorPanel(
      'Settings could not be read',
      result.message,
      result.hint,
      `<button class="btn btn--ghost btn--sm" data-action="retry">Try again</button>`,
    );
    mount.querySelector('[data-action="retry"]')?.addEventListener('click', () => render(mount));
    return;
  }

  const data = result.data;
  mount.innerHTML = universePanel(universeResult)
    + banner(data)
    + `<div class="grid grid--sidebar">
         <div>${formPanel(data)}</div>
         <div>${sidePanel(data)}</div>
       </div>`;

  wire(mount, data);
  wireUniverse(mount);
}

/* ------------------------------------------------------------ stock universe */

/**
 * The stock universe: what is imported, how fresh it is, and the actions that
 * change it.
 *
 * The counts shown here are MEASURED by the server and passed through unchanged.
 * Nothing on this panel computes a coverage number, because a coverage number
 * invented in the browser is a coverage number that can be wrong and still look
 * authoritative.
 *
 * The three genuine source gaps are shown, with the reason, rather than being left
 * as unexplained zeroes. A reader seeing "NSE SME: 0" deserves to know whether
 * that means "none exist" or "the source does not publish it" - and for NSE it is
 * the latter.
 */
function universePanel(result) {
  if (!result || !result.ok) {
    return card('Stock Universe', `
      <p class="universe__error">
        The stock universe could not be read: ${esc(result?.message || 'unknown error')}
      </p>
      <p class="muted">Search is still using NEXUS's shipped symbol list, so
        RELIANCE, TCS and INFY resolve. Everything else needs the universe.</p>`,
    { note: 'VIRTUAL NOTHING - just a listing directory.' });
  }

  const { status = {}, coverage = {}, sources = [], import_help: help = {} } = result.data;
  const c = coverage.counts || {};
  const gaps = coverage.gaps || [];

  const counts = status.loaded
    ? [
      ['NSE listings', c.nse_total],
      ['NSE SME', c.nse_sme],
      ['BSE listings', c.bse_total],
      ['BSE SME', c.bse_sme],
      ['Total exchange listings', c.total_listings],
      ['Unique securities (by ISIN)', c.unique_securities_by_isin],
      ['Listed on both exchanges', c.dual_listed_securities],
      ['With a valid ISIN', c.with_valid_isin],
      ['Missing an identifier', c.without_isin],
      ['Provider mappings confirmed', c.provider_confirmed],
      ['Not yet checked with the provider', c.provider_unconfirmed],
      ['Rejected at import', coverage.result?.rejected_count ?? 0],
    ].map(([label, value]) => `<div class="stat"><p class="stat__label">${esc(label)}</p>
        <p class="stat__value">${value === undefined || value === null ? '—' : esc(String(value))}</p></div>`).join('')
    : `<p class="muted">No universe has been imported, so there is nothing to count.
       Every figure is zero because nothing is loaded — not because the exchanges
       have no securities.</p>`;

  const gapList = gaps.length
    ? `<ul class="universe__gaps">${gaps.map((g) => `<li>
         <strong>${esc(g.field)}</strong> — ${esc(g.status)}. ${esc(g.detail)}
       </li>`).join('')}</ul>`
    : '';

  const sourceList = sources.length
    ? `<div class="universe__sources">${sources.map((s) => `
         <p><strong>${esc(s.label)}</strong> — ${esc(s.covers)}.
            <br>Does not cover: ${esc(s.does_not_cover)}.
            <br><code>${esc(s.url)}</code></p>`).join('')}</div>`
    : '';

  const stale = status.stale;

  return card('Stock Universe', `
    <div class="universe__banner${stale ? ' stale' : ''}" data-universe-banner>
      <p class="universe__banner-title">${status.loaded
    ? `Imported: ${esc(String(status.listings ?? 0))} listings`
    : 'No stock universe imported'}</p>
      <p class="muted">${status.loaded
    ? `Last successful refresh: ${esc(status.last_refresh || 'unknown')}
             ${status.age_days !== undefined && status.age_days !== null
      ? `(${status.age_days} day${status.age_days === 1 ? '' : 's'} ago)` : ''}`
    : esc(status.note || '')}</p>
      ${status.stale ? `<p class="universe__error">This universe is more than
        ${esc(String(14))} days old. Refresh before relying on its listing details —
        companies are admitted and suspended between refreshes.</p>` : ''}
      ${status.last_error ? `<p class="universe__error">The last refresh failed:
        ${esc(status.last_error)}</p>` : ''}
    </div>

    <div class="universe__actions">
      <button type="button" class="btn btn--primary" data-universe-refresh>
        Refresh Stock Universe
      </button>
      <button type="button" class="btn" data-universe-verify>
        Check provider coverage
      </button>
      <label class="btn" style="cursor:pointer">
        Import file
        <input type="file" data-universe-file hidden
               accept=".csv,.json,.txt,.zip">
      </label>
    </div>
    <div data-universe-progress></div>

    <div class="universe__counts">${counts}</div>

    <details class="paper__assumptions">
      <summary>What the sources do and do not cover</summary>
      ${gapList}
      ${sourceList}
      <div class="universe__sources">
        <p><strong>${esc(help.how || '')}</strong></p>
        <ul>${(help.accepted || []).map((a) => `<li>${esc(a)}</li>`).join('')}</ul>
        <p>${esc(help.note || '')}</p>
      </div>
    </details>
  `, {
    note: 'Listing status comes from the exchange. Data availability comes from '
      + 'the market-data provider, and is checked separately.',
  });
}

function wireUniverse(mount) {
  const progress = mount.querySelector('[data-universe-progress]');
  const say = (html, kind = 'progress') => {
    if (!progress) return;
    progress.innerHTML = `<p class="universe__${kind}">${html}</p>`;
  };
  const busy = (button, label) => {
    if (!button) return;
    button.disabled = true;
    const original = button.textContent;
    button.textContent = label;
    return () => { button.disabled = false; button.textContent = original; };
  };

  const refresh = mount.querySelector('[data-universe-refresh]');
  refresh?.addEventListener('click', async () => {
    const restore = busy(refresh, 'Downloading…');
    // Both files are multi-megabyte downloads. This can take a while on a home
    // connection, so the button says so rather than appearing to hang.
    say('Downloading the NSE and BSE security masters. This can take a minute…');
    const result = await api.universeRefresh();
    restore();
    if (!result.ok && !result.data?.result?.replaced) {
      say(`Refresh failed. ${esc(result.data?.result?.error || result.message || '')}
        ${esc(result.data?.result?.hint || '')}`, 'error');
      return;
    }
    const r = result.data.result;
    if (r.partial) {
      say(`Partial import. ${esc(r.error || 'One exchange could not be read.')}
        ${esc(r.hint || '')}`, 'error');
    } else {
      say(`Imported ${esc(String(r.added))} listings from
        ${Object.keys(r.source_files || {}).length} source file(s).`, 'progress');
    }
    render(mount);
  });

  const verify = mount.querySelector('[data-universe-verify]');
  verify?.addEventListener('click', async () => {
    const restore = busy(verify, 'Checking…');
    say('Asking the market-data provider about a sample of listings. '
      + 'This is one request per stock, so it is deliberately a separate action…');
    const result = await api.universeVerify();
    restore();
    if (!result.ok) {
      say(`Could not check provider coverage: ${esc(result.message)}`, 'error');
      return;
    }
    const r = result.data.result;
    say(`Checked ${esc(String(r.checked))}: ${esc(String(r.available))} could be
      priced, ${esc(String(r.unavailable))} could not. ${esc(r.note || '')}`,
    'progress');
    render(mount);
  });

  const file = mount.querySelector('[data-universe-file]');
  file?.addEventListener('change', async (event) => {
    const chosen = event.target.files?.[0];
    if (!chosen) return;
    say(`Reading ${esc(chosen.name)} and validating it before it replaces anything…`);
    const body = new FormData();
    body.append('file', chosen);
    const result = await api.universeImportFile(body);
    if (!result.ok) {
      say(`Import failed. ${esc(result.message || '')}
        ${esc(result.hint || '')}`, 'error');
      return;
    }
    const r = result.data.result;
    say(`Imported ${esc(String(r.added))} listings from
      ${esc(chosen.name)}. ${esc(r.notes?.[0] || '')}`, 'progress');
    render(mount);
  });
}

/* ------------------------------------------------------------------ panels */

function banner(data) {
  const overridden = data.overrides ?? [];
  if (!data.problems?.length) {
    return `<div class="verdict verdict--flat" style="margin-bottom:var(--sp-4)">
      <p class="verdict__head">${overridden.length
        ? `${overridden.length} setting${overridden.length === 1 ? '' : 's'} changed`
        : 'Using the shipped defaults'}</p>
      <p class="verdict__sub">${esc(data.restart_note ?? '')}</p>
    </div>`;
  }
  // A settings file that could not be read must be surfaced, not worked around.
  // Showing defaults as though they were the user's choices is the failure here.
  return `<div class="verdict verdict--warn" style="margin-bottom:var(--sp-4)">
    <p class="verdict__head">Your settings file has problems</p>
    <p class="verdict__sub">The values below are the defaults. NEXUS ignored the
      entries it could not use:</p>
    ${notes(data.problems)}
  </div>`;
}

function formPanel(data) {
  const fields = data.fields ?? [];
  return card('Settings', `<form id="settings-form" class="settings-form" novalidate>
    ${fields.map(field).join('')}
    <div class="settings-form__actions">
      <button class="btn btn--primary" type="submit" data-action="save">Save</button>
      <button class="btn btn--ghost" type="button" data-action="reset">Reset all to defaults</button>
    </div>
  </form>`, {
    note: 'Changing a setting does not affect the running NEXUS. Save, then restart.',
  });
}

function field(spec) {
  const id = `set-${spec.name}`;
  const shared = `id="${id}" name="${esc(spec.name)}"`;
  let control;

  if (spec.kind === 'bool') {
    control = `<label class="toggle">
      <input type="checkbox" ${shared} ${spec.value ? 'checked' : ''}>
      <span class="toggle__track" aria-hidden="true"></span>
      <span class="visually-hidden">${esc(spec.label)}</span>
    </label>`;
  } else if (spec.kind === 'choice') {
    control = `<select class="input" ${shared}>
      ${(spec.choices ?? []).map((c) =>
        `<option value="${esc(c)}"${c === spec.value ? ' selected' : ''}>${esc(c)}</option>`).join('')}
    </select>`;
  } else if (spec.kind === 'number') {
    control = `<input class="input" type="number" ${shared}
      value="${esc(spec.value)}"
      ${spec.min != null ? `min="${spec.min}"` : ''}
      ${spec.max != null ? `max="${spec.max}"` : ''}
      step="${spec.kind === 'number' && Number.isInteger(spec.value) ? 1 : 'any'}"
      inputmode="decimal">`;
  } else {
    control = `<input class="input" type="text" ${shared} value="${esc(spec.value)}"
      spellcheck="false" autocomplete="off">`;
  }

  return `
    <div class="settings-row" data-setting="${esc(spec.name)}">
      <div class="settings-row__head">
        <label class="settings-row__label" for="${id}">${esc(spec.label)}</label>
        ${spec.is_default ? badge('default', 'muted') : badge('changed', 'muted')}
      </div>
      <div class="settings-row__control">${control}</div>
      <p class="settings-row__help">${esc(spec.help)}</p>
      ${spec.min != null ? `<p class="settings-row__range">
        Allowed range ${spec.min} to ${spec.max}.</p>` : ''}
    </div>`;
}

function sidePanel(data) {
  return [statusPanel(data), keyPanel(data), filePanel(data)].join('');
}

function statusPanel(data) {
  const mem = memory;
  const rows = [
    ['Auto-refresh floor', `${data.refresh_floor_seconds}s (cannot be lowered)`],
    ['Default horizon', esc(data.values?.default_horizon ?? '—')],
    ['Starting capital', fmt.rupees(data.values?.default_capital ?? 0)],
    ['Risk per trade', formatRisk(data.values?.risk_per_trade)],
  ];

  if (mem?.available) {
    rows.push(['Memory in use', `${(mem.rss_bytes / 1e6).toFixed(1)} MB`]);
    if (mem.percent_of_system != null) {
      rows.push(['Share of system RAM',
        `${mem.percent_of_system}% of ${(mem.total_bytes / 1e9).toFixed(1)} GB`]);
    }
  } else if (mem) {
    // Not measurable here. Said plainly rather than shown as zero, which would
    // read as "NEXUS uses no memory".
    rows.push(['Memory in use', 'not measurable on this platform']);
  }

  return card('In effect now', dl(rows), {
    note: '4 GB of RAM is the machine this was built for. If memory climbs while '
        + 'you browse, close a tab - that is the constraint this design is built '
        + 'around.',
  });
}

function keyPanel(data) {
  const key = data.key_env ?? {};
  return card('API key', dl([
    ['Environment variable', `<code>${esc(key.env_var ?? '')}</code>`],
    ['Present in this shell', key.present ? badge('yes', 'muted') : badge('no', 'muted')],
  ]), {
    note: esc(key.note ?? 'The key is read from the environment and never stored.'),
  });
}

function filePanel(data) {
  return card('Where this is stored', `
    <p style="font-size:var(--fs-sm);word-break:break-all;color:var(--text-muted)">
      <code>${esc(data.file ?? '')}</code>
    </p>
    <p style="margin-top:var(--sp-3);font-size:var(--fs-sm);color:var(--text-dim)">
      ${data.exists
        ? 'This file exists and is being applied.'
        : 'This file does not exist, so the shipped defaults are in use.'}
      It is not tracked in version control, so your capital figure and endpoint
      cannot end up in a commit.
    </p>
  `, { note: 'You can edit it by hand. Unknown keys are ignored and reported rather than stored.' });
}

/* -------------------------------------------------------------------- wire */

/**
 * Render a risk fraction the way the rest of the app expects to read it.
 *
 * The stored value is a FRACTION - 0.02 means 2% - and this is what the trade
 * setup field now takes too. It used to be stored as a percent (2) and displayed
 * with a `%` suffix, which meant the two screens disagreed about the unit for the
 * same setting: one multiplied by 100 on the way in, the other divided by 100 on
 * the way out. Showing the fraction here keeps one representation end to end, and
 * the percentage in brackets is there for anyone who reads in percent.
 */
function formatRisk(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return `${value} (${(value * 100).toFixed(value * 100 % 1 === 0 ? 0 : 2)}%)`;
}

function read(form) {
  const values = {};
  form.querySelectorAll('[data-setting]').forEach((row) => {
    const input = row.querySelector('input, select');
    if (!input) return;
    const name = row.dataset.setting;
    if (input.type === 'checkbox') {
      values[name] = input.checked;
    } else if (input.type === 'number') {
      const raw = input.value.trim();
      values[name] = raw === '' ? null : Number(raw);
    } else {
      values[name] = input.value.trim();
    }
  });
  return values;
}

function wire(mount, data) {
  const form = mount.querySelector('#settings-form');

  form?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = form.querySelector('[data-action="save"]');
    if (button) { button.disabled = true; button.textContent = 'Saving…'; }

    const result = await api.saveSettings(read(form));

    if (button) { button.disabled = false; button.textContent = 'Save'; }

    if (!result.ok) {
      // All-or-nothing on the server, so nothing was written. Say which fields
      // were wrong rather than a generic failure.
      const problems = result.problems ?? [];
      toast(problems[0] ?? result.message ?? 'Settings were not saved.', 'error', 9000);
      showProblems(mount, problems);
      return;
    }
    toast('Saved. Restart NEXUS for the change to take effect.', 'ok', 7000);
    await render(mount);
  });

  mount.querySelector('[data-action="reset"]')?.addEventListener('click', async () => {
    if (!window.confirm(
      'Reset every setting to its shipped default? Your watchlist, portfolio and '
      + 'caches are not affected.')) return;
    const result = await api.resetSettings();
    if (!result.ok) {
      toast(result.message ?? 'Could not reset settings.', 'error');
      return;
    }
    toast('Settings reset. Restart NEXUS to apply.', 'ok');
    await render(mount);
  });
}

function showProblems(mount, problems) {
  let host = mount.querySelector('#settings-problems');
  if (!host) {
    host = document.createElement('div');
    host.id = 'settings-problems';
    host.style.marginBottom = 'var(--sp-4)';
    mount.prepend(host);
  }
  host.innerHTML = problems.length
    ? `<div class="verdict verdict--warn">
         <p class="verdict__head">Nothing was saved</p>
         ${notes(problems)}
       </div>`
    : '';
}

const esc = (value) => String(value ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');