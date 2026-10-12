"""
RISK PER TRADE - THE FRACTION CONTRACT
======================================
`risk_pct` means one thing everywhere: a FRACTION of capital, where 0.02 is two
percent. The horizons, `config.RISK_PER_TRADE_PCT`, the `risk_pct` query
parameter and the position-sizing arithmetic all agree.

This file exists because that agreement did not exist. There were three
representations at once - a percent field divided by 100 on the way to the API,
a settings entry shown as a percent and scaled by 0.01, and the API's own
fraction - and nothing checked that they were the same number.

Two failures came out of that, and both are tested here:

  * `setup.js` divided the typed value by 100, so a typed 0.02 reached the server
    as 0.0002. Two hundred times smaller than intended.
  * `parseRoute` dropped `riskPct`, making it `undefined`; `undefined / 100` is
    NaN; `float("NaN")` SUCCEEDS in Python and then fails the range check, so the
    server answered "must be between 0 and 0.10" for a value that was not a
    number at all.

The checks below read the value straight out of the rendered form and drive the
real `api.js`, so they exercise the conversion rather than restating it.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if _ROOT not in sys.path:
    sys.path.insert(0, str(_ROOT))

import config as cfg  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}" + (f"  -> {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}  -> {detail}")


# ===========================================================================
# 1. The unit, declared once
# ===========================================================================
print("\n-- the unit --")

spec = cfg.SETTINGS_SPEC["risk_per_trade"]
check("the setting is named risk_per_trade, with no '_percent'",
      "percent" not in "risk_per_trade")
check("it writes RISK_PER_TRADE_PCT", spec["target"] == "RISK_PER_TRADE_PCT",
      spec["target"])
check("its default is a fraction: 0.02 means 2%",
      spec["default"] == 0.02, str(spec["default"]))
check("it has no scale factor, so stored equals configured",
      spec["scale"] == 1)
check("its bounds are 0.001 to 0.10", (spec["min"], spec["max"]) == (0.001, 0.10),
      f"{spec['min']}..{spec['max']}")
check("the help text says 0.02 means 2%", "0.02 means 2%" in spec["help"])
check("config.RISK_PER_TRADE_PCT is itself a fraction",
      0 < cfg.RISK_PER_TRADE_PCT <= 0.10, str(cfg.RISK_PER_TRADE_PCT))

# Every horizon must use the same unit, or "fraction" means nothing.
from analysis import horizons as hz  # noqa: E402
bad = [k for k in hz.available_horizons()
       if not (0 < hz.get_horizon(k).risk_per_trade_pct <= 0.10)]
check("every horizon's risk_per_trade_pct is a fraction in range", not bad, str(bad))


# ===========================================================================
# 2. The frontend does not transform the value
# ===========================================================================
print("\n-- the frontend sends what was typed --")

setup_src = (_ROOT / "ui" / "js" / "views" / "setup.js").read_text(encoding="utf-8")
settings_src = (_ROOT / "ui" / "js" / "views" / "settings.js").read_text(encoding="utf-8")

check("setup.js does not divide the risk value by 100",
      not re.search(r"riskPct\s*/\s*100", setup_src), "no /100 on riskPct")
check("setup.js sends current.riskPct unchanged",
      re.search(r"current\.account,\s*current\.riskPct,", setup_src) is not None)
check("setup.js does not multiply the risk value",
      not re.search(r"riskPct\s*\*", setup_src), "no *100 on riskPct")
check("the field's max matches the server's limit of 0.10",
      'max="0.10"' in setup_src, 'min="0.001" max="0.10"')
check("the field no longer claims to be a percentage",
      "Risk per trade (%)" not in setup_src, "label says 'Risk per trade'")
check("the note explains the unit",
      "0.02 means 2%" in setup_src)
check("the client-side bound matches the server's",
      re.search(r"risk\s*>\s*0\s*&&\s*risk\s*<=\s*0\.10", setup_src) is not None)
check("settings.js has no percent-specific risk handling",
      "risk_per_trade_percent" not in settings_src)

# The default the form opens with must itself be valid, or the first request a
# user ever makes fails.
default = re.search(r"DEFAULTS = \{[^}]*riskPct:\s*([0-9.]+)", setup_src)
check("the form's default risk is parseable", default is not None)
if default:
    value = float(default.group(1))
    check("the form's default is a valid fraction",
          0 < value <= 0.10, f"{value} (2% of capital is 0.02)")


# ===========================================================================
# 3. End to end: a typed value must arrive at the API unchanged
# ===========================================================================
print("\n-- typed value reaches the API unchanged --")

VIEWS = (_ROOT / "ui" / "js" / "views").as_uri().replace("\\", "/") + "/"

# Renders the real view with the real api.js, captures the query string it
# builds, and does NOT call the server - so this asserts the contract itself
# rather than the server's answer to it.
DRIVER = r"""
const [modRoot, typed] = process.argv.slice(1);

