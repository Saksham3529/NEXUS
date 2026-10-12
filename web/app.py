"""
APPLICATION FACTORY
===================
Builds the Flask app: mounts the API, serves the static frontend, and installs
error handlers.

WHY A FACTORY
-------------
So tests can build a throwaway app and swap the provider without touching a
module-level singleton, and so nothing is created at import time. Importing
`web.app` costs almost nothing; importing pandas happens only when a request
actually needs it.

STATIC FILES ARE SERVED WITHOUT CACHING
---------------------------------------
The UI is a handful of small files that change during development, and a
stale cached `app.js` after an edit is a genuinely confusing bug to chase on a
local tool. HTML and JS are sent with `no-cache`; the API sends `no-store`
because NEXUS does its own TTL caching server-side and two layers of expiry
would only confuse things.
"""

from __future__ import annotations

import logging
from pathlib import Path

from flask import Flask, jsonify, send_from_directory

import config as cfg

BASE_DIR = Path(__file__).resolve().parent.parent
UI_DIR = BASE_DIR / "ui"


def create_app(ui_dir: Path | str | None = None, debug: bool = False) -> Flask:
    """
    Build the application.

    Args:
        ui_dir:  override the frontend directory (tests point this elsewhere).
        debug:  Flask debug mode. Off by default - it enables the interactive
                traceback, which is both a memory cost and an information leak.
    """
    static_dir = Path(ui_dir) if ui_dir else UI_DIR

    app = Flask(__name__, static_folder=None)
    app.config.update(
        DEBUG=debug,
        # No secret key is set because nothing is signed. There are no sessions,
        # no forms and no authentication; introducing one would be a security
        # problem dressed up as a feature.
        JSON_SORT_KEYS=False,
        MAX_CONTENT_LENGTH=256 * 1024,   # no endpoint accepts a body
    )

    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    from web.api import bp as api_bp
    app.register_blueprint(api_bp)

    # ------------------------------------------------------------------
    # Frontend
    # ------------------------------------------------------------------
    @app.get("/")
    def index():
        if not (static_dir / "index.html").exists():
            return jsonify({
                "ok": False,
                "kind": "ui_missing",
                "message": f"No frontend found at {static_dir}.",
                "hint": "The API is running. Expect index.html, css/ and js/ in that folder.",
            }), 500
        response = send_from_directory(static_dir, "index.html")
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/<path:filename>")
    def static_files(filename: str):
        """
        Serve one file from the frontend directory.

        Path traversal is refused explicitly rather than relying on the
        underlying helper. This binds to localhost, but a web app that can be
        talked into serving `config.py` is a web app with a problem.
        """
        if ".." in Path(filename).parts or Path(filename).is_absolute():
            return jsonify({"ok": False, "kind": "forbidden",
                            "message": "Invalid path."}), 403
        try:
            response = send_from_directory(static_dir, filename)
        except Exception:  # noqa: BLE001 - send_from_directory raises NotFound
            return jsonify({"ok": False, "kind": "not_found",
                            "message": f"{filename} not found."}), 404
        response.headers["Cache-Control"] = "no-cache"
        return response

    # ------------------------------------------------------------------
    # Errors
    # ------------------------------------------------------------------
    @app.errorhandler(404)
    def not_found(_exc):
        # An unknown /api/ path should still speak JSON, otherwise the frontend
        # has to handle both an HTML body and a JSON body for the same failure.
        from flask import request
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "kind": "not_found",
                            "message": f"No endpoint at {request.path}."}), 404
        # A stray page URL falls through to the single-page shell.
        if (static_dir / "index.html").exists():
            response = send_from_directory(static_dir, "index.html")
            response.headers["Cache-Control"] = "no-cache"
            return response
        return jsonify({"ok": False, "kind": "not_found", "message": "Not found."}), 404

    @app.errorhandler(500)
    def server_error(_exc):
        """
        A genuine bug.

        The message is deliberately generic. A traceback would leak filesystem
        paths and internal structure to a browser, and the user cannot act on it
        anyway - it goes to the console instead.
        """
        app.logger.exception("Unhandled error")
        return jsonify({
            "ok": False,
            "kind": "internal_error",
            "message": "NEXUS hit an unexpected error handling that request.",
            "hint": "The details were written to the console. Try again, or check "
                    "whether another part of NEXUS is broken.",
        }), 500

    @app.after_request
    def _no_store(response):
        """API responses are never cached by the browser."""
        if response.headers.get("Content-Type", "").startswith("application/json"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.logger.debug(
        "NEXUS app ready: ui=%s provider=%s offline=%s",
        static_dir, cfg.DEFAULT_PROVIDER, cfg.OFFLINE_MODE,
    )
    return app