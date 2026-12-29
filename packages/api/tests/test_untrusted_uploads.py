"""Anyone can POST to /v1/share, so uploads must never break or script a page."""
import copy
import re

import pytest

from api.index import app

EVIL = "</script><img src=x onerror=alert(1)>"
T0, T1 = "2026-06-16T00:00:00", "2026-06-16T00:00:01"


def _payload():
    return {
        "run": {"id": "r1", "name": "agent", "status": "ok", "started_at": T0, "ended_at": T1},
        "spans": [{
            "id": "s1", "kind": "llm", "name": "ask", "status": "ok",
            "started_at": T0, "ended_at": T1, "input": {"q": 1}, "output": None,
            "metadata": {"model": "m", "prompt_tokens": 5, "completion_tokens": 7, "cost_usd": 0.5},
        }],
    }


@pytest.fixture()
def client():
    return app.test_client()


def _share(client, payload):
    resp = client.post("/v1/share", json=payload)
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()["id"]


def test_trace_content_cannot_break_out_into_html(client):
    p = _payload()
    p["run"].update(name=EVIL, error_message=EVIL, id=EVIL, status="error")
    p["spans"][0].update(id=EVIL, name=EVIL, kind=EVIL, input=EVIL, output={EVIL: EVIL})
    p["spans"][0]["metadata"].update(model=EVIL, latency_ms=EVIL, prompt_tokens=EVIL, cost_usd=EVIL,
                                     stop_reason=EVIL, error_type=EVIL, error_at=EVIL, settings={EVIL: EVIL})
    call = {"name": EVIL, "arguments": {EVIL: EVIL}}
    p["spans"] += [
        {**p["spans"][0], "status": "error", "error_message": EVIL, "metadata": {"error_type": EVIL, "error_at": EVIL}},
        {**p["spans"][0], "input": [{"role": EVIL, "content": EVIL}, {"role": "assistant", "tool_calls": [call]}],
         "output": {"text": EVIL, "tool_calls": [call], "thinking": EVIL, "refusal": EVIL}},
        {**p["spans"][0], "input": [{"role": "user", "content": [{"type": EVIL, EVIL: EVIL}]}], "output": [[EVIL]],
         "metadata": EVIL},
        {**p["spans"][0], "input": f"[REDACTED:{EVIL}] [REDACTED:key]{EVIL}"},
    ]
    trace_id = _share(client, p)
    for page in ("", "/embed"):
        html = client.get(f"/t/{trace_id}{page}").get_data(as_text=True)
        assert html.count("&lt;img src=x") > 20
        assert "<img" not in html
        assert html.count("</script>") == 1


def test_only_our_script_may_run(client):
    trace_id = _share(client, _payload())
    first, second = client.get(f"/t/{trace_id}"), client.get(f"/t/{trace_id}")
    nonces = []
    for resp in (first, second):
        nonce = re.search(r"script-src 'nonce-([\w-]+)'", resp.headers["Content-Security-Policy"]).group(1)
        # Our script is a file of its own; no page has any script written into it
        assert re.findall(r"<script[^>]*>[^<]*", resp.get_data(as_text=True)) == [
            f'<script nonce="{nonce}" src="/static/trace.js" defer>'
        ]
        nonces.append(nonce)
    assert nonces[0] != nonces[1]
    assert not re.search(r"\son\w+=", first.get_data(as_text=True))


def test_only_the_embed_page_can_be_framed(client):
    trace_id = _share(client, _payload())
    policy = lambda path: client.get(path).headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in policy(f"/t/{trace_id}")
    assert "frame-ancestors *" in policy(f"/t/{trace_id}/embed")


