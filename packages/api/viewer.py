"""Turns an uploaded trace into what the shared page shows.

The page is for someone who has never seen this run, so it leads with sentences.
Wording follows the local dashboard (glasspipe/_dashboard.py). The SDK isn't
installed where this runs, so the few helpers both need are repeated here.
"""
import json
import re
from collections import defaultdict
from datetime import datetime

from markupsafe import Markup, escape

from payload import number, parse_dt

KIND_NAMES = {"llm": "AI call", "tool": "Tool", "agent": "Agent", "custom": "Step"}
ROLE_NAMES = {"system": "Instructions", "developer": "Instructions", "user": "User", "assistant": "AI", "tool": "Tool"}
ROLE_ICONS = {"system": "book", "developer": "book", "user": "user", "assistant": "spark", "tool": "tool"}
FILTER_FROM = 15  # runs with more steps than this can be filtered by kind


# ---------------------------------------------------------------------------
# How values are written
# ---------------------------------------------------------------------------

def duration(ms: float) -> str:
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
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours < 48 else f"{hours // 24} days"


def cost(value: float | None) -> str:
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


def day(moment: datetime) -> str:
    return f"{moment.day} {moment:%B %Y}"


def pretty(value) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False)
    except RecursionError:  # indenting can't go as deep as an upload can
        return json.dumps(value, ensure_ascii=False)


def redacted(text) -> Markup:
    """Escaped text, with every secret that was removed before sharing marked."""
    def mark(match):
        kind = (match[1] or "secret").replace("_", " ")
        return f'<mark title="Removed before sharing">{kind} hidden</mark>'
    return Markup(re.sub(r"\[REDACTED(?::([a-z_]+))?\]", mark, str(escape(text))))


# ---------------------------------------------------------------------------
# What went in and what came out
# ---------------------------------------------------------------------------

def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _request(call) -> dict | None:
    """A tool the AI asked for, as {name, arguments}, in any provider's shape."""
    if not isinstance(call, dict):
        return None
    inner = call["function"] if isinstance(call.get("function"), dict) else call
    if not _text(inner.get("name")):
        return None
    arguments = inner.get("arguments", inner.get("input"))
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (ValueError, RecursionError):
            pass
    return {"name": inner["name"], "arguments": arguments, "done": call.get("run_by_provider") is True}


def _content(block) -> list[dict]:
    """One piece of a message as parts: {"text"} or {"request"}."""
    if block is None or block == "":
        return []
    if isinstance(block, str):
        return [{"text": block}]
    if isinstance(block, dict):
        if block.get("type") in ("text", "input_text", "output_text") and isinstance(block.get("text"), str):
            return [{"text": block["text"]}]
        if block.get("type") == "tool_use" and (request := _request(block)):
            return [{"request": request}]
        if block.get("type") == "tool_result":
            inner = block.get("content")
            blocks = inner if isinstance(inner, list) else [inner]
            if all(b is None or isinstance(b, str) or isinstance(b, dict) and _text(b.get("text")) for b in blocks):
                return [{"text": b if isinstance(b, str) else b["text"]} for b in blocks if b]
    return [{"text": pretty(block)}]


def messages(value) -> list[dict] | None:
    """A conversation as a list of {who, reply, parts}, or None if this isn't one."""
    if isinstance(value, dict) and "messages" in value:
        value = value["messages"]
    if not isinstance(value, list) or not value:
        return None
    result = []
    for message in value:
        if not isinstance(message, dict) or not isinstance(message.get("role"), str):
            return None
        role, content = message["role"], message.get("content")
        parts = [part for block in (content if isinstance(content, list) else [content]) for part in _content(block)]
        extra = {k: v for k, v in message.items() if k not in ("role", "content", "tool_call_id") and v}
        calls = extra.get("tool_calls")
        if isinstance(calls, list) and all(requests := [_request(call) for call in calls]):
            parts += [{"request": request} for request in requests]
            del extra["tool_calls"]
        if extra:
            parts.append({"text": pretty(extra)})
        result.append({"who": ROLE_NAMES.get(role, role), "sign": ROLE_ICONS.get(role, "llm"),
                       "reply": role == "assistant", "parts": parts})
    return result


def reply(value) -> dict | None:
    """An AI answer that holds more than text, or None if this isn't one."""
    if not isinstance(value, dict) or not value.keys() <= {"text", "tool_calls", "thinking", "refusal"}:
        return None
    calls = value.get("tool_calls") or []
    if not isinstance(calls, list) or not all(requests := [_request(call) for call in calls]):
        return None
    if any(value.get(key) and not _text(value[key]) for key in ("text", "thinking", "refusal")):
        return None
    if not (calls or value.get("thinking") or value.get("refusal")):
        return None
    return {**value, "requests": requests}


