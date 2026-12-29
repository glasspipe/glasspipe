"""GlassPipe local dashboard — Flask app."""
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, make_response, render_template, request, url_for
from markupsafe import Markup, escape
from sqlalchemy import delete as sql_delete

from glasspipe import _dashboard_data as data
from glasspipe.storage import Run, Span, get_session, init_db

_HERE = Path(__file__).parent

app = Flask(
    __name__,
    template_folder=str(_HERE / "templates"),
    static_folder=str(_HERE / "static"),
)
app.jinja_env.trim_blocks = app.jinja_env.lstrip_blocks = True


# ---------------------------------------------------------------------------
# Keep other websites out
#
# The dashboard has no login, so any page open in the same browser could send
# requests to it. Checking Host stops DNS rebinding (a hostile domain pointed at
# 127.0.0.1); checking Origin stops cross-site deletes and shares.
# ---------------------------------------------------------------------------

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _allowed_hosts() -> set[str]:
    extra = os.environ.get("GLASSPIPE_ALLOWED_HOSTS", "")
    return _LOCAL_HOSTS | {h.strip().lower() for h in extra.split(",") if h.strip()}


@app.before_request
def _reject_other_sites():
    try:
        host = urlsplit(f"//{request.host}").hostname
    except ValueError:
        host = None
    if host not in _allowed_hosts():
        abort(403, "Open the dashboard at localhost, or add this host to GLASSPIPE_ALLOWED_HOSTS.")

    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    # Browsers always send Origin on cross-site writes; command-line tools don't.
    origin = request.headers.get("Origin")
    if origin is not None and urlsplit(origin).netloc.lower() != request.host.lower():
        abort(403, "This request came from another website.")
    if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        abort(403, "This request came from another website.")


@app.after_request
def _security_headers(response):
    # Traces hold text from anywhere, so the page may only run its own scripts.
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; frame-ancestors 'none'; base-uri 'none'"
    )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# How values are written on the pages
# ---------------------------------------------------------------------------

@app.template_filter("duration")
def format_duration(ms) -> str:
    if ms < 1:
        return "0ms" if ms <= 0 else "<1ms"
    if ms < 100:
        return f"{ms:.0f}ms"
    if ms < 9_995:
        return f"{ms / 1000:.2f}s"
    if ms < 59_950:
        return f"{ms / 1000:.1f}s"
    minutes, seconds = divmod(round(ms / 1000), 60)
    if minutes < 60:
        return f"{minutes}m {seconds:02d}s"
    return f"{minutes // 60}h {minutes % 60:02d}m"


@app.template_filter("cost")
def format_cost(value) -> str:
    if value is None:
        return "unknown"
    if value == 0:
        return "$0"
    if value >= 0.995:
        return f"${value:,.2f}"
    cents = value * 100
    if cents >= 10:
        return f"{cents:.0f}¢"
    if cents >= 1:
        return f"{cents:.1f}¢"
    return f"{cents:.2f}¢" if cents >= 0.01 else "<0.01¢"


@app.template_filter("when")
def format_when(moment, style="time") -> str:
    local = data.as_utc(moment).astimezone()
    if style == "full":
        return f"{local.day} {local:%B %Y, %H:%M:%S}"
    if style == "ago":
        minutes = int((datetime.now(timezone.utc) - data.as_utc(moment)).total_seconds() // 60)
        if minutes < 1:
            return "just now"
        if minutes < 60:
            return f"{minutes} min ago"
        return f"{local:%H:%M}"
    return f"{local:%H:%M:%S}"


def describe_run(run: dict) -> str:
    """One run of the list, in a sentence."""
    if run["status"] == "running":
        if run["warnings"]:
            return run["warnings"][0]["message"]
        doing = f"on {run['last_step']}" if run["last_step"] else "no steps yet"
        return f"Running for {format_duration(run['duration_ms'])}, {doing}"
    if run["status"] == "error":
        place = f"Stopped at {run['failed_step']}" if run["failed_step"] else "Failed"
        return f"{place}: {run['error']}" if run["error"] else place
    steps = f"{run['steps']} step{'' if run['steps'] == 1 else 's'}"
    text = f"Did {steps} in {format_duration(run['duration_ms'])}" if run["steps"] else f"Finished in {format_duration(run['duration_ms'])}"
    if run["usage"]["cost"]:
        text += f" for {'at least ' if run['usage']['unpriced'] else ''}{format_cost(run['usage']['cost'])}"
    return text


@app.template_filter("pretty")
def pretty(value) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False)