@pytest.mark.parametrize("change", [
    lambda p: p.pop("run"),
    lambda p: p.update(run={}),
    lambda p: p.update(run=[]),
    lambda p: p.update(spans="x"),
    lambda p: p.update(spans=[1]),
    lambda p: p["run"].pop("started_at"),
    lambda p: p["run"].update(started_at="yesterday"),
    lambda p: p["run"].update(started_at="0001-01-01T00:00:00+23:00"),
    lambda p: p["run"].update(started_at=5),
    lambda p: p["run"].update(status="weird"),
    lambda p: p["run"].update(status=[]),
    lambda p: p["run"].update(name=None),
    lambda p: p["spans"][0].pop("started_at"),
    lambda p: p["spans"][0].update(input=float("nan")),
    lambda p: p.update(spans=p["spans"] * 5001),
])
def test_incomplete_or_broken_uploads_are_refused(client, change):
    p = copy.deepcopy(_payload())
    change(p)
    resp = client.post("/v1/share", json=p)
    assert resp.status_code == 400
    assert "invalid payload" in resp.get_json()["error"]


@pytest.mark.parametrize("metadata", [None, "text", ["a"], 5, {}, {"model": 5, "cost_usd": "1"}])
def test_unusual_metadata_still_displays(client, metadata):
    p = _payload()
    p["spans"][0]["metadata"] = metadata
    assert client.get(f"/t/{_share(client, p)}").status_code == 200


def test_unknown_kind_and_unfinished_run_still_display(client):
    p = _payload()
    p["run"].update(status="running", ended_at=None)
    p["spans"][0].update(kind="retriever", status="running", ended_at=None)
    assert client.get(f"/t/{_share(client, p)}").status_code == 200


def test_too_large_upload(client, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_CONTENT_LENGTH", 100)
    resp = client.post("/v1/share", json=_payload())
    assert resp.status_code == 413
    assert "too large" in resp.get_json()["error"]


def test_absurdly_deep_upload_is_refused(client):
    resp = client.post("/v1/share", data="[" * 100_000 + "]" * 100_000, content_type="application/json")
    assert resp.status_code == 400
    assert "nested too deeply" in resp.get_json()["error"]


def _store_raw(payload):
    from datetime import datetime, timedelta
    import app as service
    from models import SharedTrace

    trace_id = service._short_id()
    now = datetime(2026, 1, 1)
    with service._get_session() as session:
        session.add(SharedTrace(
            id=trace_id, payload=payload, created_at=now, view_count=0,
            expires_at=now + timedelta(days=365 * 100), delete_token="t",
        ))
        session.commit()
    return trace_id


def test_older_stored_traces(client):
    assert client.get(f"/t/{_store_raw({'run': {}})}").status_code == 404

    old = _payload()
    old["spans"][0]["output_json"] = '{"old": "shape"}'
    html = client.get(f"/t/{_store_raw(old)}").get_data(as_text=True)
    assert "<dt>old</dt><dd>shape</dd>" in html


def test_delete_token_with_unusual_characters(client):
    trace_id = _share(client, _payload())
    assert client.delete(f"/v1/trace/{trace_id}?token=é").status_code == 403


def test_missing_numbers_are_not_shown_as_zero(client):
    p = _payload()
    assert "It cost <b>50¢</b>" in client.get(f"/t/{_share(client, p)}").get_data(as_text=True)
    del p["spans"][0]["metadata"]["cost_usd"]
    html = client.get(f"/t/{_share(client, p)}").get_data(as_text=True)
    assert "What it cost isn't known" in html and "price unknown" in html
    assert "$0" not in html


def test_text_that_cannot_be_sent_or_indented_still_displays(client):
    p = _payload()
    p["run"]["name"] = "half an emoji \ud83d"
    deep = "end"
    for _ in range(400):
        deep = [deep]
    p["spans"][0]["input"] = deep
    assert client.get(f"/t/{_share(client, p)}").status_code == 200


def test_steps_that_start_each_other_or_share_an_id_all_display(client):
    p = _payload()
    step = p["spans"][0]
    p["spans"] = [
        {**step, "id": "a", "parent_span_id": "b", "name": "one"},
        {**step, "id": "b", "parent_span_id": "a", "name": "two"},
        {**step, "id": "a", "parent_span_id": "a", "name": "three"},
        {**step, "id": "c", "parent_span_id": "missing", "name": "four"},
    ]
    html = client.get(f"/t/{_share(client, p)}").get_data(as_text=True)
    assert html.count('<details class="step') == 4
