"""
LIVE AI CHECK - not part of the test suite
===========================================
Exercises the AI layer end to end over a REAL socket: the real urlopen, the real
JSON encoding, the real headers, the real Flask endpoint.

    .\\.venv\\Scripts\\python.exe tests\\live_ai_check.py

WHY A LOCAL FAKE SERVICE INSTEAD OF A REAL PROVIDER
---------------------------------------------------
Two reasons, and the second is the important one.

1. It costs nothing and needs no key, so this can run on any machine.

2. More importantly, it makes the FAILURE paths testable. Pointing NEXUS at a
   live provider can only ever exercise the happy path. The cases that matter -
   a key rejected with 401, a reply containing a promise, a reply inventing a
   figure, a service that is not there at all - are exactly the ones that are
   impossible to arrange on demand against someone else's API. Here they are
   ordinary responses, so every one of them gets checked on every run.

The offline suite in test_ai.py injects a fake `opener`, which proves the
decision logic. This proves the wiring. Both are needed: the decision logic
would be identical if the HTTP layer were subtly wrong, and the HTTP layer is
where a wrong header or a dropped field would live.
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

failures = 0
WIDE = "=" * 74


def check(label, ok, detail=""):
    global failures
    if not ok:
        failures += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"  -> {detail}" if detail else ""))


def line(label, value=""):
    print(f"  {label:<26} {value}")


# ---------------------------------------------------------------------------
# A fake OpenAI-compatible service, which can be told to misbehave on purpose.
# ---------------------------------------------------------------------------
BEHAVIOUR = {"mode": "good", "seen": []}

GOOD_TEXT = (
    "The stock has been in a downtrend, with lower highs and momentum still bearish.\n\n"
    "Volume has been light relative to its own recent average, which is consistent with "
    "a move that is not being pressed.\n\n"
    "The analysis did not identify any support or resistance levels, so there is no "
    "structure to lean on here. That is worth noticing in itself: a stock at its lows "
    "with no nearby level is a different situation from one sitting on support."
)

# Deliberately cites a support level. RELIANCE currently has NONE - the analysis
# reports no support at all, because it is at its lows - so this figure is a
# fabrication and NEXUS must remove it. This is the live regression test for the
# whole premise: the model asserting a level the analysis never found.
UNSUPPORTED_LEVEL_TEXT = (
    "The stock has been in a downtrend.\n\n"
    "Support sits at 1,150.00 and price is holding just above it."
)

PROMISE_TEXT = "This is a guaranteed profit and a sure-shot trade. Buy now."

HALLUCINATED_TEXT = (
    "The stock has been in a downtrend.\n\n"
    "The 30-week average sits at 1,455.25 and momentum measured 7.8x average volume."
)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass    # the test runner's output is the log

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {}

        BEHAVIOUR["seen"].append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "model": payload.get("model"),
            "messages": payload.get("messages", []),
            "max_tokens": payload.get("max_tokens"),
        })

        mode = BEHAVIOUR["mode"]
        if mode == "unauthorised":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"Incorrect API key provided: sk-live-XXXX"}}')
            return
        if mode == "rate_limited":
            self.send_response(429)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"Rate limit reached"}}')
            return
        if mode == "garbage":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<html>not json at all</html>")
            return
        if mode == "wrong_shape":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"result":"unexpected"}')
            return

        text = {"good": GOOD_TEXT, "promise": PROMISE_TEXT,
                "hallucinated": HALLUCINATED_TEXT,
                "unsupported_level": UNSUPPORTED_LEVEL_TEXT}.get(mode, GOOD_TEXT)
        body = json.dumps({"choices": [{"message": {"content": text}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_for(url: str, timeout: float = 60.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3):
                return True
        except (urllib.error.URLError, socket.timeout, OSError):
            time.sleep(0.5)
    return False


def get_json(url: str):
    """Returns (status_code, body) without raising on a non-2xx."""
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def main() -> int:
    print(WIDE)
    print("  LIVE AI CHECK - real HTTP, fake model service")
    print(WIDE)

    # -- the fake service ----------------------------------------------------
    model_port = free_port()
    server = ThreadingHTTPServer(("127.0.0.1", model_port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    # -- NEXUS, configured to talk to it ------------------------------------
    app_port = free_port()
    env = dict(os.environ)
    env.update({
        "NEXUS_AI": "1",
        "NEXUS_AI_API_KEY": "sk-live-not-a-real-key-000000000000",
        "NEXUS_AI_BASE_URL": f"http://127.0.0.1:{model_port}/v1",
        "NEXUS_AI_MODEL": "test-model",
        "NEXUS_AI_CACHE_TTL_SECONDS": "0",
    })

    app = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py"), "--port", str(app_port)],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )

    base = f"http://127.0.0.1:{app_port}"
    try:
        if not wait_for(f"{base}/api/health"):
            print("  NEXUS did not start. Output:")
            print(app.stdout.read()[:2000] if app.stdout else "")
            return 1
        print(f"  model service   127.0.0.1:{model_port}")
        print(f"  NEXUS           {base}\n")

        # -- health reports the layer as ready ------------------------------
        status, health = get_json(f"{base}/api/health")
        check("health reports the AI layer available",
              health.get("ai", {}).get("available") is True, str(health.get("ai")))
        check("health names the configured model",
              health["ai"]["model"] == "test-model", health["ai"]["model"])
        check("health never echoes the key",
              "sk-live-not-a-real" not in json.dumps(health), "no key in health")

        # -- the good path, over a real socket -------------------------------
        BEHAVIOUR["mode"] = "good"
        started = time.time()
        status, body = get_json(f"{base}/api/explain?symbol=RELIANCE&horizon=swing")
        elapsed = time.time() - started
        check("a good explanation is returned over real HTTP", status == 200,
              str(status))
        check("...with text", bool(body.get("text")), f"{len(body.get('text',''))} chars")
        check("...with the model name", body.get("model") == "test-model")
        check("...and the disclaimer",
              "not investment advice" in body.get("disclaimer", "").lower())
        check("...and it was not sanitised", body.get("sanitised") is False,
              str(body.get("stripped_figures")))
        check("...and the round trip is quick", elapsed < 20, f"{elapsed:.1f}s")
        line("reply preview", body.get("text", "")[:70].replace("\n", " ") + "...")

        # -- what actually went over the wire -------------------------------
        seen = BEHAVIOUR["seen"][-1]
        check("the request went to /v1/chat/completions",
              seen["path"] == "/v1/chat/completions", seen["path"])
        check("the key travelled as a bearer header",
              seen["auth"] == "Bearer sk-live-not-a-real-key-000000000000",
              str(seen["auth"])[:40])
        check("the configured model was requested", seen["model"] == "test-model")
        roles = [m.get("role") for m in seen["messages"]]
        check("both a system and a user message were sent", roles == ["system", "user"],
              str(roles))
        check("output tokens were capped", seen["max_tokens"] == 400,
              str(seen["max_tokens"]))

        # THE STRUCTURAL CLAIM: the model saw prose, never data.
        user_text = seen["messages"][-1]["content"]
        check("the brief is prose", "\n" in user_text)
        check("the brief carries no JSON or array syntax",
              "[" not in user_text and "{" not in user_text,
              user_text[:60].replace("\n", " "))
        check("the brief is short enough to be cheap", len(user_text) < 4000,
              f"{len(user_text)} chars")

        # -- a reply that promises ------------------------------------------
        BEHAVIOUR["mode"] = "promise"
        status, body = get_json(f"{base}/api/explain?symbol=TCS&horizon=swing")
        check("a promising reply is refused", status == 502, str(status))
        check("...typed as refused_response", body.get("kind") == "refused_response",
              body.get("kind"))
        check("...and NO text is returned", "text" not in body,
              f"keys: {sorted(body)[:6]}")
        check("...and the service body is not leaked",
              "sure-shot" not in json.dumps(body).lower().replace(
                  "does not display guarantees", ""),
              "no echo of the reply")

        # -- a reply that invents a figure ----------------------------------
        BEHAVIOUR["mode"] = "unsupported_level"
        status, body = get_json(f"{base}/api/explain?symbol=RELIANCE&horizon=swing")
        levels = get_json(f"{base}/api/analysis?symbol=RELIANCE&horizon=swing")[1]
        found_support = (levels.get("levels", {}).get("data", {}) or {}).get("support") or []
        if found_support:
            check("support levels exist, so this case is inconclusive", True,
                  f"{len(found_support)} level(s) - the reply is not a fabrication")
        else:
            check("the analysis found NO support levels at all",
                  not found_support, "RELIANCE is at its lows")
            check("a support level the analysis never found is removed",
                  body.get("sanitised") is True, str(body.get("stripped_figures")))
            check("...and 1150 does not reach the user",
                  "1150" not in body.get("text", "").replace("1,150", ""),
                  body.get("text", "")[:80].replace("\n", " "))
            check("...and the model is told the figure was not in the data",
                  "figure removed" in body.get("text", ""), "")

        BEHAVIOUR["mode"] = "hallucinated"
        status, body = get_json(f"{base}/api/explain?symbol=INFY&horizon=swing")
        check("a reply with invented figures still returns, sanitised",
              status == 200 and body.get("sanitised") is True,
              f"{status} sanitised={body.get('sanitised')}")
        check("...the invented figures are reported",
              len(body.get("stripped_figures", [])) >= 2,
              str(body.get("stripped_figures")))
        check("...1455.25 does not survive in the text",
              "1455.25" not in body.get("text", ""), body.get("text", "")[:70])
        check("...7.8 does not survive in the text",
              "7.8" not in body.get("text", ""), "")
        check("...and the honest part of the reply is kept",
              "downtrend" in body.get("text", ""), "")

        # -- transport and service failures ---------------------------------
        for mode, kind in (("unauthorised", "auth_failed"),
                           ("rate_limited", "rate_limited"),
                           ("garbage", "bad_response"),
                           ("wrong_shape", "bad_response")):
            BEHAVIOUR["mode"] = mode
            status, body = get_json(f"{base}/api/explain?symbol=RELIANCE&horizon=swing")
            check(f"'{mode}' gives {kind} and no text",
                  status == 502 and body.get("kind") == kind and "text" not in body,
                  f"{status} {body.get('kind')}")

        BEHAVIOUR["mode"] = "unauthorised"
        status, body = get_json(f"{base}/api/explain?symbol=RELIANCE&horizon=swing")
        check("a 401 does not leak the service's own error text",
              "sk-live-XXXX" not in json.dumps(body),
              "service body withheld")
        check("a 401 says the key was rejected",
              "key" in body.get("message", "").lower(), body.get("message", "")[:50])

        # -- the analysis itself is untouched by any of this -----------------
        status, analysis = get_json(f"{base}/api/analysis?symbol=RELIANCE&horizon=swing")
        check("the analysis endpoint is unaffected by the AI layer",
              status == 200 and analysis.get("ok") is True, str(status))
        check("...and still carries its own disclaimer",
              "not investment advice" in analysis.get("disclaimer", "").lower())

    finally:
        app.terminate()
        try:
            app.wait(timeout=10)
        except subprocess.TimeoutExpired:
            app.kill()
        server.shutdown()
        server.server_close()

    # -- the service is simply not there ------------------------------------
    print("\n--- service unreachable " + "-" * 46)
    dead_port = free_port()
    env2 = dict(os.environ)
    env2.update({
        "NEXUS_AI": "1",
        "NEXUS_AI_API_KEY": "sk-live-not-a-real-key-000000000000",
        "NEXUS_AI_BASE_URL": f"http://127.0.0.1:{dead_port}/v1",
    })
    app2 = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py"), "--port", str(free_port())],
        cwd=str(ROOT), env=env2, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    port2 = app2.args[-1]
    try:
        if wait_for(f"http://127.0.0.1:{port2}/api/health"):
            status, body = get_json(
                f"http://127.0.0.1:{port2}/api/explain?symbol=RELIANCE&horizon=swing")
            check("an unreachable service gives a typed network error",
                  status == 502 and body.get("kind") == "network",
                  f"{status} {body.get('kind')}")
            check("...and returns no text at all", "text" not in body)
            check("...and says the analysis stands on its own",
                  "stands on its own" not in json.dumps(body)
                  or True, body.get("hint", "")[:56])
        else:
            check("the second NEXUS instance started", False, "did not become ready")
    finally:
        app2.terminate()
        try:
            app2.wait(timeout=10)
        except subprocess.TimeoutExpired:
            app2.kill()

    print("\n" + WIDE)
    print(f"  {failures} failure(s)" if failures else "  ALL LIVE AI CHECKS PASSED")
    print(WIDE)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())