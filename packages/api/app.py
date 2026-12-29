"""Hosted GlassPipe share API — runs on Vercel, serves glasspipe.dev/t/<id>."""
import json
import logging
import os
import re
import secrets
import string
import time
from datetime import datetime, timedelta, timezone

from flask import Flask, Response, g, jsonify, render_template, request
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

import viewer
from database import DatabaseUnavailable, get_session as _get_session
from models import SharedTrace
from payload import InvalidPayload, clean_payload

logging.basicConfig(level=logging.INFO, format="%(message)s")
_log = logging.getLogger(__name__)

app = Flask(__name__)
viewer.register(app)

# ---------------------------------------------------------------------------
# Config from environment
# ---------------------------------------------------------------------------

_BASE_URL     = os.environ.get("GLASSPIPE_BASE_URL", "https://glasspipe.dev")
# Comma-separated trace ids that never expire (demo traces linked from the
# landing page and README — without this they die every TTL window).
_PINNED_IDS   = {
    t.strip() for t in os.environ.get("GLASSPIPE_PINNED_TRACES", "").split(",") if t.strip()
}
_MAX_BYTES    = int(float(os.environ.get("GLASSPIPE_MAX_PAYLOAD_MB", "5")) * 1024 * 1024)
_TTL_DAYS     = int(os.environ.get("GLASSPIPE_TRACE_TTL_DAYS", "30"))

# Also enforced while reading, so an upload that hides its length can't slip by.
app.config["MAX_CONTENT_LENGTH"] = _MAX_BYTES


# ---------------------------------------------------------------------------
# Request logging middleware
# ---------------------------------------------------------------------------

@app.before_request
def _before():
    request._t0 = time.monotonic()


@app.after_request
def _after(response):
    ms = round((time.monotonic() - request._t0) * 1000, 1)
    _log.info("%s %s %s %.1fms", request.method, request.path, response.status_code, ms)
    _add_security_headers(response)
    return response


@app.before_request
def _set_nonce():
    g.csp_nonce = secrets.token_urlsafe(16)


@app.context_processor
def _nonce_for_templates():
    return {"csp_nonce": g.get("csp_nonce", "")}


def _add_security_headers(response) -> None:
    """Second line of defence: trace content is escaped, and even if something
    slipped through, only our own nonce-marked script may run."""
    embeddable = request.endpoint == "view_trace_embed"
    response.headers["Content-Security-Policy"] = "; ".join([
        "default-src 'none'",
        f"script-src 'nonce-{g.get('csp_nonce', '')}'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src https://fonts.gstatic.com",
        "img-src 'self' data:",
        "base-uri 'none'",
        "form-action 'none'",
        f"frame-ancestors {'*' if embeddable else chr(39) + 'none' + chr(39)}",
    ])
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"


@app.errorhandler(413)
def _too_large(_error):
    return jsonify({"error": f"Payload too large (max {_MAX_BYTES / (1024 * 1024):g}MB)"}), 413


@app.errorhandler(404)
def _no_such_page(_error):
    if request.path.startswith("/t/"):
        return render_template("404.html"), 404
    return jsonify({"error": "not found"}), 404


