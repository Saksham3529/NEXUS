# NEXUS

**Neural EXploration & Unified Securities Intelligence System**

A lightweight Indian equity-market analysis and trading-research platform for
NSE / BSE, built to run on a 4 GB laptop with no GPU.

> **Status: early.** The analysis engine core exists and is tested. There is no
> market data connection and no user interface yet. See *Roadmap* below for
> exactly where things stand.

---

## Hardware constraints — read this first

This project is developed and must run on:

```
CPU    Intel Core i3-6006U   2 cores / 4 threads @ 2.00 GHz
RAM    3.87 GB total
GPU    integrated
OS     Windows
```

These numbers are not decoration. They dictate the architecture:

| Rule | Reason |
|---|---|
| No local AI models | A quantised 7B model needs more RAM than the whole machine has free. |
| No TensorFlow / PyTorch | Either alone exceeds available RAM. Nothing here is machine learning. |
| No TA-Lib | Needs a compiled C library, which means MSVC on Windows. Indicators are hand-written in NumPy instead. |
| One process, one port | Two physical cores. No separate frontend/backend dev servers. |
| No CDN, no bundler | Frontend is vanilla ES modules with hand-written SVG charts. |
| Cache aggressively | Repeated API calls cost both RAM and rate limit. |

**Practical note:** Chrome alone was measured holding ~1.06 GB of the 3.87 GB.
Close browser tabs before running NEXUS. Freeing that memory matters more than
any optimisation in the codebase.

## Dependencies

Pinned in `requirements.txt`. Direct: numpy, pandas, yfinance, flask.

```
numpy==2.3.5   pandas==2.3.3   yfinance==1.7.0   flask==3.1.3
```

yfinance pulls in 18 further packages, Flask 6 more. All are pure-Python or ship
prebuilt wheels, so nothing needs a C toolchain.

**Measured resident cost of the whole running stack** — pandas, yfinance,
Flask, the analysis engine, a live provider and a served request: **96 MB**.
Flask itself adds about 1 MB over pandas.

Adding a dependency is a real cost on this machine. Budget for it first.

## Setup

