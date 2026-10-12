"""
WEB LAYER
=========
Flask JSON API and static file serving.

WHY FLASK AND NOT FASTAPI
-------------------------
Measured on this machine: importing Flask costs 0.39s and about 1 MB; the
whole web stack (pandas + yfinance + Flask + analysis) sits at 96 MB resident.
FastAPI would add pydantic and an async stack for a single-user local app that
serves a handful of endpoints. There is no concurrency to justify it, and at
under 1 GB of free RAM the headroom is worth more elsewhere.

WHAT THE API WILL AND WILL NOT DO
---------------------------------
Every endpoint returns JSON and nothing else - no server-rendered pages, no
form posts, no sessions. The frontend is static files served from `ui/`, which
means the API can be tested without a browser and the UI can be reasoned about
without running the server.

ONE PROCESS, ONE PORT
---------------------
`run.py` starts a single process with the Werkzeug reloader DISABLED. The
reloader spawns a second interpreter, which on two physical cores doubles
baseline memory for a development convenience the user does not need.
"""

from __future__ import annotations

__all__ = ["create_app"]


def create_app(*args, **kwargs):
    """Build the Flask application. Imported lazily to keep this module cheap."""
    from web.app import create_app as _create_app
    return _create_app(*args, **kwargs)