class N {
  constructor() {
    this.children = []; this.innerHTML = ''; this.attributes = {}; this.style = {};
    this.hidden = false; this.textContent = ''; this.disabled = false; this.value = '';
    this.listeners = {};
    this.classList = { _s: new Set(), add(){}, remove(){}, contains(){return false;}, toggle(){} };
  }
  setAttribute(k,v){this.attributes[k]=String(v);} getAttribute(k){return this.attributes[k]??null;}
  appendChild(c){this.children.push(c);return c;} replaceChildren(){this.children=[];}
  insertAdjacentHTML(p,h){this.innerHTML+=h;} remove(){} replaceWith(){}
  // Handlers are stored so the harness can fire the click the way a user would.
  addEventListener(t,f){ (this.listeners[t] ||= []).push(f); }
  removeEventListener(){}
  querySelector(sel){ return REG[sel] ?? null; } querySelectorAll(){ return []; }
  getBoundingClientRect(){return {left:0,top:0,width:900,height:380,right:900,bottom:380};}
  focus(){}
}
const REG = {};
const HASH = [];
// The shell listens for hashchange and re-renders. In a browser, clicking
// "Build setup" sets location.hash, which fires this, which re-renders and
// issues the request. Without wiring it up the harness would capture only the
// initial load and every assertion here would be meaningless.
globalThis.addEventListener = (t, f) => { if (t === 'hashchange') HASH.push(f); };
globalThis.document = { createElementNS:(ns,t)=>new N(), createElement:()=>new N(),
  getElementById:()=>null, querySelector:(s)=>REG[s] ?? null, querySelectorAll:()=>[],
  addEventListener(){}, prepend(){} };
globalThis.window = { devicePixelRatio:1, location:{origin:'http://127.0.0.1:1', hash:'#/setup/X/swing'},
  confirm:()=>true, addEventListener:(t,f)=>{ if (t === 'hashchange') HASH.push(f); },
  removeEventListener(){} };
globalThis.location = globalThis.window.location;
// Every selector resolves to a memoised node, so addEventListener registrations
// made by the view survive and can be fired.
const nodeFor = (sel) => (REG[sel] ??= new N());
const origQuery = null;
globalThis.__nodeFor = nodeFor;
const handle = { unref(){return this;}, ref(){return this;}, hasRef(){return false;},
                 refresh(){return this;}, close(){}, [Symbol.toPrimitive](){return 0;} };
globalThis.setInterval = () => handle; globalThis.clearInterval = () => {};
globalThis.setTimeout = () => handle; globalThis.clearTimeout = () => {};

const seen = [];
globalThis.fetch = async (url) => {
  const u = String(url);
  if (u.includes('/api/setup')) { seen.push(u); return { ok:true, status:200, json: async () => ({ ok:true, available:true, direction:'bullish', entry:null, stop:null, targets:[], position_sizing:{available:false}, validity:[], invalidation:[], warnings:[], notes:[], quality:{}, disclaimer:'d' }) }; }
  if (u.includes('/api/horizons')) return { ok:true, status:200, json: async () => ({ ok:true, horizons:[
    { key:'swing', name:'Swing', description:'d', interval:'1d', holding_period:'days' }] }) };
  return { ok:true, status:200, json: async () => ({ ok:true }) };
};

