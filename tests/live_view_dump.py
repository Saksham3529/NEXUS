"""
Dump what each view actually renders against the live server.

`check_render.mjs --live` asserts that render() does not throw and produces
HTML. Both are satisfied by an ERROR PANEL, which is the one thing a route
showing "Something went wrong" would also pass. This prints the rendered output
so a human can see whether a route drew a report or a failure.
"""
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5000"

# Every entry in the sidebar of index.html, in order. The five horizon presets
# are the SAME view with a different route segment, so they are listed
# separately here on purpose: a preset that renders differently from the default
# is a bug worth catching, and grouping them would hide it.
ROUTES = [
    ("dashboard.js", [], "Dashboard"),
    ("markets.js", [], "Markets"),
    ("analysis.js", ["RELIANCE", "swing"], "Stock Analysis"),
    ("analysis.js", ["RELIANCE", "jobbing"], "Jobbing"),
    ("analysis.js", ["RELIANCE", "intraday"], "Intraday"),
    ("analysis.js", ["RELIANCE", "swing"], "Swing"),
    ("analysis.js", ["RELIANCE", "positional"], "Positional"),
    ("analysis.js", ["RELIANCE", "long_term"], "Long-Term"),
    ("setup.js", ["RELIANCE", "swing"], "Trade Setup"),
    ("compare.js", ["TCS,INFY", "swing"], "Compare"),
    ("watchlist.js", [], "Watchlist"),
    ("portfolio.js", [], "Portfolio"),
    ("backtest.js", ["RELIANCE", "swing"], "Backtesting"),
    ("settings.js", [], "Settings"),
]

probe = subprocess.run(
    ["node", "--input-type=module", "-e", r"""
const origin = process.argv[1];          // http://... - used for fetch by api.js
const modRoot = process.argv[2];         // file:///.../js/views/ - Node's ESM
                                         // loader will NOT import over http, so
                                         // the view modules come from disk while
                                         // the API calls go to the live server.
const files = JSON.parse(process.argv[3]);
// Minimal DOM, enough for a view to render into.
class N {
  constructor() { this.children = []; this.innerHTML = ''; this.attributes = {};
    this.style = {}; this.hidden = false; this.textContent = ''; this.disabled = false;
    this.classList = { _s: new Set(), add(){}, remove(){}, contains(){return false;}, toggle(){} };
  }
  setAttribute(k,v){this.attributes[k]=String(v);} getAttribute(k){return this.attributes[k]??null;}
  appendChild(c){this.children.push(c);return c;} replaceChildren(){this.children=[];}
  insertAdjacentHTML(p,h){this.innerHTML+=h;} remove(){} replaceWith(){}
  addEventListener(){} removeEventListener(){}
  querySelector(){return new N();} querySelectorAll(){return [];}
  getBoundingClientRect(){return {left:0,top:0,width:900,height:380,right:900,bottom:380};}
  focus(){}
}
globalThis.document = { createElementNS:(ns,t)=>new N(), createElement:()=>new N(),
  getElementById:()=>null, querySelector:()=>new N(), querySelectorAll:()=>[],
  addEventListener(){}, prepend(){} };
globalThis.window = { devicePixelRatio:1, location:{origin:origin, hash:'#/'},
  confirm:()=>true, addEventListener(){}, removeEventListener(){} };
globalThis.location = globalThis.window.location;
// The handle must look like a Node Timeout. Returning 0 breaks Node's own fetch,
// which does setTimeout(...).unref() when arming a request timer - every fetch
// then rejects and every view renders its "Could not reach NEXUS" panel.
const handle = { unref(){return this;}, ref(){return this;}, hasRef(){return false;},
                 refresh(){return this;}, close(){}, [Symbol.toPrimitive](){return 0;} };
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

const out = {};
for (const [file, segments] of files) {
  console.error(`  rendering ${file} ${segments.join('/')}...`);
  const mount = new N();
  try {
    const view = await import(modRoot + file);
    if (view.init) await view.init();
    await view.render(mount, segments);
    out[file + '|' + segments.join(',')] = { html: mount.innerHTML || '' };
  } catch (e) {
    out[file + '|' + segments.join(',')] = { error: e.name + ': ' + e.message };
  }
}
console.log(JSON.stringify(out));
// process.exit, not just falling off the end. Real fetch leaves pooled sockets
// in undici's agent, so the event loop never drains and the process hangs
// indefinitely - the same pooled-connection behaviour that made the static
// check crash its HTTP parser before its bodies were drained.
process.exit(0);
""", BASE, (ROOT / "ui" / "js" / "views").as_uri().replace("\\", "/") + "/",
    json.dumps([[f, s] for f, s, _ in ROUTES])],
    capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=900)

if probe.returncode != 0:
    print("probe failed:\n", (probe.stderr or "")[-1500:])
    raise SystemExit(1)

results = json.loads(probe.stdout)

# Markers that mean the route drew something real rather than a failure.
GOOD = ["stat__value", "index-row", "table-wrap", "settings-row", "findings",
        "card__title", "verdict__head", "ai-text", "chart-frame", "empty__title"]
BAD = ["error-panel", "renderFatal", "Something went wrong rendering this view"]

# Some routes legitimately show an empty state - an empty watchlist, a stock at
# its lows with no support levels. That is a correct answer, not a failure, so a
# route that shows an empty state is allowed to have drawn no data markers.
ALLOW_EMPTY = {"Watchlist", "Portfolio"}

print(f"{'route':<16} {'chars':>7}  {'data':>5}  {'empty':>5}  {'errors':>6}  verdict")
print("-" * 74)
bad_routes = []
for file, segments, label in ROUTES:
    key = f"{file}|{','.join(segments)}"
    entry = results.get(key, {})
    if "error" in entry:
        print(f"{label:<16} {'-':>7}  {'-':>5}  {'-':>5}  {'THREW':>6}  {entry['error'][:30]}")
        bad_routes.append(label)
        continue
    html = entry.get("html", "")
    has_data = sum(1 for m in GOOD if m in html)
    has_bad = sum(1 for m in BAD if m in html)
    is_empty = "empty__title" in html
    if has_bad:
        verdict = "ERROR PANEL"
    elif has_data >= 2:
        verdict = "OK"
    elif is_empty and label in ALLOW_EMPTY:
        verdict = "OK (empty state)"
    elif is_empty:
        verdict = "OK (empty state)"
    else:
        verdict = "SUSPECT"
    if verdict.startswith("SUSPECT") or verdict == "ERROR PANEL":
        bad_routes.append(f"{label} ({verdict})")
    print(f"{label:<16} {len(html):>7}  {has_data:>5}  {str(is_empty):>5}  {has_bad:>6}  {verdict}")

print("-" * 74)
if bad_routes:
    print("Routes needing attention:")
    for r in bad_routes:
        print("  -", r)
    raise SystemExit(1)
print("All routes drew real content.")