@app.template_filter("redacted_json")
def redacted_json(value) -> Markup:
    """Indented JSON with every hidden secret highlighted."""
    return Markup(re.sub(r"\[REDACTED(?::[a-z_]+)?\]", r"<mark>\g<0></mark>", str(escape(pretty(value)))))


@app.template_filter("messages")
def as_messages(value) -> list[dict] | None:
    """A conversation as a list of {role, text}, or None if this isn't one."""
    if isinstance(value, dict) and "messages" in value:
        value = value["messages"]
    if not isinstance(value, list) or not value:
        return None
    result = []
    for message in value:
        if not isinstance(message, dict) or not isinstance(message.get("role"), str):
            return None
        content = message.get("content")
        extra = {k: v for k, v in message.items() if k not in ("role", "content") and v}
        blocks = content if isinstance(content, list) else [content]
        text = "\n\n".join(
            block if isinstance(block, str)
            else block["text"] if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
            else pretty(block)
            for block in blocks if block is not None
        )
        if extra:
            text = f"{text}\n{pretty(extra)}".strip()
        result.append({"role": message["role"], "text": text})
    return result


@app.template_test("simple")
def is_simple(value) -> bool:
    """A short set of names and values, readable without showing it as code."""
    return isinstance(value, dict) and 0 < len(value) <= 8 and all(
        v is None or isinstance(v, (str, int, float, bool)) for v in value.values()
    )


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def step_notes(meta: dict) -> list[dict]:
    """What else is worth knowing about an AI call, in sentences.
    ``warn`` marks the ones that can explain a bad result."""
    notes = []
    stop = meta.get("stop_reason")
    if stop in ("length", "max_tokens", "max_output_tokens", "model_context_window_exceeded"):
        notes.append({"text": "The answer was cut off because it reached its length limit.", "icon": "cut", "warn": True})
    elif stop in ("refusal", "content_filter"):
        notes.append({"text": "The model declined to answer.", "icon": "shield", "warn": True})
    if meta.get("stream_status") == "stopped_early":
        notes.append({"text": "Your program stopped reading before the answer was finished.", "icon": "stop", "warn": True})
    if retries := _count(meta.get("retries")):
        notes.append({"text": f"It had to try again {'once' if retries == 1 else f'{retries} times'}.", "icon": "retry", "warn": True})
    if cached := _count(meta.get("cached_tokens")):
        notes.append({"text": f"{cached:,} of the tokens it read came from the cache, which is cheaper.", "icon": "bolt"})
    first = meta.get("time_to_first_token_ms")
    if isinstance(first, (int, float)) and not isinstance(first, bool):
        notes.append({"text": f"The first words arrived after {format_duration(first)}.", "icon": "clock"})
    return notes


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def describe_error(meta: dict, message: str | None) -> str | None:
    """The kind of error and where it happened, unless the message already says it."""
    kind, where = _text(meta.get("error_type")), _text(meta.get("error_at"))
    said = [f"Error type: {kind}." if kind and kind != message else "", f"It happened at {where}." if where else ""]
    return " ".join(filter(None, said)) or None


