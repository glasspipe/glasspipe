"""Client for the hosted share service."""
import hashlib
import json
import os
import random
import string

import httpx
from sqlalchemy import select

from glasspipe.redact import redact_trace
from glasspipe.storage import Run, Span, get_session


class ShareError(Exception):
    """Raised when the share upload fails."""
    pass


def _short_id(length: int = 6) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choices(alphabet, k=length))


def _build_payload(run_id: str) -> dict:
    """Read run + spans from local DB and assemble the API payload."""
    with get_session() as session:
        run = session.get(Run, run_id)
        if run is None:
            raise ValueError(f"Run {run_id!r} not found in local DB")
        spans = session.execute(
            select(Span).where(Span.run_id == run_id).order_by(Span.started_at)
        ).scalars().all()

    def _parse(s):
        if s is None:
            return None
        try:
            return json.loads(s)
        except Exception:
            return s

    return {
        "run": {
            "id": run.id,
            "name": run.name,
            "started_at": run.started_at.isoformat(),
            "ended_at": run.ended_at.isoformat() if run.ended_at else None,
            "status": run.status,
            "error_message": run.error_message,
        },
        "spans": [
            {
                "id": sp.id,
                "run_id": sp.run_id,
                "parent_span_id": sp.parent_span_id,
                "kind": sp.kind,
                "name": sp.name,
                "started_at": sp.started_at.isoformat(),
                "ended_at": sp.ended_at.isoformat() if sp.ended_at else None,
                "status": sp.status,
                "input": _parse(sp.input_json),
                "output": _parse(sp.output_json),
                "metadata": _parse(sp.metadata_json),
            }
            for sp in spans
        ],
    }


def prepare_share(run_id: str) -> tuple[dict, str]:
    """Return (payload, digest): exactly what would be uploaded, redacted, and a
    fingerprint that ties a later upload to the version the user reviewed."""
    try:
        payload = redact_trace(_build_payload(run_id))
    except ValueError as exc:
        raise ShareError(str(exc)) from exc
    canonical = json.dumps(payload, sort_keys=True).encode()
    return payload, hashlib.sha256(canonical).hexdigest()


def upload_run(run_id: str) -> str:
    """Package run + spans, redact secrets, and return a shareable URL."""
    return share_run(run_id)["url"]


def share_run(run_id: str, reviewed_digest: str | None = None) -> dict:
    """Package run + spans, redact secrets, upload, and return share details.

    Returns {"url": str, "delete_token": str | None}. The delete token lets the
    owner remove the trace before its 30-day expiry via DELETE /v1/trace/<id>.

    When reviewed_digest is given (the dashboard always gives it), the upload is
    refused if the run no longer matches what the user reviewed.

    Behaviour:
    - GLASSPIPE_SHARE_API=mock  → local mock URL, no network call (for dev/testing)
    - GLASSPIPE_SHARE_API=<url> → POST to that URL
    - Any upload failure        → raises ShareError (never returns a fake URL)
    """
    api_url = os.environ.get(
        "GLASSPIPE_SHARE_API",
        "https://glasspipe.dev/v1/share",
    )

    payload, digest = prepare_share(run_id)
    if reviewed_digest is not None and reviewed_digest != digest:
        raise ShareError(
            "This run changed after you reviewed it, so nothing was sent. "
            "Close this and click Share to review it again."
        )

    if api_url == "mock":
        return {
            "url": f"https://glasspipe.dev/t/{_short_id()}",
            "delete_token": "mock-delete-token",
        }

    try:
        resp = httpx.post(api_url, json=payload, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
        return {"url": data["url"], "delete_token": data.get("delete_token")}
    except httpx.HTTPStatusError as exc:
        body = ""
        try:
            body = exc.response.text[:200]
        except Exception:
            pass
        raise ShareError(
            f"Upload failed (HTTP {exc.response.status_code}): {body}"
        ) from exc
    except httpx.ConnectError as exc:
        raise ShareError(
            f"Could not connect to share API at {api_url}: {exc}"
        ) from exc
    except httpx.TimeoutException as exc:
        raise ShareError(
            f"Share API timed out ({api_url}): {exc}"
        ) from exc
    except Exception as exc:
        raise ShareError(
            f"Upload failed: {type(exc).__name__}: {exc}"
        ) from exc