def is_simple(value) -> bool:
    """A short set of names and values, readable without showing it as code."""
    return isinstance(value, dict) and 0 < len(value) <= 8 and all(
        v is None or isinstance(v, (str, int, float, bool)) for v in value.values()
    )


# ---------------------------------------------------------------------------
# One step
# ---------------------------------------------------------------------------

def _known(meta: dict, key: str) -> float | None:
    """A usable number, or None when it is missing or nonsense. Never 0 for a gap."""
    value = meta.get(key)
    return value if number(value) or value == 0 and not isinstance(value, bool) else None


def _notes(meta: dict) -> list[dict]:
    """What else is worth knowing about an AI call. ``mark`` is the short word for
    the ones that can explain a bad result."""
    notes = []
    stop = meta.get("stop_reason")
    if stop in ("length", "max_tokens", "max_output_tokens", "model_context_window_exceeded"):
        notes.append({"mark": "cut off", "icon": "cut", "text": "The answer was cut off because it reached its length limit."})
    elif stop in ("refusal", "content_filter"):
        notes.append({"mark": "declined", "icon": "shield", "text": "The model declined to answer."})
    if meta.get("stream_status") == "stopped_early":
        notes.append({"mark": "stopped early", "icon": "stop", "text": "The program stopped reading before the answer was finished."})
    if retries := int(_known(meta, "retries") or 0):
        times = {1: "once", 2: "twice"}.get(retries, f"{retries:,} times")
        notes.append({"mark": "retried", "icon": "retry", "text": f"It had to try again {times}."})
    if cached := int(_known(meta, "cached_tokens") or 0):
        notes.append({"icon": "bolt", "text": f"{cached:,} of the tokens it read came from the cache, which is cheaper."})
    if (first := _known(meta, "time_to_first_token_ms")) is not None:
        notes.append({"icon": "clock", "text": f"The first words arrived after {duration(first)}."})
    return notes


def _where(meta: dict, message: str | None) -> str | None:
    """The kind of error and where it happened, unless the message already says it."""
    kind, place = _text(meta.get("error_type")), _text(meta.get("error_at"))
    said = [f"Error type: {kind}." if kind and kind != message else "", f"It happened at {place}." if place else ""]
    return " ".join(filter(None, said)) or None


# Said in words on the page, so not repeated under "Extra details"
_SAID = {"model", "prompt_tokens", "completion_tokens", "cost_usd", "latency_ms", "cached_tokens", "retries",
         "time_to_first_token_ms", "stop_reason", "stream", "stream_status", "error_type", "error_at"}


def _step(span: dict, start: datetime, total: float) -> dict:
    began = _ms(start, parse_dt(span["started_at"]))
    ended = parse_dt(span["ended_at"])
    took = max((_ms(start, ended) if ended else total) - began, 0.0)
    left = min(began / total * 100, 99.5)
    raw = span["metadata"]
    meta = raw if isinstance(raw, dict) else {} if raw is None else {"value": raw}
    is_call = span["kind"] == "llm"
    tokens_in, tokens_out = _known(meta, "prompt_tokens"), _known(meta, "completion_tokens")
    failed = span["status"] == "error"
    message = span.get("error_message") if failed else None
    price = _known(meta, "cost_usd") if is_call else None
    model = _text(meta.get("model")) if is_call else None
    return {
        "name": span["name"], "kind": span["kind"], "status": span["status"],
        "unfinished": span["status"] == "running", "ms": took,
        "left": round(left, 3), "width": round(min(max(took / total * 100, 0.4), 100 - left), 3),
        "input": span["input"], "output": span["output"],
        "failed": failed, "error": message, "where": _where(meta, message) if failed else None,
        "notes": _notes(meta) if is_call else [],
        "model": model,
        "tokens_in": int(tokens_in or 0) if is_call else 0, "tokens_out": int(tokens_out or 0) if is_call else 0,
        "cost": price,
        # A failed or unfinished call has no cost to know, so it isn't a gap in the total
        "unpriced": is_call and price is None and bool(model) and span["status"] == "ok",
        "extra": {k: v for k, v in meta.items() if v is not None and not (k in _SAID and (is_call or failed))},
        "marks": [],
    }


def _ms(start: datetime, end: datetime) -> float:
    return max((end - start).total_seconds() * 1000, 0.0)