@app.template_filter("reply")
def as_reply(value) -> dict | None:
    """An AI answer that holds more than text, or None if this isn't one."""
    if not isinstance(value, dict) or not value.keys() <= {"text", "tool_calls", "thinking", "refusal"}:
        return None
    calls = value.get("tool_calls") or []
    if not isinstance(calls, list) or not all(isinstance(c, dict) and _text(c.get("name")) for c in calls):
        return None
    if any(value.get(key) and not _text(value[key]) for key in ("text", "thinking", "refusal")):
        return None
    if not (calls or value.get("thinking") or value.get("refusal")):
        return None
    return {**value, "tool_calls": calls}


KIND_NAMES = {"llm": "AI call", "tool": "Tool", "agent": "Agent", "custom": "Step"}
app.jinja_env.globals.update(KIND_NAMES=KIND_NAMES, describe_run=describe_run, describe_error=describe_error)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def _wants_part() -> bool:
    """htmx asks for a part of the page, except when it restores one for Back."""
    return "HX-Request" in request.headers and "HX-History-Restore-Request" not in request.headers


def _run_or_404(session, run_id: str) -> Run:
    run = session.get(Run, run_id)
    if run is None:
        abort(404)
    return run


def _run_list():
    """The run list for the filters in the address."""
    filters = {
        "q": request.args.get("q", "").strip(),
        "status": request.args.get("status", ""),
        "version": request.args.get("version", ""),
        "agent": request.args.get("agent", ""),
    }
    show = min(max(request.args.get("show", data.PAGE_SIZE, type=int), 1), 2000)
    runs = data.load_runs(filters["q"], filters["status"], filters["version"], filters["agent"], show)
    filters = {k: v for k, v in filters.items() if v}
    # The newest agent whose latest run failed goes on top, where nobody can miss it
    latest = {}
    for day in runs["days"]:
        for run in day["runs"]:
            latest.setdefault(run["name"], run)
    context = {
        **runs, "filters": filters, "side": data.load_sidebar(),
        "alert": None if filters else next((r for r in latest.values() if r["status"] == "error"), None),
        "here": url_for("index", **filters, **({"show": show} if show != data.PAGE_SIZE else {})),
        "older": url_for("index", **filters, show=show + data.PAGE_SIZE),
    }
    part = render_template("_runs.html", **context, refresh_sidebar=_wants_part())
    seen = hashlib.sha256(json.dumps([runs, context["side"]], default=str).encode()).hexdigest()[:16]
    return context, part, seen


@app.route("/")
def index():
    init_db()
    context, part, seen = _run_list()
    if _wants_part():
        # The page asks every few seconds. No answer means nothing changed.
        if request.headers.get("X-Seen") == seen:
            return "", 204
        response = make_response(part)
    else:
        response = make_response(render_template("index.html", part=Markup(part), seen=seen, **context))
    response.headers["X-Seen"] = seen
    return response


@app.route("/run/<run_id>")
def run_detail(run_id):
    with get_session() as session:
        run = _run_or_404(session, run_id)
        steps, total = data.load_steps(session, run)
        first = data.mark_steps(steps, run.status != "running")
        picked = request.args.get("step") or first
        details = _step_context(session, picked) if picked else None
        if details is None or details["span"].run_id != run.id:
            picked = details = None

        usages = [s["usage"] for s in steps if s["usage"]]
        names = {s["id"]: s["name"] for s in steps}
        return render_template(
            "run_detail.html",
            run=run, steps=steps, total_ms=total, side=data.load_sidebar(),
            usage=data.total_usage(usages), names=names, picked=picked,
            calls=sorted((s for s in steps if s["usage"]), key=lambda s: -(s["usage"]["cost"] or 0)),
            culprit=next((s for s in steps if s.get("loud")), None),
            previous=data.previous_run(session, run), metadata=data.parse_object(run.metadata_json),
            warnings=data.check_anomalies(run_id) if run.status == "running" else [],
            details=details,
        )