@app.errorhandler(SQLAlchemyError)
@app.errorhandler(DatabaseUnavailable)
def _database_down(error):
    """People get a page, programs get JSON; details only go to our log."""
    _log.error("database unavailable: %s: %s", type(error).__name__, error)
    if request.endpoint in ("view_trace", "view_trace_embed"):
        body = render_template("unavailable.html")
    elif request.endpoint == "health":
        body = jsonify({"status": "unavailable", "error": "database unavailable",
                        "timestamp": _utcnow().isoformat()})
    else:
        body = jsonify({"error": "Shared links are temporarily down. Please try again soon."})
    return body, 503, {"Retry-After": "60", "Cache-Control": "no-store"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _short_id(length: int = 6) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _find(session, trace_id: str) -> SharedTrace | None:
    # Postgres rejects some odd text outright, so only look up possible ids.
    if not re.fullmatch(r"[A-Za-z0-9]{6}", trace_id):
        return None
    return session.get(SharedTrace, trace_id)


def _count_view(session, trace_id: str, seen: int) -> int:
    """Add one view and return the new count. Never stops the page from showing."""
    try:
        session.execute(
            update(SharedTrace)
            .where(SharedTrace.id == trace_id)
            .values(view_count=SharedTrace.view_count + 1)
            .execution_options(synchronize_session=False)
        )
        session.commit()
        return seen + 1
    except SQLAlchemyError as exc:
        _log.warning("view not counted for %s: %s", trace_id, exc)
        session.rollback()
        return seen


def _utcnow() -> datetime:
    # Naive UTC — matches how timestamps are stored (SQLite/Postgres DateTime).
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _page(template: str, **context) -> Response:
    # Uploads can hold half of an emoji, which is valid JSON but can't be sent as a page.
    html = render_template(template, **context).encode("utf-8", "replace")
    return Response(html, mimetype="text/html")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    """Healthy means links work, so read the table they live in."""
    with _get_session() as session:
        session.execute(select(SharedTrace.id).limit(1)).first()
    return jsonify({"status": "ok", "timestamp": _utcnow().isoformat()})


@app.route("/")
def index():
    return jsonify({"service": "glasspipe-api", "status": "ok"})


@app.post("/v1/share")
def share():
    """Receive a redacted trace payload, store it, return a public URL."""
    # Check the size first: get_json(silent=True) would hide a 413 as bad JSON.
    request.get_data(cache=True)
    try:
        body = clean_payload(request.get_json(silent=True))
    except InvalidPayload as exc:
        return jsonify({"error": f"invalid payload: {exc}"}), 400
    except RecursionError:
        return jsonify({"error": "invalid payload: values are nested too deeply"}), 400

    now = _utcnow()
    token = secrets.token_urlsafe(24)

    with _get_session() as session:
        share_id = _short_id()
        while session.get(SharedTrace, share_id) is not None:
            share_id = _short_id()
        session.add(SharedTrace(
            id=share_id,
            payload=body,
            created_at=now,
            expires_at=now + timedelta(days=_TTL_DAYS),
            delete_token=token,
            view_count=0,
        ))
        session.commit()

    return jsonify({
        "id": share_id,
        "url": f"{_BASE_URL}/t/{share_id}",
        "delete_token": token,
    }), 201


@app.get("/v1/trace/<trace_id>")
def get_trace(trace_id):
    """Return the stored payload as JSON."""
    with _get_session() as session:
        trace = _find(session, trace_id)

    if trace is None:
        return jsonify({"error": "not found"}), 404
    if trace_id not in _PINNED_IDS and trace.expires_at < _utcnow():
        return jsonify({"error": "trace expired"}), 410

    return jsonify(trace.payload)


@app.delete("/v1/trace/<trace_id>")
def delete_trace(trace_id):
    """Owner-initiated deletion using the delete token from POST /v1/share.

    Token via ?token=… or the X-Delete-Token header.
    """
    token = request.args.get("token") or request.headers.get("X-Delete-Token")
    if not token:
        return jsonify({"error": "missing delete token"}), 401

    with _get_session() as session:
        trace = _find(session, trace_id)
        if trace is None:
            return jsonify({"error": "not found"}), 404
        if not secrets.compare_digest(trace.delete_token.encode(), token.encode()):
            return jsonify({"error": "invalid delete token"}), 403
        session.delete(trace)
        session.commit()

    return jsonify({"deleted": trace_id}), 200


def _coerce_json(v):
    if v is None:
        return None
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return v
    return v


def _upgrade(payload):
    """Early SDK versions sent span data under *_json names, as text."""
    if not isinstance(payload, dict) or not isinstance(payload.get("spans", []), list):
        return payload
    spans = [
        {
            **sp,
            **{
                key: _coerce_json(sp[key] if sp.get(key) is not None else sp.get(f"{key}_json"))
                for key in ("input", "output", "metadata")
            },
        } if isinstance(sp, dict) else sp
        for sp in payload.get("spans", [])
    ]
    return {**payload, "spans": spans}


def _render_trace(trace_id, embed=False):
    """Shared logic for full-page and embed trace viewers."""
    with _get_session() as session:
        trace = _find(session, trace_id)

        if trace is None:
            return render_template("404.html"), 404

        if trace_id not in _PINNED_IDS and trace.expires_at < _utcnow():
            return render_template("expired.html"), 410

        try:
            # Traces stored before uploads were validated get the same checks.
            payload = clean_payload(_upgrade(trace.payload))
        except InvalidPayload:
            return render_template("404.html"), 404

        # Copy what the template needs before commit expires the ORM object.
        trace_created_at, trace_expires_at = trace.created_at, trace.expires_at
        view_count = _count_view(session, trace_id, trace.view_count)

    pinned = trace_id in _PINNED_IDS
    return _page(
        "trace.html",
        run=viewer.build(payload),
        share_url=f"{_BASE_URL}/t/{trace_id}",
        shared_at=trace_created_at,
        expires_at=None if pinned else trace_expires_at,
        view_count=view_count,
        embed=embed,
    )


@app.get("/t/<trace_id>")
def view_trace(trace_id):
    """Public viewer page."""
    return _render_trace(trace_id, embed=False)


@app.get("/t/<trace_id>/embed")
def view_trace_embed(trace_id):
    """Embeddable viewer — chrome-less version for iframes."""
    return _render_trace(trace_id, embed=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5051))
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
