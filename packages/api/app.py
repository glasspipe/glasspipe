"""Hosted GlassPipe share API — runs on Vercel, serves glasspipe.dev/t/<id>."""
import json
import logging
import os
import re
import secrets
import string
import time
from datetime import datetime, timedelta, timezone

from flask import Flask, g, jsonify, render_template, request
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from database import DatabaseUnavailable, get_session as _get_session
from models import SharedTrace
from payload import InvalidPayload, clean_payload, number, parse_dt

logging.basicConfig(level=logging.INFO, format="%(message)s")
_log = logging.getLogger(__name__)

app = Flask(__name__)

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


def _ms(delta) -> float:
    return delta.total_seconds() * 1000


def _age_string(dt: datetime) -> str:
    delta = _utcnow() - dt
    if delta.days >= 1:
        return f"{delta.days}d ago"
    hours = delta.seconds // 3600
    if hours >= 1:
        return f"{hours}h ago"
    minutes = delta.seconds // 60
    if minutes >= 1:
        return f"{minutes}m ago"
    return "just now"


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
        trace_created_at = trace.created_at
        view_count = _count_view(session, trace_id, trace.view_count)

    run = payload["run"]
    raw_spans = payload["spans"]

    run_start = parse_dt(run.get("started_at"))
    run_end   = parse_dt(run.get("ended_at")) or _utcnow()
    run_duration_ms = max(_ms(run_end - run_start), 1.0)

    llm_count = 0
    total_tokens = 0
    total_cost_usd = 0.0
    models_set = set()
    cost_rows = []

    span_data = []
    for sp in raw_spans:
        sp_start = parse_dt(sp.get("started_at"))
        sp_end   = parse_dt(sp.get("ended_at")) or _utcnow()
        sp_dur   = max(_ms(sp_end - sp_start), 0.0)
        offset   = max(_ms(sp_start - run_start), 0.0)

        start_pct = min(offset / run_duration_ms * 100, 99.0)
        width_pct = max(sp_dur / run_duration_ms * 100, 0.5)
        width_pct = min(width_pct, 100.0 - start_pct)

        meta = sp["metadata"] if isinstance(sp["metadata"], dict) else {}
        prompt_tokens = number(meta.get("prompt_tokens"))
        completion_tokens = number(meta.get("completion_tokens"))
        cost_usd = number(meta.get("cost_usd"))
        model = meta.get("model") if isinstance(meta.get("model"), str) else None

        span_data.append({
            "id": sp["id"],
            "name": sp["name"],
            "kind": sp["kind"],
            "status": sp["status"],
            "duration_ms": round(sp_dur, 1),
            "start_pct": round(start_pct, 3),
            "width_pct": round(width_pct, 3),
            "input": sp["input"],
            "output": sp["output"],
            # Missing numbers stay out, so the page doesn't show them as 0.
            "metadata": {
                "model": model,
                "stream": meta.get("stream") is True,
                **{
                    key: number(meta[key])
                    for key in ("prompt_tokens", "completion_tokens", "cost_usd", "latency_ms")
                    if meta.get(key) is not None
                },
            } if meta else None,
        })

        if sp["kind"] == "llm":
            llm_count += 1
            total_tokens += prompt_tokens + completion_tokens
            total_cost_usd += cost_usd
            if model:
                models_set.add(model)
            cost_rows.append({
                "name": sp["name"],
                "model": model or "—",
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "duration_ms": round(sp_dur, 1),
                "cost_usd": cost_usd,
            })

    cost_rows.sort(key=lambda r: r["cost_usd"], reverse=True)

    spans_by_id = {sp["id"]: sp for sp in span_data}

    if len(models_set) == 1:
        models_display = models_set.pop()
    elif len(models_set) > 1:
        models_display = f"{len(models_set)} models"
    else:
        models_display = None

    created_at_date = trace_created_at.strftime("%b %d, %Y")

    return render_template(
        "trace_viewer.html",
        run=run,
        spans=span_data,
        spans_by_id=spans_by_id,
        run_duration_ms=round(run_duration_ms),
        llm_count=llm_count,
        total_tokens=total_tokens,
        total_cost_usd=total_cost_usd,
        cost_rows=cost_rows,
        models_display=models_display,
        share_id=trace_id,
        share_url=f"{_BASE_URL}/t/{trace_id}",
        shared_ago=_age_string(trace_created_at),
        created_at_date=created_at_date,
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
