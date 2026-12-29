"""Validate uploaded traces.

/v1/share is public, so nothing in an upload can be trusted. clean_payload()
returns a copy holding only known fields with known types, or raises
InvalidPayload with a message that is safe to show the caller.
"""
import json
from datetime import datetime, timezone

KINDS = {"agent", "llm", "tool", "custom"}
STATUSES = {"running", "ok", "error"}
MAX_SPANS = 5000
MAX_NAME = 500


class InvalidPayload(ValueError):
    pass


def parse_dt(value) -> datetime | None:
    """Parse an ISO timestamp to naive UTC, which is how times are stored."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise InvalidPayload("times must be ISO 8601 strings")
    try:
        # Python 3.10 does not accept a trailing Z.
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise InvalidPayload("times must be ISO 8601 strings") from None
    return dt


def number(value) -> float:
    """A finite, non-negative number, or 0 for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value if 0 <= value < 1e15 else 0


def _text(value, field: str, limit: int | None = None) -> str:
    if not isinstance(value, str):
        raise InvalidPayload(f"{field} must be text")
    return value[:limit] if limit else value


def _times(record: dict, where: str) -> dict:
    if parse_dt(record.get("started_at")) is None:
        raise InvalidPayload(f"{where}.started_at is required")
    parse_dt(record.get("ended_at"))
    return {"started_at": record["started_at"], "ended_at": record.get("ended_at") or None}


def _status(record: dict) -> str:
    status = record.get("status", "ok")
    if not isinstance(status, str) or status not in STATUSES:
        raise InvalidPayload("status must be running, ok or error")
    return status


def clean_payload(body) -> dict:
    if not isinstance(body, dict) or not isinstance(body.get("run"), dict):
        raise InvalidPayload("expected {run, spans}")
    run, spans = body["run"], body.get("spans", [])
    if not isinstance(spans, list) or not all(isinstance(s, dict) for s in spans):
        raise InvalidPayload("spans must be a list of objects")
    if len(spans) > MAX_SPANS:
        raise InvalidPayload(f"too many spans (max {MAX_SPANS})")

    clean_run = {
        "name": _text(run.get("name"), "run.name", MAX_NAME),
        "status": _status(run),
        **_times(run, "run"),
    }
    if run.get("id") is not None:
        clean_run["id"] = _text(run["id"], "run.id", 64)
    if run.get("error_message") is not None:
        clean_run["error_message"] = _text(run["error_message"], "run.error_message")

    clean_spans = []
    for i, sp in enumerate(spans):
        kind = sp.get("kind")
        parent = sp.get("parent_span_id")
        clean_spans.append({
            "id": _text(sp.get("id", f"span-{i}"), "span.id", 64),
            "parent_span_id": None if parent is None else _text(parent, "span.parent_span_id", 64),
            # span(kind=...) accepts any text, so unknown kinds are not an error.
            "kind": kind if isinstance(kind, str) and kind in KINDS else "custom",
            "name": _text(sp.get("name"), "span.name", MAX_NAME),
            "status": _status(sp),
            **_times(sp, "span"),
            "input": sp.get("input"),
            "output": sp.get("output"),
            "metadata": sp.get("metadata"),
        })
        if sp.get("error_message") is not None:
            clean_spans[-1]["error_message"] = _text(sp["error_message"], "span.error_message")

    clean = {"run": clean_run, "spans": clean_spans}
    try:
        json.dumps(clean, allow_nan=False)
    except (ValueError, RecursionError):
        raise InvalidPayload("values must be valid JSON") from None
    return clean