def _step_context(session, span_id: str) -> dict | None:
    span = session.get(Span, span_id)
    if span is None:
        return None
    run = session.get(Run, span.run_id)
    metadata = data.parse_object(span.metadata_json)
    usage = data.step_usage(metadata, span.status) if span.kind == "llm" else None
    # Said elsewhere on the page, so not repeated under "Extra details"
    shown = {"error_at", "error_type"} if span.error_message else set()
    if usage:
        shown |= {"model", "prompt_tokens", "completion_tokens", "cost_usd", "latency_ms", "cached_tokens",
                  "retries", "time_to_first_token_ms"}
    return {
        "span": span,
        "duration_ms": data.ms_between(span.started_at, span.ended_at) if span.ended_at else None,
        "start_ms": data.ms_between(run.started_at, span.started_at) if run else 0,
        "input": data.parse_json(span.input_json),
        "output": data.parse_json(span.output_json),
        "metadata": {k: v for k, v in metadata.items() if k not in shown and v is not None},
        "usage": usage,
        "error_note": describe_error(metadata, span.error_message),
        "notes": step_notes(metadata) if usage else [],
        "context": data.context_use(usage) if usage else None,
    }


@app.route("/span/<span_id>")
def span_detail(span_id):
    with get_session() as session:
        context = _step_context(session, span_id)
    if context is None:
        abort(404)
    return render_template("_step.html", **context)


@app.route("/compare")
def compare():
    ids = [request.args.get("a"), request.args.get("b")]
    side = data.load_sidebar()
    if not all(ids) or ids[0] == ids[1]:
        return render_template("compare.html", side=side, error="Pick two different runs to compare"), 400

    with get_session() as session:
        sides = []
        for run_id in ids:
            run = session.get(Run, run_id)
            if run is None:
                return render_template("compare.html", side=side, error="One of these runs has been deleted"), 404
            steps, total = data.load_steps(session, run)
            usage = data.total_usage([s["usage"] for s in steps if s["usage"]])
            sides.append({"run": run, "steps": steps, "total_ms": total, "usage": usage})
        a, b = sorted(sides, key=lambda side: side["run"].started_at)
        return render_template("compare.html", side=side, a=a, b=b, pairs=data.compare_steps(a["steps"], b["steps"]))


# ---------------------------------------------------------------------------
# Sharing
# ---------------------------------------------------------------------------

@app.get("/share/preview/<run_id>")
def share_preview(run_id):
    """Show the exact payload that share_confirm would upload."""
    from glasspipe.share import ShareError, prepare_share

    with get_session() as session:
        _run_or_404(session, run_id)

    try:
        payload, digest = prepare_share(run_id)
    except ShareError as exc:
        return render_template("share_error.html", error=str(exc))

    return render_template(
        "share_preview.html",
        run=payload["run"],
        spans=payload["spans"],
        payload=payload,
        digest=digest,
        total_redacted=json.dumps(payload).count("[REDACTED:"),
    )


@app.post("/share/confirm/<run_id>")
def share_confirm(run_id):
    from glasspipe.share import ShareError, share_run

    digest = request.form.get("digest")
    if not digest:
        return render_template("share_error.html", error="Review the run before sharing it."), 400

    try:
        result = share_run(run_id, reviewed_digest=digest)
    except ShareError as exc:
        return render_template("share_error.html", error=str(exc))
    return render_template(
        "share_success.html", url=result["url"], delete_token=result.get("delete_token")
    )


# ---------------------------------------------------------------------------
# Deleting
# ---------------------------------------------------------------------------

@app.delete("/runs/<run_id>")
def delete_run(run_id):
    with get_session() as session:
        run = _run_or_404(session, run_id)
        session.execute(sql_delete(Span).where(Span.run_id == run_id))
        session.delete(run)
        session.commit()
    return _run_list()[1]


@app.post("/runs/clear")
def clear_runs():
    with get_session() as session:
        session.execute(sql_delete(Span))
        session.execute(sql_delete(Run))
        session.commit()
    return _run_list()[1]