def _in_tree_order(spans: list[dict]) -> list[tuple[int, int, int | None]]:
    """(index, depth, parent index) with every step right after the one that
    started it. Ids come from strangers: they can repeat or go in circles."""
    by_id = {}
    for i, span in enumerate(spans):
        by_id.setdefault(span["id"], i)
    parents = [by_id.get(span["parent_span_id"]) for span in spans]
    children = defaultdict(list)
    for i in sorted(range(len(spans)), key=lambda i: parse_dt(spans[i]["started_at"])):
        children[parents[i]].append(i)
    ordered, seen = [], set()
    for top in children[None] + list(range(len(spans))):
        stack = [(top, 0)]
        while stack:
            i, depth = stack.pop()
            if i in seen:
                continue
            seen.add(i)
            ordered.append((i, depth, parents[i]))
            stack.extend((child, depth + 1) for child in reversed(children[i]))
    return ordered


# ---------------------------------------------------------------------------
# The whole run
# ---------------------------------------------------------------------------

def build(payload: dict) -> dict:
    """Everything the page needs, from a payload that went through clean_payload."""
    run, spans = payload["run"], payload["spans"]
    start = parse_dt(run["started_at"])
    moments = [parse_dt(s[key]) for s in spans for key in ("started_at", "ended_at")]
    # A run shared while it was still going ends, for us, at the last thing we know
    total = max([_ms(start, m) for m in [parse_dt(run["ended_at"]), *moments] if m], default=0.0)
    took = _ms(start, parse_dt(run["ended_at"])) if run["ended_at"] else total
    total = max(total, 1.0)

    steps, place = [], {}
    for i, depth, parent in _in_tree_order(spans):
        place[i] = len(steps)
        steps.append({**_step(spans[i], start, total), "n": len(steps) + 1, "depth": depth, "parent": parent})
    for step in steps:
        step["parent"] = place.get(step["parent"])
    has_children = {step["parent"] for step in steps}

    # What to look at first: where a failure began, or else the slowest step
    failed = [s for s in steps if s["failed"]]
    passed_up = {s["parent"] for s in failed}
    for step in failed:
        step["marks"].append("failed")
        step["began_here"] = step["n"] - 1 not in passed_up
    culprit = max((s for s in failed if s["began_here"]), key=lambda s: s["depth"], default=None)
    slowest = None
    leaves = [s for s in steps if s["n"] - 1 not in has_children and not s["unfinished"]]
    if not failed and run["status"] != "running" and len(leaves) > 1:
        slowest = max(leaves, key=lambda s: s["ms"])
        slowest["marks"].append("slowest")
    worth_a_look = []
    for step in steps:
        warnings = [note for note in step["notes"] if note.get("mark")]
        step["marks"] += [note["mark"] for note in warnings]
        if warnings:
            worth_a_look.append({"step": step, **warnings[0]})

    calls = [s for s in steps if s["kind"] == "llm"]
    prices = [s["cost"] for s in calls if s["cost"] is not None]
    kinds = [(kind, sum(s["kind"] == kind for s in steps)) for kind in KIND_NAMES]
    view = {
        "name": run["name"], "status": run["status"], "error": run.get("error_message"),
        "started": start, "took": took, "total": total, "steps": steps,
        "culprit": culprit, "slowest": slowest, "worth_a_look": worth_a_look[:2],
        "picked": culprit or slowest or (steps[0] if steps else None),
        "calls": sorted(calls, key=lambda s: -(s["cost"] or 0)),
        "models": sorted({s["model"] for s in calls if s["model"]}),
        "cost": sum(prices) if prices else None,
        "unpriced": any(s["unpriced"] for s in calls),
        "kinds": [k for k in kinds if k[1]] if len(steps) > FILTER_FROM and sum(1 for k in kinds if k[1]) > 1 else [],
    }
    return {**view, "summary": _summary(view)}


def _short(name: str, limit: int = 60) -> str:
    return name if len(name) <= limit else name[:limit - 1].rstrip() + "…"


def _summary(view: dict) -> str:
    """The run in one sentence, for link previews in chat apps."""
    count = len(view["steps"])
    steps = f"{count} step{'' if count == 1 else 's'}"
    if view["status"] == "running":
        return f"Still running when it was shared, after {steps}."
    if view["status"] == "error":
        at = f" at {_short(view['culprit']['name'])}" if view["culprit"] else ""
        return f"It failed{at} after {duration(view['took'])}."
    price = f" and cost {'at least ' if view['unpriced'] else ''}{cost(view['cost'])}" if view["cost"] else ""
    return f"It worked. It did {steps} in {duration(view['took'])}{price}."


def register(app) -> None:
    """Make the helpers above available to the templates."""
    app.jinja_env.trim_blocks = app.jinja_env.lstrip_blocks = True
    app.jinja_env.filters.update(
        duration=duration, cost=cost, day=day, pretty=pretty, redacted=redacted,
        messages=messages, reply=reply, short=_short,
    )
    app.jinja_env.tests["simple"] = is_simple
    app.jinja_env.globals["KIND_NAMES"] = KIND_NAMES