const view = await import(modRoot + 'setup.js');
if (view.init) await view.init();
const mount = new N();
// querySelector on the mount must hand back the same nodes the toolbar wired.
mount.querySelector = (sel) => nodeFor(sel);
await view.render(mount, ['RELIANCE', 'swing']);

// What the user does: fill the fields, press the button.
nodeFor('#symbol-input').value = 'RELIANCE';
nodeFor('#account-input').value = '100000';
nodeFor('#risk-input').value = typed;
seen.length = 0;
for (const f of (nodeFor('[data-action="analyse"]').listeners.click || [])) f();
// navigate() set the hash; the shell would now re-render and re-request.
for (const f of HASH) await f(mount, ['RELIANCE', 'swing']);
await view.render(mount, ['RELIANCE', 'swing']);

const url = seen[seen.length - 1] ?? '';
const m = /risk_pct=([^&]*)/.exec(url);
console.log(JSON.stringify({ typed, sent: m ? m[1] : null, url }));
process.exit(0);
"""


def sent_risk_pct(typed: str):
    result = subprocess.run(
        ["node", "--input-type=module", "-e", DRIVER, VIEWS, typed],
        capture_output=True, text=True, encoding="utf-8", cwd=str(_ROOT), timeout=120,
    )
    if result.returncode != 0:
        return None, (result.stderr or "")[-300:]
    line = [l for l in (result.stdout or "").splitlines() if l.strip().startswith("{")]
    if not line:
        return None, "no output"
    payload = json.loads(line[-1])
    return payload["sent"], payload.get("url", "")


for typed, expected in [("0.02", "0.02"), ("0.05", "0.05"),
                        ("0.10", "0.1"), ("0.0025", "0.0025")]:
    sent, url = sent_risk_pct(typed)
    check(f"a typed {typed} is sent as {expected}",
          sent is not None and abs(float(sent) - float(expected)) < 1e-12,
          f"sent risk_pct={sent}" if sent else (url or "no request"))

# The exact values the task calls for.
sent, _ = sent_risk_pct("0.02")
check("a typed 0.02 is NOT scaled down to 0.0002",
      sent is not None and abs(float(sent) - 0.0002) > 1e-9,
      f"sent {sent}")


# ===========================================================================
# 4. The API accepts and rejects the right values
# ===========================================================================
print("\n-- the API contract --")

from web.app import create_app  # noqa: E402

client = create_app().test_client()

for good in ("0.001", "0.02", "0.05", "0.1", "0.10"):
    response = client.get(f"/api/setup?symbol=RELIANCE&horizon=swing&risk_pct={good}")
    check(f"risk_pct={good} is accepted", response.status_code == 200,
          f"HTTP {response.status_code}"
          + ("" if response.status_code == 200
             else f" {response.get_json().get('message','')}"))

for bad in ("0.11", "0.2", "1", "2", "10", "0"):
    response = client.get(f"/api/setup?symbol=RELIANCE&horizon=swing&risk_pct={bad}")
    body = response.get_json()
    check(f"risk_pct={bad} is rejected", response.status_code == 400,
          f"HTTP {response.status_code}")
    check(f"...with the range message", "between 0 and 0.10" in body.get("message", ""),
          body.get("message", "")[:48])

# The 0-0.10 limit itself must survive this change.
check("the 0.10 ceiling is still enforced",
      client.get("/api/setup?symbol=RELIANCE&horizon=swing&risk_pct=0.100001")
      .status_code == 400)
check("and 0.10 exactly is still accepted",
      client.get("/api/setup?symbol=RELIANCE&horizon=swing&risk_pct=0.10")
      .status_code == 200)

# The stored risk figure must actually drive the position size.
for good, expect_budget in (("0.01", 1000.0), ("0.02", 2000.0), ("0.10", 10000.0)):
    body = client.get(
        f"/api/setup?symbol=RELIANCE&horizon=swing&risk_pct={good}").get_json()
    sizing = body.get("position_sizing", {})
    if sizing.get("available"):
        check(f"risk_pct={good} sizes a budget of {expect_budget:,.0f}",
              abs(sizing["risk_budget"] - expect_budget) < 0.01,
              f"Rs {sizing['risk_budget']:,.2f}")
    else:
        check(f"risk_pct={good} produces a usable budget", False,
              sizing.get("reason", "")[:60])


# ===========================================================================
# 5. NaN must be named for what it is
# ===========================================================================
print("\n-- NaN is not a range error --")

response = client.get("/api/setup?symbol=RELIANCE&horizon=swing&risk_pct=NaN")
body = response.get_json()
check("risk_pct=NaN is rejected", response.status_code == 400, str(response.status_code))
check("...and NOT reported as a range problem",
      "between 0 and 0.10" not in body.get("message", ""),
      body.get("message", "")[:56])
check("...it is called non-finite", "finite" in body.get("message", "").lower(),
      body.get("message", "")[:56])
check("...and the hint explains the real cause",
      "missing" in body.get("hint", "").lower() or "omit" in body.get("hint", "").lower(),
      body.get("hint", "")[:56])

for weird in ("inf", "-inf", "Infinity", "nan"):
    response = client.get(f"/api/setup?symbol=RELIANCE&horizon=swing&risk_pct={weird}")
    check(f"risk_pct={weird} is rejected as non-finite",
          response.status_code == 400
          and "finite" in response.get_json().get("message", "").lower(),
          response.get_json().get("message", "")[:40])

# A genuinely unparseable value still gets the number message.
response = client.get("/api/setup?symbol=RELIANCE&horizon=swing&risk_pct=abc")
check("risk_pct=abc says 'must be a number'",
      response.status_code == 400
      and "must be a number" in response.get_json().get("message", ""),
      response.get_json().get("message", "")[:48])

# Omitting the parameter entirely must still work, and use the horizon default.
response = client.get("/api/setup?symbol=RELIANCE&horizon=swing")
check("omitting risk_pct uses the horizon's own default", response.status_code == 200,
      f"HTTP {response.status_code}")


# ===========================================================================
# 6. The settings migration
# ===========================================================================
print("\n-- settings migration --")

check("the retired key is declared for migration",
      "risk_per_trade_percent" in cfg._MIGRATED_SETTINGS)
target, multiplier = cfg._MIGRATED_SETTINGS["risk_per_trade_percent"]
check("...and it migrates to the CONFIG VARIABLE, not the setting name",
      target == "RISK_PER_TRADE_PCT", target)
check("...which exists", hasattr(cfg, target))
check("...scaled from percent to fraction", multiplier == 0.01)

file = Path(cfg.SETTINGS_FILE)
existed = file.exists()
previous = file.read_text(encoding="utf-8-sig") if existed else None
try:
    file.write_text(json.dumps({"risk_per_trade_percent": 2.5}), encoding="utf-8")
    overrides, problems = cfg._load_settings_overrides()
    check("an old percent value is migrated to a fraction",
          abs(overrides.get("RISK_PER_TRADE_PCT", 0) - 0.025) < 1e-12,
          f"{overrides.get('RISK_PER_TRADE_PCT')}")
    check("...and the user is told it happened",
          any("no longer a setting" in p for p in problems), str(problems)[:70])

    file.write_text(json.dumps({"risk_per_trade": 0.05}), encoding="utf-8")
    overrides, problems = cfg._load_settings_overrides()
    check("the new key is read directly",
          abs(overrides.get("RISK_PER_TRADE_PCT", 0) - 0.05) < 1e-12,
          f"{overrides.get('RISK_PER_TRADE_PCT')}")
    check("...with no complaint", not problems, str(problems)[:60])
finally:
    if existed and previous is not None:
        file.write_text(previous, encoding="utf-8")
    elif not existed and file.exists():
        file.unlink()

print(f"\n{'=' * 62}\n  {PASS} passed, {FAIL} failed\n{'=' * 62}")
sys.exit(1 if FAIL else 0)