```powershell
cd C:\TRADING
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Running NEXUS

```powershell
.\.venv\Scripts\python.exe run.py
```

Then open **http://127.0.0.1:5000**.

```
run.py --port 8080           # a different port
run.py --host 0.0.0.0        # expose beyond this machine (see below)
run.py --debug               # Flask debug: heavier, and shows tracebacks
```

One process, one port. The Werkzeug reloader is switched **off** deliberately —
it starts a second interpreter to watch for file changes, which on two physical
cores roughly doubles baseline memory for a development convenience this app
does not need.

It binds `127.0.0.1` by default, not `0.0.0.0`. This is a single-user research
tool that holds your watchlist and portfolio on your own machine; putting it on
the local network would be an unrequested risk, and there is no authentication.

### The interface

NEXUS is a dark-themed single-page application: vanilla ES modules, hand-written
SVG charts, no bundler, no framework, no CDN.

```
NEXUS
├── Dashboard          market context + headline movements
├── Markets            index detail + the horizon reference
├── Stock Analysis     full NEXUS ANALYSIS, horizon chosen in the view
├── Jobbing            analysis pre-set to the 5-minute horizon
├── Intraday           ... 15-minute
├── Swing              ... daily
├── Positional         ... daily
├── Long-Term          ... weekly
├── Trade Setup        entry/stop/targets for one symbol at one horizon
├── Watchlist          tracked symbols, per-symbol prices
├── Portfolio          positions you recorded, valued against live prices
├── Backtesting        a strategy against buy-and-hold, with the caveats
└── Settings           ten values, applied on restart
```

Stock Analysis also carries an **In plain English** panel, which is the AI
layer. It is off unless `NEXUS_AI=1`, and it has no fallback: when it cannot
produce a trustworthy explanation it says so and shows nothing else.

Planned screens are shown as disabled rather than hidden, so the roadmap is
visible without pretending they work.

### Why Flask and not FastAPI

Measured: importing Flask costs 0.39s and ~1 MB. FastAPI would add pydantic and
an async stack for a single-user local app serving nine endpoints. There is no
concurrency to justify it, and at under 1 GB of free RAM the headroom is worth
more elsewhere.

### Why no charting library

Chart.js is ~200 KB and Plotly several megabytes. On a 4 GB machine that is
memory taken away from the page, for two charts. `ui/js/components/charts.js`
renders a candlestick chart in a few hundred lines, works offline, and costs
nothing to load.

It also allows things a library would not: sub-pixel candles are **aggregated**
and the fact is stated on screen, because 1,458 five-minute bars in a 900px
chart is a grey smear pretending to be data. Moving-average lines start where
the indicator exists rather than being back-filled, and are clamped to the plot
rectangle so a long average cannot paint over the price axis.

### Honesty in the interface

Every optional number goes through one component, and absence is a **visible
state**, not a blank space:

```js
valueOrDash(d.rsi_14, (v) => v.toFixed(1))
// → a number, or a dashed "no data" badge
```

A dash that looks like a dash reads as a value someone chose not to print.
`directionClass()` deliberately returns `''` for `null`, because "flat" is a
real reading meaning *unchanged*, and absence is not flat.

The interface never says buy, sell, or guaranteed. Every report carries its
limitations — the horizon's declared limits, the provider's data gaps, and
anything the modules could not resolve — and there are tests asserting that no
banned phrase appears anywhere in the frontend or the API.

## Watchlist and portfolio

Two small JSON files in `storage/`. Not a database: these are two lists of a
few dozen rows that a human edits by hand and may want to read, correct or back
up in any text editor.

```json
{
  "version": 1,
  "updated_at": "2026-10-05T01:58:04+00:00",
  "items": [
    { "symbol": "RELIANCE", "exchange": "NSE", "quantity": 15.0,
      "average_price": 1166.67, "timeframe": "swing", "added_at": "..." }
  ]
}
```

**No broker connection, and no order entry of any kind.** `quantity` and
`average_price` are your own record. NEXUS computes P/L from them and a price
it fetched, and says so on the page.

### P/L is null when the price is unknown, never zero

This is the rule that shaped the whole feature. A position whose price could not
be fetched reports `pnl: null` and renders as an explicit "no price" badge.

Zero would be indistinguishable from a break-even position — on the one page
whose entire job is to tell you whether you are up or down. Such positions are
also **excluded from the portfolio total**, and the count of excluded positions
is stated beside it, because a total covering three of four positions that
looks like a complete one is its own kind of wrong.

### Adding to a position merges at a weighted average

Buying more of a symbol you already hold merges at
`(old_cost + new_cost) / new_quantity`. Overwriting the average on a second
purchase would silently change what the P/L is measured against.

### Refresh policy

Nothing polls. Refresh is manual, and the optional auto-refresh has a hard
**60-second floor enforced in code**, not just in the label.

A free data source is rate-limited, and polling every second earns that limit
and then starts failing for reasons unrelated to your actual request. A 4 GB
laptop also spends real time repainting a table nobody is looking at. The floor
is in the view code so a control cannot drift below what it claims.

Timers are torn down on navigation, so leaving the page stops the loop.

### A corrupt file is preserved, never silently emptied

If `watchlist.json` cannot be parsed it is **renamed** to
`watchlist.corrupt-<timestamp>.json`, and the error says where it went.

A watchlist that silently resets to empty looks like you cleared it. Positions
that silently reset look like your holdings were deleted. Moving the file aside
preserves the evidence, lets you recover it, and makes the failure visible.

A single invalid row also fails the whole file rather than loading partially —
a portfolio that looks complete while missing a position is worse than one that
visibly failed to load.

## Trade setups

`analysis/setup.py` builds a scenario for one symbol at one horizon: where an
entry would sit, where the thesis is wrong, what the arithmetic works out to,
and what would have to hold for the scenario to remain coherent.

It is the screen most able to mislead, so the design is mostly about restraint.

### Three things setup calculators usually get wrong

**1. A stop is not a guarantee.** A stop-loss is an instruction to exit at a
price *if* the market trades there. A stock that gaps down opens below the stop
and fills below it. Every setup carries that warning, and the size of the gap
warning comes from this symbol's own measured overnight gaps rather than being
boilerplate.

**2. Risk/reward against an optimistic target is misleading.** The headline
figure is measured to the **first structural target** — a level price has
actually reacted at. The R ladder is shown separately and labelled as
arithmetic. When the first target is below 1R, that is stated plainly.

When no structural target exists at all, the measured ratio is reported as
**absent**, not as `1.00R`. The 1R line is one unit of risk by definition, so
printing it next to a computed figure would give a tautology the authority of a
measurement. This is not hypothetical: RELIANCE currently has *zero* support
levels, so NEXUS reports "not measurable" rather than inventing one.

**3. Size against a realistic stop.** Position size is derived from the stop
distance, so a wide stop produces a small position. A wide stop and a big
position cannot both be true.

### Stop distance is worst-case, and that matters

Both the entry and the stop are **bands**, so the loss is a range. The risk
figure is the worst end of it — entry at the top of the entry zone, exit at the
bottom of the stop zone. Sizing on the midpoint would be tidier and wrong in
the expensive direction: a position sized on the best end of the range is
roughly twice the size the stop can absorb.

An earlier version measured from the stop's *midpoint* and let the two zones
overlap, which meant a long could be entered and stopped out at the same price.
The zones are now built outward from the shared anchor and are disjoint by
construction, which makes the risk a constant `1.1 × ATR`.

### Refusing is a real answer

A setup needs a trend direction, a price, an ATR and at least one structural
level **on the correct side of price**. If any of those is missing the result
is `state: "insufficient data"` with the reason, and no levels at all. A
mixed trend is refused rather than resolved, and a long is refused when the only
available "support" sits *above* the current price — price has already broken
through it, so anchoring an entry there would place it above the market.

### Stops and targets in the backtest engine

`BacktestEngine` accepts `stop_loss_pct` and `take_profit_pct`, which is what
makes a setup testable rather than decorative.

Fills are deliberately conservative, and this is the part worth knowing about:

- **Gap through the stop** → fill at the **open**, which is worse than planned.
- **Gap through the target** → fill at the **open**, which is better.
- **Bar touches both** → resolved as the **stop**, since without intrabar data
  the ordering is unknowable.
- **After a stop fires, no re-entry on that same bar.** The stop is only known
  to have triggered from the bar's low, which happens *after* its open.
  Re-entering at that open would act earlier in the bar than the information
  that justified it — the same class of bug as filling a signal on its own bar.

An engine that fills every stop exactly at its level reports strategies that
lose money live.

`result.verdict()` also calls out the degenerate case: a strategy that exited on
its stop on *every* trade has demonstrated nothing about its entries.

### Nothing here connects to a broker

The capital and risk inputs drive the position-size arithmetic and nothing else.
NEXUS holds no money, has no broker connection and cannot place an order.

## Backtesting

`analysis/backtest_run.py` wraps the engine, and the Backtest screen puts a
buy-and-hold benchmark next to every result.

### The benchmark is not optional

A strategy that returned 6% while simply holding the stock returned 14% has
demonstrated nothing except that it was in the market less often. Every run is
repeated as buy-and-hold through **the same engine, the same costs and the same
slippage**, so the only thing that differs is when the strategy chose to hold
something.

The benchmark deliberately gets **no** stop or target. Applying the strategy's
risk rule to the benchmark while the strategy has its own would tilt the
comparison the other way.

### Doing nothing is not "beating the market"

A strategy that never trades returns 0% while the market falls 45%. A naive
comparison reports a large outperformance. That is wrong: crediting a strategy
for never taking a position implies it has an entry rule that works. Zero trades
means **`beats_benchmark: null`** — *not measurable* — and the screen says so.

### What the screen refuses to do

- **No parameter sliders.** A grid that searches thresholds until a backtest
  looks good will always find one. That is overfitting, and showing the winner as
  a result is how money gets lost. Only capital and the optional stop/target are
  exposed, because those are risk decisions rather than things to be tuned.
- **The verdict is above the chart and the metrics**, not below them. A reader
  who sees only the first line should read the conclusion, not the most
  flattering number.
- **Costs are never netted away silently.** Charges and slippage are shown on
  their own row. On a perfectly flat price series the loss equals the
  transaction costs *exactly* — that is asserted in the tests, because it is the
  cleanest possible check that the cost model is real.
- **The equity axis starts at zero.** Fitted to the data, a 4% move becomes a
  mountain range. A dashed line marks the starting capital instead, so small
  moves stay legible without being rescaled into drama.
- **There is a drawdown panel.** The equity line alone flatters. A strategy that
  ended flat having fallen to 60% looks identical to one that never fell below
  4%.

### Caveats that always fire

Whatever the numbers say, every run reports that it is *one symbol over one
period* and that backtests cannot model slippage in a fast market, partial fills,
circuit limits, or your own reaction to a drawdown. Intraday Sharpe figures carry
their own non-comparability warning.

### The current honest result

**All five strategies currently lose money** on the data checked. That is stated
on the screen rather than buried here. Phase 3 established it and Phase 7 did
not change it.

## The AI layer

A remote model, used for one thing: turning NEXUS's own findings into plain
English. It is **off by default** and there is **no fallback**.

```powershell
$env:NEXUS_AI = "1"
$env:NEXUS_AI_API_KEY = "your-key"
.\.venv\Scripts\python.exe run.py
```

Then open Stock Analysis and use *In plain English*. Any OpenAI-compatible
endpoint works:

```powershell
$env:NEXUS_AI_BASE_URL = "https://api.groq.com/openai/v1"   # or a LAN model server
$env:NEXUS_AI_MODEL    = "llama-3.1-8b-instant"
```

### The rule

> The model explains. It never computes, never supplies data, and its output is
> never used as an input to anything.

A language model is good at phrasing and unreliable at arithmetic. It will write
"Rs 1,244" when the brief said 1,240, fluently enough to be believed. On a screen
that also shows RSI, drawdown and a trade setup, a confident wrong number is worse
than no prose at all.

So the boundary is **structural, not a request in a prompt**:

1. **The model receives prose only.** `build_brief()` produces sentences from a
   report NEXUS has already assembled. No price series, no arrays, nothing it
   could recompute from.
2. **The output is untrusted.** Everything returned is treated as a stranger's text.
3. **Every figure is checked.** Each number in the reply must appear in the brief.
   One that does not was invented, so it is removed — and the removal is shown to
   the user, not hidden.
4. **Promise language is a hard refusal.** If the reply says "guaranteed" or
   "sure-shot", the whole reply is discarded.
5. **Failure is silence.** No key, no network, timeout, malformed response,
   refused explanation — NEXUS says so and shows nothing else.

### There is no fallback, and that is the point

An "AI summary" that quietly substitutes a canned paragraph when the call fails is
worse than no summary: the paragraph is indistinguishable from a real one at a
glance, and the reader has no way to know which they are looking at. A missing
explanation is honest. A fabricated one is not. The tests assert the absence
deliberately, because a fallback is the obvious cheap alternative and would
otherwise creep back in.

### Where the HTTP call lives, and why

`analysis/` may not import a network library — an AST test enforces it. So the
request is in **`data/ai_client.py`**, beside the one that fetches prices. Two
files in the project may import a network library, and both are in `data/`. That
is the shape of the rule rather than an exception to it, and it is what keeps
"this figure came from NEXUS's own calculation" checkable.

The client uses `urllib.request` from the standard library. No dependency was
added, for the same reason as everything else here.

### What it cannot do

The number filter catches fabricated **figures**. It does not catch fabricated
**claims** — "the trend has been intact for six months" contains no new number and
could still be wrong. An LLM explanation is a paraphrase of NEXUS's view, not an
independent one. It adds readability, never confidence, and the disclaimer says
so on every reply.

### It works out of the box, offline

The whole layer is exercised by `tests/live_ai_check.py`, which runs a local fake
model service over a **real socket**. It covers the happy path and, more usefully,
the failure paths a live provider cannot be made to produce on demand: a rejected
key, a rate limit, an unreadable body, a reply containing a promise, a reply
inventing a figure, and a service that is not there at all.

## Settings

Ten values, in `config.SETTINGS_SPEC`, editable from the Settings screen or by
hand in `storage/settings.json`.

| Setting | Default | Notes |
|---|---|---|
| Auto-refresh interval | 60s | Floor is 60s and cannot be lowered |
| Default horizon | swing | Which horizon a screen opens on |
| Risk per trade | 1% | Position sizing only; NEXUS cannot place orders |
| Starting capital | ₹100,000 | Backtests and sizing. Your figure, not advice |
| AI explanations | off | Costs money, sends data to a third party |
| Model endpoint | OpenAI | Any OpenAI-compatible URL |
| Model name | gpt-4o-mini | Sent unvalidated |
| Key environment variable | `NEXUS_AI_API_KEY` | The NAME, never the key |
| Offline mode | off | Cache only; also disables the AI layer |
| Maximum bars per chart | 2000 | Past this it is sub-pixel detail |

### A save needs a restart, and the screen says so

Most modules do `from config import RISK_PER_TRADE_PCT`, which captures the
value at **import time**. Mutating `cfg.RISK_PER_TRADE_PCT` later would change
nothing for any of them.

So settings are applied when NEXUS starts, and the API returns
`"restart_required": true` on **every** response — not only the save — because
it is a property of the design rather than of one request. The Save button's
toast says it too.

A settings screen that appeared to work while changing nothing would be worse
than no screen: you would save, see the new value in the form, restart, find
nothing had changed, and have no idea why.

### Only these ten can be set

There is no arbitrary-override path. An unknown key is **reported and ignored**
rather than stored, so a typo cannot become a setting that silently does nothing
forever — and so `settings.json` can never be used to write an arbitrary
attribute of the config module.

Writes are **all-or-nothing**: if any field is rejected, nothing is saved. A
partially applied settings file looks deliberate and is the hardest kind of bug
to notice, because the screen shows you the value you just set.

### Three details that are easy to get wrong

**A UTF-8 BOM is not an error.** Notepad, PowerShell's
`Set-Content -Encoding utf8` and Excel all write one on Windows. The loader
reads `utf-8-sig`, so a file edited by hand works. With plain `utf-8` it would
raise and silently discard every setting the user had just changed.

**Percent is not fraction.** `risk_per_trade_percent` is entered as `2` for two
percent and stored as `0.02`. Bounds are checked against the number the user
typed, so the help text and the validation are talking about the same quantity.
Getting this wrong is silent: the setting would be rejected as out of range, and
appear not to work.

**`True * 1` is `1`.** Booleans skip the percent scaling entirely, so a flag
cannot quietly become an integer that happens to be truthy.

### A pasted API key cannot reach disk

The field is labelled "Key environment variable", and pasting your actual key
into it is the obvious mistake. It is rejected by a pattern that only accepts
real variable names, with a message that says why — because writing a key to
`settings.json` in plain text is the one thing this layer promises never
happens.

### The refresh floor cannot be lowered

60 seconds, in the form's `min`, in the API's validation, and clamped again after
loading. The last of those is the important one: it holds even for a file edited
by hand. On a 4 GB laptop a one-second loop spends real CPU repainting a table
nobody is looking at, and the free data source is rate-limited anyway.

The floor used to be a literal in **both** `watchlist.js` and `portfolio.js` —
two copies of one constraint, which is how a floor stops being a floor. It is
now served from `/api/horizons`, so the number the browser shows and the number
the server enforces are the same value.

## Memory

`data/memory.py` reports the process's resident memory, read from the OS with no
dependency added — `psapi`/`K32GetProcessMemoryInfo` via `ctypes` on Windows,
`/proc/self/status` on Linux.

It is shown on the Settings screen because 4 GB is the machine this was built
for and RAM is the binding constraint on every decision in it. NEXUS with
everything loaded sits at roughly **77 MB — about 1.9% of a 4.15 GB machine**.

Where the OS will not report, it returns `None` and the screen says *not
measurable on this platform*. It never shows a zero, which would read as "NEXUS
uses no memory".

> On Windows this needs `K32GetProcessMemoryInfo` on **kernel32**. The older
> `GetProcessMemoryInfo` on `psapi.dll` was removed from the import library in
> Windows 7; on a current system it resolves but returns 0, which looks exactly
> like "this process uses no memory". `argtypes` must also be declared, or ctypes
> truncates the 64-bit `HANDLE` and the call fails.

## Running the tests

```powershell
.\.venv\Scripts\python.exe run_tests.py
```

Options:

```powershell
run_tests.py              # everything
run_tests.py backtest     # only files matching "backtest"
run_tests.py -v           # full output, not just failures
```

A single file also runs on its own (`.\.venv\Scripts\python.exe tests\test_costs.py`),
which is what you want when using **Run Test File** in VS Code.

Each test file runs in its own subprocess so that monkeypatched state cannot
leak between files and one crash cannot mask the rest of the suite.

### Frontend checks (optional, needs Node)

```powershell
.\.venv\Scripts\python.exe tests\run_ui_checks.py
```

Four checks, run against a real freshly started server:

| Check | What it proves |
|---|---|
| `check_static.mjs` | Modules parse, assets are served, DOM ids line up, imports resolve |
| `check_contract.mjs` | API shapes, error mapping, honesty rules |
| `check_chart.mjs` | SVG geometry, with the overlays clamped to the plot rect |
| `check_render.mjs` | **Every view's `render()` actually runs** |

`check_render.mjs` exists because of a bug that survived nine phases: three
views called `esc(...)` without importing it, so every one of them threw
`ReferenceError` and drew nothing. `node --check` cannot see it — a call to a
name that does not exist is valid syntax — and the other checks never execute
the function that makes it. The only place that code runs is the browser.

So the check imports every view, stubs the DOM and the API, and calls `render()`
on each route, asserting three things: it does not throw, it produces HTML, and
**it produces no error panel**. That third one matters — a view is supposed to
handle a failed request gracefully, so "did not throw" is satisfied by an error
panel, and that is how a screen can be broken while every check passes.

Two further properties, both earned:

- **A hostile data value never reaches `innerHTML` unescaped.** The fixtures put
  `<script>alert("x")</script>` into index names and watchlist symbols, and the
  check asserts the raw markup is absent from the rendered output. Testing `esc`
  in isolation proves nothing about whether views call it.
- **`--live` renders against the real server with real provider data**, which
  catches the other direction: a stub shaped like what the code expects will
  happily pass while the server returns something else. `/api/market/context`
  nests `indices` at the top level while `/api/quote` nests under `quote`, and
  only one of those is guessable from the source.

See `tests/live_view_dump.py`, which renders all thirteen sidebar routes against
a live server and reports whether each drew content or an error panel. That is
what found the `parseRoute` bug described under known issues.

This starts NEXUS on a free port, runs the JavaScript checks against the
**live** server, and tears it down:

| Check | What it proves |
|---|---|
| `check_static.mjs` | Every asset is served; every DOM id the JS reaches for exists; every `fetch()` path maps to a real route; every import resolves; no banned phrase |
| `check_contract.mjs` | Every field the views read is present in a real payload, and no field renders as the string `"undefined"` |
| `check_chart.mjs` | The SVG renderer produces valid geometry from real bars — no negative heights, nothing outside the viewBox, sane degenerate input |
| `check_render.mjs` | Every view renders without throwing, produces HTML, and **contains no error panel** — a check "did not throw" and "produced HTML" are both satisfied by |
| `check_voice.mjs` | Voice with no browser and no microphone, via injected fakes: the supported path, duplicate final events, the unsupported fallback, permission denial by every code browsers send, intent and symbol extraction, and that the spoken sentence quotes exactly the figures the card rendered |
| `check_command.mjs` | The unified router, purely: every command, both request routes and voice, context carry-over, symbol extraction, refusals, and the assertion that it holds no ticker of its own and reaches no engine |

If Node is not installed the runner says so and exits cleanly — a missing
optional tool must not fail the suite.

These exist because a syntax check cannot see a rendering bug. They caught a
chart legend printing `[1,2,3]` as its label, and moving-average lines drawn at
negative coordinates painting over the price axis.

### Live check (optional)

```powershell
.\.venv\Scripts\python.exe tests\live_check.py
.\.venv\Scripts\python.exe tests\live_analysis_check.py
.\.venv\Scripts\python.exe tests\live_horizon_check.py
.\.venv\Scripts\python.exe tests\live_setup_check.py
.\.venv\Scripts\python.exe tests\live_ai_check.py
.\.venv\Scripts\python.exe tests\live_probability_check.py
.\.venv\Scripts\python.exe tests\live_assessment_check.py
```

Run `live_view_dump.py` **with the server already running** — it renders every
sidebar route against it:

```powershell
.\.venv\Scripts\python.exe run.py --port 5000
# in a second shell:
.\.venv\Scripts\python.exe tests\live_view_dump.py
```

The first hits the real data source end to end: quotes, history, fundamentals,
market context, cache behaviour and error handling. The second runs the analysis
engine over real NSE history for four large caps, plus intraday bars and a
deliberately-short history. The third runs all five horizons and all five
strategies against real data, including the refusal path. The fourth builds real
setups across all five horizons and exercises the stop/target fills on two years
of live RELIANCE data. The fifth runs the AI layer over a real socket against a
local fake model service, covering the failure paths a live provider cannot be
made to produce on demand.

All six are kept out of `run_tests.py` on purpose — a suite that depends on a
third-party endpoint fails when that endpoint rate-limits, and then the failure
says nothing about NEXUS. Between them they have caught fifteen real bugs the
offline suite structurally could not.

`live_assessment_check.py` (the seventh) exists because `test_assessment.py`
proves the combination logic on synthetic fixtures, where the expected values can
be worked out by hand. It checks the three symbols the brief names — TCS/intraday
which produces a percentage, RELIANCE/swing which is refused, and
INFY/positional which sits on the edge of the threshold — plus the invariant that
`/api/verdict` and `/api/assessment` cannot disagree about state or sample size.

The fourth exists because the setup tests drive the builder with hand-made
module results whose shape I chose. Real modules produce missing fields and
empty level lists I did not anticipate. It is what found the anchor-side bug
where a long could be anchored on a support level above the current price, and
the fake `1.00R` that appeared whenever no structural target existed.

The sixth (`live_probability_check.py`) exists because `test_probability.py`
proves the arithmetic on synthetic frames. That leaves open what the engine does
on the history a real symbol actually has — where the interesting cases are the
*refusals*, since two of the five horizons on RELIANCE decline to produce a
percentage. It reports the measured numbers rather than asserting on them
(they change with the data source) and asserts every invariant that must hold
regardless: no sample larger than its window, counts that sum to the sample
size, percentages traceable to those counts, a percentage never published beside
a refusal, and no promise language in the payload.

Two diagnostic scripts render the probability card against the live server so
the card can be read without a browser attached to the session:

```powershell
node tests\frontend\dump_probability_card.mjs http://127.0.0.1:5000
node tests\frontend\read_probability_card.mjs http://127.0.0.1:5000 RELIANCE swing
```

The first prints the card's structure for all five horizons; the second prints
one horizon as the plain text a reader would actually see.

A third renders the **real Stock Analysis view** against the live server and
proves the spoken summary and the displayed card are describing one measurement —
reading the numbers back out of the rendered HTML and comparing them with the
figures the sentence interpolated:

```powershell
node tests\frontend\verify_voice_verdict.mjs http://127.0.0.1:5000
node tests\frontend\verify_assessment.mjs http://127.0.0.1:5000
node tests\frontend\verify_command.mjs http://127.0.0.1:5000
node tests\frontend\read_compare.mjs http://127.0.0.1:5000 intraday
```

`verify_command.mjs` drives the **executor** against the live server: a phrase
becomes a ticker or does not, a watchlist really gains and loses an entry, a
refused command navigates nowhere, and a follow-up quotes the figures already on
screen. `read_compare.mjs` prints the compare view as a person would read it.

---

## Architecture

```
config.py                    Single source of truth for every tunable
data\
  costs.py                   Indian STT / brokerage / GST / stamp duty model
  models.py                  Quote / Fundamentals / MarketContext + Metric
  errors.py                  Typed provider errors
  symbols.py                 Symbol and exchange normalisation
  provider.py                MarketDataProvider ABC  <- the abstraction
  cache.py                   TTL disk cache
  providers\
    __init__.py              Registry + get_provider() factory
    yfinance_provider.py     The only file that knows yfinance exists
    ai_client.py             Remote model call - the other I/O boundary
