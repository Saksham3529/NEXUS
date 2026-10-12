"""
REMOTE MODEL CLIENT
===================
The only place in NEXUS that talks to a language model.

WHY THIS IS A SEPARATE FILE, AND WHY IT IS IN data/
---------------------------------------------------
The project enforces one architectural rule with an AST check: no application
layer may import a network library. `analysis/` is pure logic - it builds a
brief, it checks a reply, it decides what may be shown - and it must stay that
way, or "this number came from NEXUS's own analysis" stops meaning anything.

So the HTTP call lives here, beside `yfinance_provider.py`, and the rest of the
application depends on this module rather than on a socket. Two files in the
project may import a network library, and both are in `data/`: the one that
fetches prices, and the one that fetches prose. That is the shape of the rule
rather than an exception to it.

This is deliberately NOT a `MarketDataProvider`. It shares no interface with the
price feed, it is never used to get a number, and it is not interchangeable with
it. Putting it behind the same ABC would imply a symmetry that does not exist
and would let a future caller fetch a "quote" from a language model.

WHAT IT WILL NOT DO
-------------------
It sends one brief and returns text. It cannot receive a dataframe, a price
series or a symbol: the payload is a fixed `messages` list of strings, built by
`analysis/ai_explainer.py`. There is no parameter through which data could be
passed.

NO DEPENDENCY WAS ADDED
-----------------------
This uses `urllib.request` from the standard library rather than `requests` or
`httpx`. On the 4 GB laptop this was built for, one less package is one less
thing competing for memory, and the request being made is a single POST with a
JSON body - which the stdlib handles without complaint.

FAILURES ARE TYPED, AND THE SERVICE BODY IS NEVER FORWARDED
----------------------------------------------------------
A 401 means the key is wrong; a 429 means back off; anything else means the
endpoint or model name is wrong. Each gets its own `kind` so the interface can
say something actionable. The response body is deliberately dropped: from a
third-party service it can name the model, echo part of the key, or carry an
account identifier, and none of that belongs in a user-facing message or a log
NEXUS prints.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import config as cfg


class RemoteModelError(Exception):
    """
    The model could not be reached, or answered with something unusable.

    Carries a `kind` the UI can branch on, a message safe to show a user, and a
    hint saying what to try. Deliberately NOT a `ProviderError`: those describe
    failures getting market data, and conflating the two would let a caller
    treat "the AI key is wrong" as "this symbol has no data".
    """

    def __init__(self, kind: str, message: str, hint: str = ""):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.hint = hint


def post_chat(messages: list[dict], *, api_key: str | None = None,
              opener=urllib.request.urlopen) -> dict:
    """
    POST `messages` to an OpenAI-compatible /chat/completions endpoint.

    Args:
        messages: a list of {"role", "content"} dicts. Strings only.
        api_key:  bearer token. Read from the environment by the caller so this
                  function has no opinion about where it came from.
        opener:   injectable for tests. Defaults to the real urlopen and nothing
                  else is ever substituted in production - there is no code path
                  that returns a fabricated response.

    Returns:
        The decoded response dict.

    Raises:
        RemoteModelError: on any failure, always typed.
    """
    if not api_key:
        raise RemoteModelError(
            "no_key",
            f"No API key in {cfg.AI_API_KEY_ENV}.",
            f"Set {cfg.AI_API_KEY_ENV} in the shell you start NEXUS from.",
        )

    body = json.dumps({
        "model": cfg.AI_MODEL,
        "max_tokens": cfg.AI_MAX_OUTPUT_TOKENS,
        # Low temperature on purpose: the job is a faithful paraphrase of a brief,
        # and creativity is the failure mode here rather than the missing feature.
        "temperature": 0.2,
        "messages": messages,
    }).encode("utf-8")

    request = urllib.request.Request(
        f"{cfg.AI_BASE_URL}/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    try:
        with opener(request, timeout=cfg.AI_TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RemoteModelError(
                "auth_failed",
                f"The model service rejected the key (HTTP {exc.code}).",
                "Check the key, and that it is valid for this endpoint.",
            ) from exc
        if exc.code == 429:
            raise RemoteModelError(
                "rate_limited",
                "The model service is rate-limiting requests.",
                "Wait a moment, or point NEXUS_AI_BASE_URL at a different endpoint.",
            ) from exc
        raise RemoteModelError(
            "remote_error",
            f"The model service returned HTTP {exc.code}.",
            "Check NEXUS_AI_MODEL and that NEXUS_AI_BASE_URL is correct.",
        ) from exc
    except urllib.error.URLError as exc:
        raise RemoteModelError(
            "network",
            "Could not reach the model service.",
            f"Check the network and {cfg.AI_BASE_URL}.",
        ) from exc
    except TimeoutError as exc:
        raise RemoteModelError(
            "timeout",
            f"The model service did not respond within {cfg.AI_TIMEOUT_SECONDS}s.",
            "NEXUS computed these figures without it, so the analysis stands on its own.",
        ) from exc

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RemoteModelError(
            "bad_response",
            "The model service returned something unreadable.",
            "That is a service problem, not a NEXUS problem.",
        ) from exc


def extract_reply(payload: dict) -> str:
    """
    Pull the assistant text out of an OpenAI-shaped response.

    Raises rather than returning an empty string: an empty reply and a
    malformed reply are different failures, and only one of them is safe to show
    as blank space.
    """
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RemoteModelError(
            "bad_response",
            "The model service returned an unexpected shape.",
            "The endpoint may not be OpenAI-compatible.",
        ) from exc
    return content or ""


__all__ = ["RemoteModelError", "post_chat", "extract_reply"]