engine\                      <-- oldest, most tested code. Keep it at the bottom.
  indicators.py              SMA EMA WMA RSI MACD Stoch ATR BB Donchian ST VWAP OBV
  strategy.py                Strategy ABC + name registry
  backtest.py                No-lookahead engine, stops/targets, metrics
storage\                      Runtime JSON state (watchlist, portfolio)
analysis\                    Independent modules
  base.py              Evidence / Finding / DataQuality + INSUFFICIENT_DATA
  technical.py         Indicator readings, plain language, opening range, VWAP
  trend.py             Direction, strength and market structure
  candles.py           10 candlestick patterns, graded against context
  volume.py            Relative volume, OBV trend, liquidity
  support_resistance.py  Levels price has reacted at before
  risk.py              Volatility, drawdown, gaps, liquidity, data limits
  market_context.py    Whether the market is a tailwind or a headwind
  fundamentals.py      Growth, margins, returns, leverage, valuation
  horizons.py          The five horizons: which modules, which data, what not
  report.py            Assembles the above into structured output
  setup.py             Entry/stop/targets/risk-reward as an analytical scenario
  backtest_run.py      Strategy vs buy-and-hold, and the caveats on both
  ai_explainer.py      Brief building and reply verification. Cannot reach a socket.
strategies\                  Five backtestable signal strategies
store\                       User state
  __init__.py            Exports
  state.py               Watchlist + positions: validation, atomic writes,
                          corrupt-file quarantine
  settings.py            The ten allowlisted overrides, validated and atomic
data\memory.py            Resident memory from the OS, no dependency
web\
  __init__.py          Lazy re-export of the app factory
  api.py               JSON endpoints - one shape for success, one for failure
  app.py               Application factory, static files, error handlers
ui\                         Vanilla ES modules, dark theme, SVG charts
  index.html           The shell and the navigation
  css/                 tokens / base / layout / components
  js/
    app.js             Router, view lifecycle, search, health
    api.js             Fetch wrapper - nothing throws; every result is ok/not-ok
    format.js          Rupees, percents, Indian scale, direction
    components/        charts.js (SVG), ui.js (cards, badges, toasts), ai_panel.js
    views/             dashboard, markets, analysis, setup, backtest, watchlist, portfolio
```

**Dependency direction is one-way.** `engine` imports nothing from `analysis`,
`web` or `ui`. `data` imports nothing from `analysis`, `web` or `ui`. `analysis`
imports nothing from `strategies` or `web`. Everything is built on top of these
layers, never inside them.

The **provider abstraction** is the important boundary. Only
`data/providers/*.py` may import yfinance. The analysis engine depends on
`data.provider.MarketDataProvider` and nothing else, so replacing the data
source is one line in `config.py` plus one new file. All three boundaries are
enforced by tests that walk the AST of every module, so a regression is caught
rather than discovered later.

**No analysis module imports another.** They take data in and return an
`Evidence`. That is what lets Phase 3 run a different subset per horizon —
Jobbing needs candles and volume, a long-term investor needs fundamentals and
trend. `report.py` is the only place that wires them together, and it passes
context between them rather than letting them depend on each other.

### The analysis contract

Every module returns an `Evidence`, and every module follows the same three
rules:

1. **Insufficient data is a first-class answer.** A module that cannot answer
   returns `INSUFFICIENT_DATA` and says why, rather than degrading quietly.

   ```python
   technical.analyze(frame_of_15_bars).verdict   # "insufficient data"
   ```

2. **Warm-up is not data.** An indicator over its first *N* bars is undefined,
   and that is reported separately from "the series is too short". A module
   will not say it has 60 usable bars when its own core requirement is 35 and
   its optional 200-day average is not yet computed.

3. **No module may invent a number.** Anything absent is `None`, never a
   default. Nothing is summed into a single score, because a score hides the
   disagreement that actually matters.

### Conflicting evidence is preserved, not averaged

This is the behaviour that matters most, and it is tested:

```python
blended = report.blend({"technical": bullish, "trend": bearish})
blended["trend"]      # "mixed"  - not a weighted average picking a side
blended["confidence"] # 0.3      - and low confidence in that
```

The evidence summary lists what supports and what contradicts. Risk readings
are deliberately excluded from the directional blend, so an expensive or
illiquid stock cannot be made to look bearish. Momentum always states its
direction (`"strong bearish"`, never a bare `"strong"`).

### Two rules that must not be broken

**1. No lookahead, ever.**
A signal generated from bar *t* executes at bar *t+1*'s **open**. A strategy
may read the current bar and earlier — never the next bar. Filling at the
signal bar's close is the single largest source of inflated backtest results,
and it is directly tested in `tests/test_backtest.py`.

**2. Never invent data.**
If a value is unavailable, report `INSUFFICIENT DATA` or list it under
*Missing information*. Never fabricate a price, a fundamental figure or a
pattern.

This is enforced structurally, not by discipline. Every optional figure is a
`Metric`, which knows whether it holds a value:

```python
fundamentals.roce_pct.available   # False
fundamentals.roce_pct.value       # None - never 0.0
"roce_pct" in fundamentals.missing_fields()   # True
```

`Metric.of()` turns every flavour of "no data" — `None`, `NaN`, `"None"`,
`"-"`, `N/A`, infinity — into an explicit absence. A missing ROCE reported as
`0` would read as "this company earns nothing on capital", which is a confident
and completely false statement. `Fundamentals.coverage_pct()` is a
**data-quality** score, not a company-quality score, and below 40% coverage no
verdict is offered at all.

ROCE is a live example: yfinance supplies no return-on-capital figure for most
Indian tickers, and `returnOnAssets` — which does sometimes appear — is a
different ratio on a different denominator. NEXUS therefore leaves ROCE
missing rather than passing ROA off as ROCE.

Candlestick patterns get the same treatment. A hammer and a hanging man are the
*same shape*; only the preceding trend separates them, so `candles.classify`
renames one into the other and a pattern is only reported `confirmed` when at
least **two** independent criteria agree — trend alone is a coincidence, not
confirmation.

---

## What exists today

| Area | State |
|---|---|
| Technical indicators | **Done** — SMA, EMA, WMA, RSI (Wilder), MACD, Stochastic, ROC, momentum, True Range, ATR, Bollinger, ATR%, Donchian, SuperTrend. NumPy only, no TA-Lib. |
| Strategy contract + registry | **Done** — ABC with `warmup`, lookahead-isolated `generate_signals_ahead()`. |
| Backtest engine | **Done** — next-bar-open fills, mark-to-market, position sizing caps, forced end-of-window close, optional stop-loss and take-profit. |
| Indian cost model | **Done** — STT (asymmetric intraday/delivery), brokerage with per-order cap, exchange, SEBI, stamp duty (buy-only), GST (excluding STT), slippage tracked separately. |
| Performance metrics | **Done** — CAGR, Sharpe, Sortino, max drawdown, profit factor, expectancy, losing streaks, exposure. |
| Tests | **Done** - 2044 Python assertions across 16 files, plus 807 frontend checks across 6 files. All passing. |
| Market data connection | **Done** — `MarketDataProvider` ABC, yfinance provider, TTL cache. Real NSE/BSE/NIFTY/SENSEX verified end to end. |
| Technical analysis | **Done** — indicators, plus plain-language interpretation and per-field caveats. VWAP and OBV added to the engine. |
| Trend | **Done** — direction, strength, higher-highs/higher-lows structure. |
| Candlestick | **Done** — all 10 patterns, graded against trend + volume + levels, never confirmed on one criterion alone. |
| Volume | **Done** — relative volume, OBV direction, divergence, liquidity grading. |
| Support / resistance | **Done** — clustered swing levels plus classic pivots. |
| Risk | **Done** — volatility, drawdown, gap behaviour, liquidity, data limitations. |
| Market context | **Done** — index trends, alignment, conflicts surfaced. |
| Fundamentals | **Done** — growth, margins, returns, leverage, valuation, with a coverage floor. |
| Structured report | **Done** — `analysis.report.build_report()` returns the full JSON structure. |
| Horizons | **Done** — five horizons, each with its own module priority, data requirement and declared limits. |
| Strategies | **Done** — five registered, lookahead-free strategies. Currently unprofitable on real data; see above. |
| UI / API | **Done** — Flask JSON API, dark SPA, hand-written SVG charts. |
| Watchlist | **Done** — JSON-backed, per-symbol price isolation, manual refresh with a 60s floor. |
| Portfolio | **Done** — weighted-average cost basis, P/L null when unpriceable. No broker connection. |
| Trade setups | **Done** — entry zone, stop zone, structural targets, risk/reward, validity conditions, position sizing. All framed as scenarios. |
| Backtest interface | **Done** — strategy against a buy-and-hold benchmark, equity + drawdown chart, costs broken out, caveats always shown. No parameter tuning. |
| Probability + evidence | **Done** — historical conditional frequency per horizon from the strategy's own signals. Sample size, LOW/MEDIUM/HIGH grade, measured sideways band, traceable method. Withholds every percentage the sample cannot support. |
| NEXUS verdict | **Done** — FAVOURABLE / NEUTRAL / UNFAVOURABLE / INSUFFICIENT EVIDENCE, derived by a pure function of the measured probabilities. Margins scale with the evidence grade. No BUY/SELL state or control. |
| Final assessment | **Done** — one combined answer from the modules, the probability, the verdict and the existing backtest engine. Conflicts surfaced rather than averaged; missing capabilities named. |
| Voice assistant | **Done** — browser-native recognition and synthesis, editable transcript, server-side ticker resolution that refuses to guess, duplicate-event suppression, spoken summary read from the same payload the card renders. Degrades fully to typing. |
| AI explanation layer | **Done** — remote, prose-only brief, every figure verified, promise language refused, no fallback. Off by default. |
| Settings | **Done** — ten allowlisted values, all-or-nothing writes, restart stated on every response. |
| Memory reporting | **Done** — resident memory from the OS, no dependency. ~77 MB on a 4.15 GB machine. |
| Version control | **`.gitignore` written, `git init` not run** — git is not installed here. |

Every layer now works against real NSE data, and the roadmap is complete.

### Running the analysis engine

```python
from data.providers import get_provider
from analysis import report

provider = get_provider()
history  = provider.get_history("RELIANCE", interval="1d", period="1y")
result   = report.build_report(
    history, "RELIANCE", "NSE", "1d",
    source=provider.name,
    quote=provider.get_quote("RELIANCE"),
    fundamentals=provider.get_fundamentals("RELIANCE"),
    context=provider.get_market_context(),
)

result["trend"]["direction"]        # 'bearish'
result["momentum"]["state"]         # 'strong bearish'
result["technicals"]["data"]["rsi_14"]
result["evidence_summary"]["read"]   # 'Lean bearish, with 2 contradicting factor(s)...'
result["warnings"]                  # data limits, stated explicitly
```

Modules run in about **0.1s** on a cached 251-bar daily series.

### The horizons

Five, and each one changes *which analysis runs* — not just the bar size.

| Horizon | Bars | Modules, in priority order | Risk/trade |
|---|---|---|---|
| **Jobbing** | 5m | technical → volume → candlestick → levels → risk → context | 0.50% |
| **Intraday** | 15m | technical → volume → candlestick → context → levels → risk | 0.75% |
| **Swing** | 1d | technical → trend → volume → levels → candlestick → context → risk | 1.00% |
| **Positional** | 1d | trend → fundamentals → technical → context → levels → risk | 1.25% |
| **Long-Term** | 1wk | fundamentals → trend → risk → context | 1.50% |

Risk per trade rises as turnover falls — more positions held longer can each
afford more.

```python
from analysis.horizons import get_horizon, check_feasibility
from analysis import report

horizon = get_horizon("jobbing")
check_feasibility(horizon, bars=250, interval="1d").problems
# ('Jobbing needs intraday bars but 1d data was supplied. Request 5m instead.',)
```

**The selector refuses rather than guesses.** This is the behaviour worth
having: handed daily bars, the jobbing horizon returns `insufficient data` and
names what to request, instead of returning a daily-bar answer wearing an
intraday label. All eight modules would have run happily and produced
something confidently wrong.

Each horizon also declares what it **cannot** do, and those lines are carried
into every report it produces:

- Jobbing: no order book or tick data, so real liquidity cannot be measured
- Swing: fundamentals are excluded — too slow to time a swing entry
- Long-term: no moat, management or governance analysis; ROCE may simply be unavailable

### Horizons and strategies are two different things

Both are called "a strategy", and conflating them would be a mistake:

- **`analysis/horizons.py`** — a *lens*. Which modules run, which interval, what
  the horizon cannot do. This is what the UI selector changes, and it produces
  the readable analysis.
- **`strategies/`** — a *testable claim*. Bars in, `+1/0` out, for
  `engine/backtest.py` to fill on the next bar's open.

**No strategy contains fundamentals, deliberately.** A backtest walks forward
one bar at a time, and historical fundamentals for every past bar do not exist
in the data layer. Putting them in a signal would mean either using the future
— which the engine correctly forbids — or applying today's figures to a
two-year-old decision. Fundamentals are horizon *context*, reported alongside,
never inside a signal.

### The strategies do not currently make money

Measured on real RELIANCE data, with no parameter tuning, and reported as found:

| Strategy | Bars | Trades | Return | Verdict |
|---|---|---|---|---|
| `jobbing_momentum` | 1458 (5m) | 79 | −6.9% | weak — negative after costs |
| `intraday_trend` | 498 (15m) | 26 | −3.5% | weak — below 30 trades |
| `swing_pullback` | 251 (1d) | 0 | 0.0% | no trades — conditions never occurred (see below) |
| `positional_trend` | 500 (1d) | 5 | −0.3% | weak — below 30 trades |
| `long_term_trend` | 261 (1wk) | 6 | −5.0% | weak — below 30 trades |

This is the expected starting point, and the point of the exercise is that
NEXUS says so rather than hiding it. One stock, one period, no optimisation,
real Indian transaction costs. A strategy that looked good here would be
evidence of curve-fitting, not edge.

### Why `swing_pullback` produces zero trades

Phase 9 measured this properly rather than leaving it as a suspicion, and the
answer is **not a bug**:

| Window | RELIANCE | TCS | INFY | HDFCBANK |
|---|---|---|---|---|
| 2 years (500 bars) | 38 signals | 5 | 13 | 52 |
| 1 year (251 bars) | **0** | **0** | **0** | — |

The horizon requests one year. Over one year the strategy signals **zero times
on every large cap checked**. Its entry requires a sustained uptrend (SMA50
above SMA200) *and* price near the 50-day average *and* RSI rising — and these
names have not been in an uptrend for long enough over this window.

The condition stands. Loosening it until trades appear would be fitting the
strategy to this window rather than finding an edge, and Phase 7's backtest
screen says so in as many words whenever a run produces nothing:

> The strategy's entry conditions never occurred in this window (0 signals across
> 60 bars of warm-up). Its rules require a sustained uptrend, and this stock has
> not been in one here. That is a fact about these dates, not a fault to be
> tuned away — loosening the conditions until trades appear is fitting the
> strategy to this window rather than finding an edge.

Phase 9 also made the diagnosis distinguish **zero signals** from **signals that
did not become trades**. They are different faults, and the second one points at
sizing or cash, not at the entry logic. Telling a user to "check parameters"
when the signals were there and got filtered is how people end up tuning a
strategy until a backtest flatters them.

Reproduce with:

```powershell
.\.venv\Scripts\python.exe tests\live_horizon_check.py
```

---

## Roadmap

Each phase is independently runnable and testable. Stop after each one and
confirm before continuing.

| Phase | Work | Status |
|---|---|---|
| **0 — Foundation** | `requirements.txt`, test runner, package markers, fix broken test, README | **Done** |
| **1 — Data layer** | `MarketDataProvider` ABC, yfinance provider, TTL cache, symbol normalisation, typed errors | **Done** |
| **2 — Analysis engine** | `analysis/` — technical, trend, candles, volume, S/R, risk, market context, fundamentals, report | **Done** |
| **3 — Horizons** | Module priority per Jobbing → Long-Term; 5 registered strategies | **Done** |
| **4 — Web shell** | Flask JSON API, dark UI, navigation, SVG chart component | **Done** |
| **5 — Watchlist + Portfolio** | JSON storage, manual refresh (no 1-second polling) | **Done** |
| **6 — Trade setup** | Entry zone, stop-loss, targets, risk/reward, validity conditions. Stops and targets added to the backtest engine. | **Done** |
| **7 — Backtest UI** | Surface the existing engine through the interface, against a buy-and-hold benchmark | **Done** |
| **8 — AI layer** | Remote API for explanation only. Never for numbers, never for market data. | **Done** |
| **9 — Settings + polish** | Refresh intervals, performance guardrails, `.gitignore` | **Done** |
| **10 — Probability + evidence** | Historical conditional frequency per horizon, with sample size, evidence grade and traceable method. Refuses rather than estimating. | **Done** |
| **11 — Verdict + voice** | FAVOURABLE / NEUTRAL / UNFAVOURABLE / INSUFFICIENT EVIDENCE derived from the measured probabilities. Browser-native speech recognition, spoken-symbol resolution against the shipped universe, spoken summary read from the same payload the card renders. | **Done** |
| **12 — Final assessment** | One combined answer from everything that already ran: modules, probability, verdict and the existing backtest engine. Conflicts surfaced rather than averaged. | **Done** |
| **13 — Unified command center** | One command bar and one router, shared by the keyboard and the microphone. Routes to the existing views; refuses what has no engine. | **Done** |

---

## Unified command center

Type or speak a sentence. The same router handles both.

```
Analyse TCS for intraday.
Backtest Reliance for swing.
Show my watchlist.
Add Infosys to my watchlist.
What are the risks?
Compare TCS and Infosys for swing.
Open settings.
```

### ONE router, not two

`ui/js/command/router.js` is the only intent parser in the project.
`ui/js/voice/intent.js` **re-exports it**. The microphone and the command bar
therefore cannot disagree, because there is nothing to disagree with — and a
routing bug shows up as a failing assertion rather than as a stock that quietly
got analysed.

The router is a pure function of a string. No model, no weights, no network call
to classify intent, no LLM in the path.

### It knows no stock names

The router holds no ticker, no alias list and no universe. It extracts a
**candidate phrase** and the executor resolves it against
`config.DEFAULT_UNIVERSE` on the server. A second symbol list would be a second
thing to keep in step with the first; a guess would mean the user is silently
shown a different company's numbers.

### What it routes to

| Intent | Lands on |
|---|---|
| analysis / setup / backtest | `#/{view}/{symbol}/{horizon}` — the existing views |
| compare | `#/compare/{symbols}/{horizon}` |
| watchlist add / remove / show / analyse | the existing watchlist view |
| portfolio | the existing portfolio view |
| navigate | dashboard, markets, settings, watchlist |
| why / risks / probability / evidence | answered from the current reading, nothing re-runs |

It computes nothing. It decides *which* existing screen, and hands it a symbol
the server has already vouched for.

### Commands with no engine behind them

**NEXUS has no paper-trading account.** No cash ledger, no order fills, no trade
log. What it has is a portfolio of positions you record yourself, and that
response says so: *"Positions are recorded by you."*

So these are parsed, routed, and then **refused in full**:

| Command | What NEXUS says |
|---|---|
| Show my virtual balance | no cash account, because no orders and no ledger. Offer the portfolio instead |
| Show my paper trade history | no trade log, because it has never placed a trade |
| Simulate a paper buy / sell | cannot simulate an order, at any price. Add the position yourself |

Mapping them onto the portfolio screen would answer a different question while
appearing to comply. Each refusal says no number, contains no digits, and is
read aloud.

### Follow-ups read the result on screen

```
Analyse TCS for intraday.
Why?                       -> the statement and the factors, from the current payload
What are the risks?        -> the limitations, from the current payload
Show probability.          -> the SAME figures the card shows
How strong is the evidence? -> the grade and the sample size
```

No request is made and nothing reloads. `setCurrentAssessment()` publishes the
payload the analysis view rendered, so the spoken answer quotes figures the
reader can see.

### Context carries across commands

```
Analyse TCS for intraday.
What about swing?   -> TCS, swing
Backtest it.        -> backtest TCS swing
Why?                -> about TCS swing
```

### Comparisons are capped, and say so

`COMPARE_LIMIT = 6`. A watchlist can hold twenty symbols, and a careless command
would queue twenty sequential indicator passes on a 4 GB machine. Beyond the cap
the dropped names are **named in the response**, not silently truncated.

Compare asks `/api/verdict` once per stock — **not** `/api/assessment`, which
would also run a backtest per symbol for data the table never shows.

### The autocomplete still works

A bare ticker typed into the command bar opens the analysis screen exactly as
before, and the suggestion dropdown behaves identically. Nothing that worked
before stopped working.

---

## Final NEXUS assessment

`GET /api/assessment?symbol=TCS&horizon=intraday`, shown as the primary card on
the Stock Analysis screen.

```
NEXUS VERDICT                              [LIVE]
UNFAVOURABLE

Based on the available evidence, this intraday setup is unfavourable.

Positive scenario 20.0%    Negative scenario 66.1%
Evidence strength  HIGH    Sample size  115

▸ Why          supporting / opposing factors, plus where they disagree
▸ Risks        limitations, and what is not available at all
▸ Methodology  outcome definition, evidence quality, the backtest
▸ Data status  freshness, in NEXUS's own words
```

### It measures nothing new

`derive_assessment()` reads four things that already exist:

| Reused from | |
|---|---|
| `analysis.report.run_modules` | the seven analysis modules |
| `analysis.probability` | the measured historical frequency |
| `analysis.verdict` | the four-state reading of it |
| `analysis.backtest_run.run_strategy` | the existing engine's own assessment |

No new indicator, no new weighting, no second backtest, no second probability.
The backtest alone costs 47–92 ms on an in-memory frame, which is why it runs
inline.

### The verdict word is NOT re-derived

It arrives in the payload from `/api/verdict`, unchanged, under margins published
in that module's payload. The assessment layer has no thresholds of its own — a
test asserts it assigns none — so the card and the probability panel cannot end up
saying different things about one stock on one day.

### Modules corroborate; they do not vote

**This is the decision worth arguing with.** Trend, momentum, volume,
candlesticks, levels and market context are reported as the *reason*. Where they
contradict the measured history, the contradiction is **surfaced, not averaged**:

> *The measured history reads unfavourable, but Candlestick, Support and
> resistance read in favour. NEXUS reports both rather than averaging them into
> one number.*

A weighted blend of seven verdicts against a 115-case sample would produce a
number with no sample size and no margin attached, and would hide exactly the
disagreement a reader needs to see. This project already has a rule for that:
*conflicting evidence is preserved, not averaged*.

A module that returned `insufficient data` contributes **nothing**, because
silence would otherwise read as agreement.

### The backtest is quoted, not summarised

```
Strategy backtest over the same window: WEAK RESULT: only 20 trades (below 30)
- too few to be statistically meaningful
```

That is `backtest_run.assess()`'s own sentence, the same one the Backtesting
screen shows, from the same engine.

### Missing things are named

Sector context is **not available**, and the card says so:

> Sector context is not available. This provider does not supply a sector field,
> and per-sector norms are deliberately not applied without one — a bank's
> leverage and an FMCG company's are not comparable.

NEXUS has no sector module and does not invent per-sector norms. Naming the gap is
more useful than omitting it.

### Live results, measured today

```
symbol    horizon     verdict                  pos          neg     n  grade     data
TCS       intraday    UNFAVOURABLE             20.0%       66.1%  115  HIGH      live
INFY      positional  UNFAVOURABLE             22.2%       63.9%   36  LOW       delayed
RELIANCE  swing       INSUFFICIENT EVIDENCE    UNAVAILABLE  --       0  LOW       delayed
TCS       long_term   INSUFFICIENT EVIDENCE    UNAVAILABLE  --       0  LOW       delayed
```

### Data status is never softened

`LIVE` · `DELAYED` · `CACHED` · `MARKET CLOSED` · `DATA UNAVAILABLE`

A daily-or-longer bar is **never** `live` even when stamped today, because it
settles at the end of the session. A history older than the 12-day limit is
`DATA UNAVAILABLE` with a note naming the age and saying plainly:

> This is stale data, not a stock that has stopped existing.

### The spoken answer and the card cannot disagree

`composeAssessmentSpeech()` takes the payload the card was rendered from and
returns the sentence **plus the figures it interpolated**.
`tests/frontend/verify_assessment.mjs` renders the real view against the live
server, reads the numbers back out of the HTML, and compares them:

```
card : UNFAVOURABLE | pos=20.0% neg=66.1% n=115 grade=HIGH
says : "...the favourable outcome was 20 point 0 percent and the adverse
        outcome was 66 point 1 percent, measured over 115 comparable
        historical setups. Evidence strength is high."
```

### New spoken questions, answered without re-running

"Why is this setup favourable?" and "What are the risks?" are recognised as
questions about the result **already on screen**, and are answered from the
current payload. Re-running a full analysis to answer "why?" would be wasteful and
would visibly reload the screen for what is a question about text that is already
there.

### British spellings

The states are `FAVOURABLE` / `UNFAVOURABLE`, matching the rest of this codebase
(`risk_per_trade`, `hit rate`, `behaviour`). Consistent with everything else
rather than mixing conventions inside one card.

---

## NEXUS verdict

`GET /api/verdict?symbol=TCS&horizon=intraday`, and shown as a card on the
Stock Analysis screen.

```
NEXUS VERDICT
UNFAVOURABLE                       [LIVE]

Positive scenario   20.0%     Negative scenario   67.0%    Evidence strength  HIGH
                                                                          sample size 115
```

### It is a reading, not a measurement

`derive_verdict()` is a **pure function** of what
`analysis.probability.assess_probability()` returned. It fetches nothing,
computes no indicator, and opens no second backtest. That is what guarantees the
verdict and the probability card can never disagree — they describe one
measurement, because there is only one.

### Margins are thresholds, not probabilities

| Evidence | Margin required for a directional word |
|---|---|
| HIGH | 5 points |
| MEDIUM | 10 points |
| LOW | 20 points |

`20 points` is a difference in how often something happened. It is never shown as
a chance, and there is no field on the card that could be misread as one.

**LOW evidence still gets a verdict**, with a much wider margin. Suppressing it
would make a large-but-uninformative sample and a small-but-decisive one both
produce no answer, and the reader would lose the fact that the small sample
actually pointed somewhere. The grade is displayed beside the word precisely so
the two can be weighed separately.

### There is no BUY, SELL or HOLD

Not a state, not a button, not a hint. The four states are `favourable`,
`neutral`, `unfavourable`, `insufficient evidence`, and a test asserts none of
them is an action word. NEXUS reports what comparable past cases did; acting on
that is the reader's decision.

### Live results, measured today

```
TCS            intraday   unfavourable           20.0% / 67.0%   n=115  HIGH    live
RELIANCE       intraday   unfavourable           17.4% / 68.5%   n= 92  MEDIUM  live
INFY           jobbing    unfavourable           21.1% / 72.2%   n= 90  MEDIUM  live
RELIANCE       swing      insufficient evidence  withheld        n=  0  LOW     delayed
RELIANCE       positional insufficient evidence  withheld        n=  0  LOW     delayed
```

On the intraday and jobbing horizons every one of these large caps reads
**unfavourable** on the measured cases. That is what the data said today, and it
was not tuned until it said otherwise.

### The outcome definition is stored, not implied

"Positive 20%" is meaningless without knowing what counted as positive, so the
card renders the definition it used, built per horizon:

> **Positive outcome** — the price was higher than it was at the moment the rule
> fired, by more than the sideways band, 8 bars later
> **Sideways band** — 0.084% (0.25 x ATR(14), as a share of price)

---

## Voice

Press **Voice** on the Stock Analysis screen.

### What it is

Browser-native `SpeechRecognition` / `webkitSpeechRecognition` in, native
`SpeechSynthesis` out. No model, no server-side audio, nothing heavy added to a
4 GB machine.

### The pipeline

```
speech -> transcript (editable) -> intent -> server-side symbol resolution
       -> the EXISTING view router -> existing analysis engine
       -> existing probability engine -> NEXUS VERDICT
       -> card on screen -> spoken summary from the same payload
```

**No second analysis engine.** Voice supplies two things — a symbol and a horizon
— and hands them to `navigate()`, the same router a typed symbol uses. It cannot
drift from the typed path because it is the typed path.

### A voice interface must never guess a ticker

This is the one failure mode that matters. A wrong ticker silently analyses a
different company, and every number on screen then refers to something the user
did not ask about.

So resolution happens **on the server**, against `config.DEFAULT_UNIVERSE`, and
has three passes and no fuzzy fallback:

| | Example | |
|---|---|---|
| 1 | `"TCS"` | already a supported ticker |
| 2 | `"infosys"` | a declared alias → INFY |
| 3 | `"analyse tcs stock"` | a whole-word ticker mention inside the phrase |
| — | `"zebra"` | **unresolved**, with the supported list |

No edit distance. No "closest name". A near miss returns unresolved. `Infosys` →
INFY works because INFY is in the shipped universe, and a test fails the build if
any alias points outside it.

### States, all visible

`idle` · `listening` · `processing` · `speaking` · `error` · `unsupported`

Plus a **Stop speaking** control. Microphone denial gets its own state with its
own wording, because "Speech recognition failed" tells the user nothing about
what to do.

### Unsupported browsers lose nothing

No `SpeechRecognition` → the panel explains it and **typing works exactly as
before**. Voice is an addition, never a gate.

### Duplicate protection has two layers

`SpeechRecognition` emits `final` repeatedly — on first hearing a phrase, on
revision, and on settling. Left alone that runs the same analysis three times and
the screen visibly reloads between each.

1. The recogniser latches on the first final result (`voice/speech.js`).
2. The panel refuses to run while a request is in flight, or for text it has
   already run.

Suppressed duplicates are still **reported**, with a note — swallowing them makes
a stuck microphone impossible to diagnose.

### The spoken sentence and the card cannot disagree

`composeSpokenSummary()` takes the payload the card was rendered from and returns
both the sentence *and* the figures it interpolated.
`tests/frontend/verify_voice_verdict.mjs` renders the real view against the live
server, reads the numbers back out of the HTML, and asserts they match. A future
edit that changes one without the other fails the build.

```
card   : positive=20.0% negative=67.0% sample=115 grade=HIGH
says   : "...In 115 comparable cases, the favourable outcome was 20 point 0
          percent and the adverse outcome was 67 point 0 percent... Evidence
          strength is high..."
```

Percentages are spelled out ("20 point 0 percent") because speech engines read
`%` inconsistently.

### What it refuses to say

No guarantees, no predictions, no odds. A percentage is **always accompanied by
its count**, because "67%" alone invites a forecast reading and "67% of 91
measured cases" does not. When the evidence was insufficient it says so and
stops — there is no fallback sentence, and `composeSpokenSummary(null)` returns
an empty string rather than something reassuring.

### Hindi and Hinglish

Every phrase lives in a table in `voice/intent.js` as **data**, so adding
Devanagari means adding entries — `parseIntent` does not change, and its
longest-phrase matcher already handles multi-token phrases by token count rather
than character shape.

**Transliteration is deliberately not implemented.** The browser returns whatever
script the user spoke, so "Infosys" spoken in Hindi arrives in Devanagari and
would need transliterating before it could match. Rather than ship a
half-working matcher that silently resolves the wrong stock, the tables are ready
for it and the step is left explicit and unimplemented. Devanagari input is
currently **refused with a stated reason** rather than guessed.

---

## Probability + evidence

`GET /api/probability?symbol=RELIANCE&horizon=intraday`, and shown as a card on
the Trade Setup screen.

### What the number is

> When this horizon's own rule fired, here is how often the next N bars went up,
> down or sideways, measured over the history NEXUS has.

It is a description of the past. It is not a forecast, not a probability of what
happens next, and not advice. The words *chance*, *odds* and *likely* appear
nowhere in the payload, because all three invite reading it as a prediction.

### Two populations, both shown

| | Meaning |
|---|---|
| **When this rule fired** | Bars where the horizon's registered strategy signalled. The interesting one, and usually the small one. |
| **All bars** | Every bar in the window. What usually happens, with a large sample. |

Reporting only the conditional figure would overstate everything: a rule that
fires 26 times cannot speak for the whole history. Showing both, with their
sample sizes, is the difference between "this happened" and "this happens".

### Why the event is the strategy's own signal

The conditioning event is the horizon's registered strategy firing, reached
through the same `prepare()` and `generate_signals()` the backtest engine
already calls. No indicator is re-implemented here, so there is no second copy
of a rule that could drift from the first. **The trade setup's entry condition
and this engine's event condition are literally the same condition.**

### The sideways band is measured, not assumed

A move smaller than **a quarter of the stock's own ATR** is called sideways.
Using ATR rather than a fixed percentage means the band scales with the
instrument: on RELIANCE it came out at 0.06% for jobbing and 1.18% for
long-term. A percentage published without its definition of "sideways" is not
interpretable, so the band used is always shown alongside the result.

### Refusing is the common case

On RELIANCE today, three of five horizons produce a percentage. The other two
do not, and that is the feature working:

```
horizon     state              evid   n      up          down
jobbing     available          HIGH   110    24.5%       56.4%
intraday    available          MEDIUM  84    15.5%       71.4%
swing       insufficient data  LOW    0      not reported  not reported
positional  insufficient data  LOW    14     not reported  not reported
long_term   available          LOW    51     37.3%       45.1%
```

The thresholds are published in every payload so a refusal can be argued with:
`min_conditional_samples` 30, `min_baseline_samples` 60, `min_range_samples` 40,
`HIGH_SAMPLE` 100, `MEDIUM_SAMPLE` 40.

### A percentage is never published beside a refusal

This was a real defect the tests caught. The engine marked a 12-observation
conditional as `insufficient data` **while still publishing
`favourable_pct: 100.0` beside it** — two contradictory numbers on one screen,
where a reader glancing at the big green 100% would be looking at twelve
observations.

`Population` now separates the two. The **counts** are always kept, because they
are what was actually observed, but every percentage returns `None` when the
sample is too small to support one:

```python
favourable = 12, unfavourable = 0, neutral = 0   # sample_size 12, reportable False
favourable_pct = None                           # not 100.0
```

### Evidence grading is explicit

Sample size alone is not enough — two hundred observations that say nothing are
not strong evidence of nothing — so a near-even split downgrades the grade
regardless of n:

| Grade | Rule |
|---|---|
| HIGH | n ≥ 100 |
| MEDIUM | 40 ≤ n < 100 |
| LOW | n < 40, **or** the decided split is within 7 points of even |

Every rule that fired is returned with the grade, so a reader can disagree with
the rule rather than only with the letter.

### It reuses everything that already existed

The same `MarketDataProvider` and the same TTL cache as every other screen, the
same `engine/indicators.py` for ATR, the same `analysis/report.py` run for the
supporting and opposing factors, and the same strategy registry as the backtest.
No new dependency, no new fetch, no second implementation of anything.

### It cannot be reached by a strategy that does not exist

Probability is measured *from* a strategy's signals. Without one there is no
event to condition on, so the endpoint says so rather than inventing a
conditioning variable of its own.

---

## Working with the data layer

```python
from data.providers import get_provider

provider = get_provider()                    # reads config.DEFAULT_PROVIDER

quote = provider.get_quote("RELIANCE")       # -> Quote, or raises a typed error
history = provider.get_history("TCS", interval="1d", period="1y")   # -> DataFrame
fundamentals = provider.get_fundamentals("INFY")                   # -> Fundamentals
context = provider.get_market_context()      # -> NIFTY + SENSEX
```

Every call either returns real data or raises one of
`NetworkUnavailable`, `InvalidSymbol`, `RateLimited`, `DataUnavailable`,
`OfflineMode` or `ProviderUnavailable`. Nothing else escapes — the application
cannot be taken down by a data source.

```python
from data.errors import ProviderError

try:
    quote = provider.get_quote("RELIANCE")
except ProviderError as exc:
    print(exc.kind)      # 'rate_limited'
    print(exc.message)   # human-readable, safe to show
    print(exc.hint)      # what to do next
```

### Caching

Automatic and TTL-based. Quotes 60s, intraday history 5min, daily history 1h,
fundamentals 24h, market context 5min. Adjustable in `config.py`.

An expired entry is **not** silently returned as live — a caller that accepts
stale data asks for it explicitly and the result arrives flagged:

```python
quote = provider.get_quote("RELIANCE")
quote.is_stale   # True if the underlying entry has passed its TTL
```

Offline mode is available and makes every network call fail loudly and cheaply:

```powershell
$env:NEXUS_OFFLINE = "1"
```

### Known data-source limitations

These are properties of yfinance, not of NEXUS, and are the reason the
abstraction exists:

| Limitation | Effect | Handling |
|---|---|---|
| No exchange holiday calendar | Session state is derived from the IST clock and weekday only, so it reports OPEN on a holiday between 09:15 and 15:30 | Documented; a paid feed replaces one function |
| Patchy fundamentals | ROE and cash-flow figures are absent for some large caps (RELIANCE: 80% coverage; TCS: 95%) | Reported as missing, never as zero |
| No ROCE | `info` carries no return-on-capital figure | Left missing; ROA is *not* substituted |
| Unit inconsistency | `dividendYield` is a percentage while `trailingAnnualDividendYield` in the same payload is a fraction | Unit stated per field, never guessed |
| Silent unknown symbols | yfinance logs a 404 and returns a stub dict rather than raising | Detected and reported as `DataUnavailable` |
| Delisted / renamed | e.g. `TATAMOTORS` no longer resolves upstream | Clear error suggesting a spelling check |
| ~2s first fetch | Then cached | First call per symbol is the slow one |

---

## Known issues

Tracked, not yet fixed. Listed so nothing is silently forgotten.

1. **`Trade.holding_bars` is wrong.** It hardcodes `return 1` with the comment
   *"overridden by engine"* — but `BacktestEngine` never overrides it. Any
   average-holding-period statistic derived from it would be false.

2. **The backtest engine is single-symbol.** `MAX_CONCURRENT_POSITIONS` is
   imported by `backtest.py` but never used; multi-symbol portfolio backtesting
   is not built.

3. **No exchange holiday calendar.** See the data-source table above.

4. **`git init` was never run.** `.gitignore` is written and tested (39 checks,
   including that no source file is accidentally excluded and that every file
   under `storage/` is), but **git is not installed on this machine**, so the
   repository was never created. Run `git init && git add -A` when git is
   available.

5. **The UI has never been looked at by a person.** A browser test found four
   real bugs that nine phases of automated checking missed — see *Browser-found
   bugs* above — and all four are now fixed and regression-tested. But no one has
   seen the screen. Every route has been verified to *render real content against
   the live server*, which says nothing about whether it is **legible**: whether
   the layout holds at your window size, whether the contrast works, whether a
   table is readable. **Please open `http://127.0.0.1:5000/` and look at it.**
   That is now the highest-value thing left to do.

6. **Intraday strategies have little history to test on.** Free intraday data
   goes back about 60 days, so Jobbing and Intraday backtests cover a short and
   unrepresentative window. The endpoint refuses outright when there are fewer
   bars than the strategy's own warm-up, but between "enough bars to run" and
   "enough bars to conclude anything" there is still a thin margin.

7. **The AI layer cannot verify claims, only figures.** A reply containing no
   numbers — "the trend has been intact for six months" — passes the filter
   whether or not it is true. The prompt, the disclaimer and the instruction to
   read the computed figures instead all mitigate this; none of them eliminate
   it. Stated plainly rather than implied away.

8. **A settings change needs a restart.** Inherent to capturing config values at
   import time, and stated on every settings response. It is the honest
   trade-off: the alternative — mutating config after import — would appear to
   work while changing nothing for most modules.

9. **No light theme.** `tokens.css` defines dark tokens only. Everything is
   token-driven so one would be additive, but it has not been built and the
   shell declares `data-theme="dark"` unconditionally.

10. **The probability engine can only condition on a strategy that fires.** Two of
    the five horizons currently return `insufficient data` on RELIANCE, because
    `swing_pullback` produced 0 signals over a year of daily bars and the
    positional rule produced 14. That is the correct answer, and it is the reason
    the baseline population exists. But it does mean the conditional figure is
    unavailable more often than not at the horizons a retail trader cares most
    about. Widening the conditioning event to more than one strategy per horizon
    is the obvious next step, and was not done here because it would mean
    re-implementing indicators per-bar — exactly the duplication this codebase
    avoids.

11. **The forward window is a stated choice, not a derived one.** `FORWARD_BARS`
    maps each horizon to a number of bars (swing → 5, positional → 21). Those are
    defensible readings of each horizon's own stated holding period, but they are
    choices, and a different choice would move every number on the screen. They
    live in one table so they can be argued with.

12. **Devanagari input is refused, not matched.** The voice tables are structured
    for Hindi and Hinglish — every phrase is data, so adding entries needs no
    logic change — but transliteration is not implemented, so Devanagari input is
    declined with a stated reason rather than guessed at. See *Voice* above.

13. **Speech recognition needs a network connection, and NEXUS does not.** The
    browser's recogniser sends audio to its own service; that is true of
    `webkitSpeechRecognition` itself and is not something NEXUS controls. Typing
    works offline, voice does not. The error state says so rather than
    presenting it as a fault.

14. **The verdict has no confidence interval.** A 20% favourable share on 115
    comparable bars is reported without a stated range, and a reader can reasonably
    ask how wide that share's own uncertainty is. Computing one properly needs a
    different estimator than the plain frequency used here, and adding one would
    have meant a second statistical claim alongside the first. The sample size and
    evidence grade are published instead, so the reader can weigh it themselves.

15. **The verdict cannot express "improving".** A stock whose adverse share fell
    from 70% to 60% between two runs gets the same word as one that has always
    been adverse. Direction of change is not modelled, because doing it well needs
    a history of verdicts, which this build does not store.

16. **There is no sector context, and the card says so on every result.** NEXUS
    has no sector module. The provider does not supply a sector field, and per-
    sector norms are deliberately not applied without one — a bank's leverage and
    an FMCG company's are not comparable. This is a real gap in the assessment,
    named rather than papered over, and it means every result here is
    single-stock plus index context only.

17. **A refused verdict publishes its count but not a percentage.** On
    `RELIANCE/swing` the card shows `INSUFFICIENT EVIDENCE`, `Probability:
    unavailable`, and "the rule fired on 0 measurable bars". It does not show a
    provisional figure, a range, or a "likely around" hint, even though that
    would be more engaging. Two of the five horizons refuse on most large caps,
    which is the feature working.

18. **The assessment is a reading of intraday/daily history, not a forecast.** It
    says which direction comparable past cases leaned at one moment. It does not
    model what happens next, and nothing on the card should be read as if it did.

19. **There is no paper trading, and the commands say so.** NEXUS holds no cash
    balance, records no fills and keeps no trade log, because it places no
    orders. `virtual balance`, `trade history`, `paper buy` and `paper sell` are
    parsed and then refused with the reason stated. Adding a real simulated
    account — a cash ledger, a fill price rule, a commission model, a trade log —
    is a feature of its own, not a routing detail, and it was not built here.

20. **Comparisons stop at six stocks, and the router will not rank.** Six is a
    memory budget, not a judgement. There is deliberately no combined score and no
    ordering of the rows: averaging several verdicts produces a number with no
    sample size attached, and ranking stocks by it would be exactly the claim
    this project refuses to make.

21. **The command router is table-driven, so its coverage is its tables.** A
    phrasing not in `VERBS` / `QUESTIONS` / `WATCHLIST` / `ACCOUNT` /
    `NAVIGATION` is not understood, and NEXUS says so and suggests what is. There
    is no fallback interpreter, so a novel phrasing is refused rather than
    half-guessed.

*Resolved in Phase 10:* **an unpriced bar reached every consumer.** The data
source intermittently returns a bar with all four prices missing and volume
present — observed live on RELIANCE for 2026-10-02. The provider's `dropna(how="all")`
kept it, because "all" of a row that still had a volume was not empty. The chart
silently dropped it (180 bars requested, 179 drawn) and the analysis and
probability paths were refusing to work on a history that was one row short for no
good reason. Cleaning it in `web/api.py::_drop_unpriced` was not enough — the
analysis paths read the frame directly. It is now dropped at the source in
`yfinance_provider.py`, precisely as `subset=["close"]`, so a bar with a price but
no volume is still kept. `web/api.py` keeps its guard as a backstop.

*Resolved in Phase 1:* the `data` package / `config.DATA_DIR` collision.
Runtime state now lives in `storage/`, leaving `data/` for code only.

*Resolved in Phase 3:* the Sharpe annualisation. Bar gaps were measured as a
median, which on intraday data lands between the in-session and overnight
spacings and overstated the scaling factor — a 5-minute backtest was reporting
a Sharpe of −96. Spacing is now classified into a known bar shape and annualised
from a real 6h15m session, and `metrics["sharpe_basis"]` records whether a
figure is intraday or daily so the two are not compared.

*Resolved in Phase 6:* **stop-loss and take-profit in the backtest engine**
(previous issue 2). Stops and targets are placed from the fill price, gaps fill
at the open in the unfavourable direction, a bar touching both resolves as the
loss, and re-entry is blocked on the bar a stop fired. `verdict()` now flags a
strategy that was stopped out on every trade.

*Resolved in Phase 6:* the frontend static check never drained its fetch
responses, leaking a socket per request until Node's HTTP parser tripped an
internal assertion and killed the run. It had been one asset below the
threshold, so adding a nav link exposed it.

*Resolved in Phase 7:* **no backtest interface** (previous issue 3). The
Backtest screen now runs a horizon's strategy against a buy-and-hold benchmark
through the same engine and costs, and leads with the verdict rather than the
return. It has no parameter sliders, deliberately — see the backtesting section
above.

*Resolved in Phase 7:* the backtest payload shipped three equity representations
whose lengths disagreed (a downsampled series, a benchmark series, and a
full-resolution timestamp list), so a chart trusting them would have paired the
wrong time with the wrong value. There is now one aligned array, which also cut
the payload by about 60%.

*Resolved in Phase 8:* **the AI layer broke an architectural boundary.** The
explanation module imported `urllib.request`, which the AST test correctly
rejected — `analysis/` may not reach the network. Rather than widen the
exception, the HTTP call moved to `data/ai_client.py` beside the price feed, so
the rule now names two legitimate I/O boundaries in `data/` instead of one, and
`analysis/` stayed pure.

*Resolved in Phase 9:* **`swing_pullback`'s zero trades was a real finding, not a
fault.** Over one year it signals zero times on every large cap checked; over two
years it signals 38 times on RELIANCE. Its entry needs a sustained uptrend, which
these names have not been in. The condition was left alone, and the backtest
screen now distinguishes *zero signals* from *signals that did not become trades*
— and stops telling the user to "check parameters", which is the first step
towards overfitting.

*Resolved in Phase 9:* **the auto-refresh floor was duplicated.** It was a
literal in both `watchlist.js` and `portfolio.js` — two copies of one constraint,
which is how a floor stops being a floor. It is now served from `/api/horizons`
out of the same config value the server enforces.

*Resolved in Phase 9:* **settings were silently unusable.** Three separate bugs,
each of which would have looked like "the setting just doesn't work": a UTF-8 BOM
from Notepad or PowerShell raised and discarded every override; the risk-per-trade
field was validated in percent against fraction bounds, so any real value was
rejected; and `True * 1` turned the offline flag into the integer `1`.

---

## Browser-found bugs

Found by rendering the interface, not by the offline suite. All four would have
shipped, and all four are the kind a static check cannot see.

**1. `esc` was not imported in three views.** `dashboard.js`, `markets.js` and
`analysis.js` called `esc(...)` assuming it was ambient. It is exported by
`charts.js` and imported by `ui.js` — the helper was right there, just not in
scope. All three threw `ReferenceError` on render; `analysis.js` alone covers six
sidebar routes. Fixed by importing the canonical export, matching what `ui.js`
already did.

**2. `statTile` was not imported in `setup.js`.** The same bug, in the same
class, added a phase later. The Trade Setup screen had never worked.

**3. `parseRoute` discarded user settings.** `setup.js` and `backtest.js` keep
capital and risk in module state, but `parseRoute` returned only the
route-derived keys, so assigning it to `current` wiped the rest.
`undefined / 100` became `NaN`, `NaN` was sent as `risk_pct`, and the server
rejected **every Trade Setup request** with *"risk_pct must be between 0 and
0.10"*. In `backtest.js` the same bug silently reset capital to the default with
no error at all, because a missing parameter is omitted rather than rejected.
Both now spread `current` first.

**4. The test harness was lying.** The DOM mock stubbed `setTimeout` to return
`0`. Node's own fetch does `setTimeout(...).unref()` when arming a request
timer, so every request rejected with `fastNowTimeout?.unref is not a function`,
every view rendered "Could not reach NEXUS", and the render check reported
**12 passing routes** — because "did not throw" and "produced HTML" are both
satisfied by an error panel. The stub now returns a handle with `unref`, and
`--live` asserts the server is reachable before trusting any route result.

The general lesson is recorded in `check_render.mjs`: *a view is supposed to
handle a failed request gracefully, so no-throw is not evidence it worked.* The
check asserts the absence of an error panel, and `live_view_dump.py` renders all
thirteen sidebar routes against a live server to confirm each drew content.

---

## Paper trading (virtual money)

A realistic trading simulator. **There is no broker, no Demat account and no
real money anywhere in it.** No deposits, no withdrawals, no payment path, and no
route to an exchange — `tests/test_paper.py` asserts that `paper/` imports no
network or broker client, defines no real-order class, and that no URL in the whole
route table looks like a broker or a money movement.

### The loop

```
₹1,00,000 virtual capital → analyse → read the verdict → PAPER BUY
   → position → real price moves → virtual P/L → PAPER SELL → trade history
```

### The account

Every new account starts at **₹1,00,000**. Tracked: starting capital, available
cash, invested value, portfolio value, realised P/L, unrealised P/L, total P/L,
total return %, open positions and completed trades.

The single invariant, asserted across eight different order shapes in
`test_paper.py`:

```
total_pnl == portfolio_value - starting_capital
```

Buy charges enter the cost basis, sell charges come out of the proceeds, and
slippage moves the fill away from the quote. Nothing is created, nothing is
destroyed. If that identity ever fails, virtual money has been conjured and every
other figure on the page is meaningless.

### What is real and what is modelled

| | |
|---|---|
| **Real** | The price. Fetched from the existing provider and labelled `LIVE`, `DELAYED`, `CACHED`, `MARKET CLOSED` or `DATA UNAVAILABLE`. A cached price is never shown as live. |
| **Real** | The arithmetic. Cash, weighted average entry, cost basis, realised and unrealised P/L, exactly. |
| **Modelled** | Transaction charges. Reused from `data/costs.py` — STT, brokerage (capped at ₹20 intraday), exchange charges, SEBI, stamp duty on the buy only, 18% GST on brokerage and statutory charges but not STT or stamp. Stated on every ticket. |
| **Modelled** | Slippage. An adverse-fill **assumption** of `cfg.SLIPPAGE_RATE` (0.1%) applied to the *price*: a buy fills above the quote, a sell below. Reported as a positive cost on both sides. |

Slippage is applied to the price and `calculate_costs` is called with
`slippage_rate=0.0`, so it is counted exactly once. Counted twice it would inflate
every loss and flatter every profit by the same amount — precisely the quiet bias a
simulator must not have.

A flat round trip at an unchanged price **always loses** exactly the charges plus
the slippage. That is asserted, not assumed.

### The confirmation gate

Nothing is filled without a click on `CONFIRM PAPER BUY` / `CONFIRM PAPER SELL`.

This matters most for **voice**. `Simulate a paper buy for TCS` opens the ticket
and stops. The executor has no code path that can call `api.paperOrder`; only the
confirm handler inside `components/order_ticket.js` can. A recogniser mishears
things, and routing speech to a dialog a person still has to click turns an
unavoidable speech error into a harmless one.

`tests/frontend/check_paper.mjs` and `verify_paper.mjs` both wrap `fetch` and
count `POST /api/paper/order` calls while driving every paper command — the count
must be zero.

### A missing figure is never a zero

A position whose price cannot be fetched reports `DATA UNAVAILABLE`, keeps its
basis, and **the account total is withheld** rather than computed from a partial
book. A portfolio that silently drops one holding looks smaller than it is, and a
return percentage derived from it would be quietly wrong.

### Endpoints

| Route | Purpose |
|---|---|
| `GET /api/paper` | The account. A GET, so reading it can never place an order. |
| `POST /api/paper/ticket` | Price an order **without placing it**. Writes nothing. |
| `POST /api/paper/order` | The only call that can change the account. Re-prices at the current price. |
| `GET /api/paper/history` | Every simulated fill, with the assumptions it used. |
| `POST /api/paper/reset` | Requires `{"confirm": true}`. The only thing that deletes anything. |

`/paper/ticket` and `/paper/order` share one `_paper_order()` helper, so the
number you confirmed and the number you were charged cannot differ.

### Commands and voice

All routed through the **existing** router — there is no second parser. The
`UNAVAILABLE` refusal table is now empty but kept, because it is still the right
place for a refusal.

> "Show my virtual balance." · "How much virtual cash do I have?" ·
> "Show my paper P&L." · "How many paper positions do I have?" ·
> "Show my paper trade history." · "Simulate a paper buy for TCS." ·
> "Simulate a paper sell for TCS."

Every spoken line uses **PAPER**, **VIRTUAL** or **SIMULATION**, and none claims an
order was placed.

### Where the code lives

```
paper/__init__.py     the boundary, stated in the docstring
paper/broker.py       SimulationBroker — the ONLY place a quote becomes a fill
ui/js/components/order_ticket.js   the ticket and the confirmation gate
ui/js/views/paper.js               the virtual account
tests/test_paper.py                265 checks
tests/frontend/check_paper.mjs     111 checks
tests/frontend/verify_paper.mjs     58 checks against a live server
```

### Limitations

- Slippage and charges are a **model**. They are not a broker's quote, and real
  fills on liquid NSE names are often tighter and sometimes far worse.
- `INTRADAY` positions are not force-squared at the end of a session. A real
  intraday product is squared automatically; here a position stays open until sold.
- Orders are filled at the reference price plus slippage. There is no order-book
  simulation, no partial fill and no rejection-for-liquidity.
- The charge schedule is fixed. Real brokerage caps and plans vary by broker.
- Nothing here is advice, and a simulation cannot guarantee an outcome.

---

## Legal and data-source note

NEXUS connects only to sources that are legal and reliable for the user in
their jurisdiction. Exchange APIs are **not** assumed to be free or public.
The `MarketDataProvider` abstraction exists precisely so that a different
source — a broker feed, a paid vendor, a licensed terminal — can be swapped in
later without touching the analysis engine.

`yfinance` is a pragmatic starting point, not a guaranteed long-term answer.
It is unofficial, it is occasionally rate-limited, and it returns incomplete
fundamental data for many Indian tickers. Treat it as a scaffold.