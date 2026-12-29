"""Flask test-client tests for the local dashboard."""
import json
import re

import pytest

from glasspipe._demo import seed_demo_traces


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("GLASSPIPE_DB_PATH", str(tmp_path / "dash.db"))
    # The seeder sleeps to shape realistic waterfalls; tests don't need that.
    import glasspipe._demo as demo_mod
    monkeypatch.setattr(demo_mod.time, "sleep", lambda _s: None)
    seed_demo_traces()
    from glasspipe._dashboard import app

    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _run_ids(client):
    from glasspipe.storage import get_session, Run
    from sqlalchemy import select

    with get_session() as session:
        return [r.id for r in session.execute(select(Run)).scalars().all()]


def test_index_renders_full_page(client):
    resp = client.get("/")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "<!DOCTYPE html>" in html
    assert "research_agent" in html


def test_index_htmx_poll_returns_partial(client):
    resp = client.get("/", headers={"HX-Request": "true"})
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "<!DOCTYPE html>" not in html
    assert 'id="runs"' in html


def test_version_filter_and_badges(client):
    html = client.get("/").get_data(as_text=True)
    assert 'name="version"' in html
    assert "v1.2.0" in html and "v1.3.0" in html

    filtered = client.get("/?version=v1.2.0").get_data(as_text=True)
    assert "v1.2.0" in filtered
    # support_agent runs are untagged, so they disappear under the filter
    listed = filtered[filtered.index('id="runs"'):]
    assert "research_agent" in listed and "support_agent" not in listed


def test_delete_run_returns_partial_not_full_page(client):
    ids = _run_ids(client)
    resp = client.delete(f"/runs/{ids[0]}")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "<!DOCTYPE html>" not in html
    assert 'id="runs"' in html
    assert ids[0] not in html


def test_clear_runs_returns_empty_state_partial(client):
    resp = client.post("/runs/clear")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "<!DOCTYPE html>" not in html
    assert "No traces yet" in html
    assert _run_ids(client) == []


def _set(run_id, **values):
    from sqlalchemy import update
    from glasspipe.storage import Run, get_session

    with get_session() as session:
        session.execute(update(Run).where(Run.id == run_id).values(**values))
        session.commit()


def _add_run(run_id, spans=(), name="agent", seconds=10, ago_days=0, **values):
    """spans: (id, parent, name, kind, start, length, extra columns)"""
    from datetime import datetime, timedelta, timezone
    from glasspipe.storage import Run, Span, get_session

    start = datetime.now(timezone.utc) - timedelta(days=ago_days, minutes=1)
    with get_session() as session:
        session.add(Run(**{"id": run_id, "name": name, "started_at": start, "status": "ok",
                           "ended_at": start + timedelta(seconds=seconds), **values}))
        for sid, parent, sname, kind, at, length, extra in spans:
            session.add(Span(**{
                "id": sid, "run_id": run_id, "parent_span_id": parent, "name": sname, "kind": kind,
                "started_at": start + timedelta(seconds=at),
                "ended_at": start + timedelta(seconds=at + length), "status": "ok", **extra}))
        session.commit()


def test_list_only_redraws_when_something_changed(client):
    seen = client.get("/").headers["X-Seen"]
    poll = {"HX-Request": "true", "X-Seen": seen}
    assert client.get("/", headers=poll).status_code == 204
    _add_run("new")
    assert client.get("/", headers=poll).status_code == 200


def test_back_button_gets_a_whole_page(client):
    headers = {"HX-Request": "true", "HX-History-Restore-Request": "true"}
    assert "<!DOCTYPE html>" in client.get("/", headers=headers).get_data(as_text=True)


def test_only_a_running_run_refreshes_itself(client):
    run_id = _run_ids(client)[0]
    assert "every 2s" not in client.get(f"/run/{run_id}").get_data(as_text=True)
    _set(run_id, status="running", ended_at=None)
    assert "every 2s" in client.get(f"/run/{run_id}").get_data(as_text=True)


def test_search_covers_every_run_and_step(client):
    for i in range(25):
        _add_run(f"r{i}", [(f"s{i}", None, "send_100%_refund" if i == 24 else "x", "tool", 0, 1, {})], ago_days=i + 1)
    page = client.get("/").get_data(as_text=True)
    assert "Showing 20 of 29" in page and "/run/r24" not in page
    assert "/run/r24" in client.get("/?show=40").get_data(as_text=True)
    found = client.get("/?q=100%25_REF").get_data(as_text=True)
    assert "/run/r24" in found and found.count('class="run"') == 1
    assert "No runs match" in client.get("/?q=1_0").get_data(as_text=True)  # _ is not a wildcard
    assert "/run/r" not in client.get("/?status=error").get_data(as_text=True)


def test_timeline_shows_which_step_started_which(client):
    from glasspipe._dashboard_data import load_steps
    from glasspipe.storage import Run, get_session

    _add_run("tree", [
        ("b", None, "second", "tool", 5, 1, {}),
        ("a", None, "first", "agent", 0, 4, {}),
        ("a1", "a", "inside_first", "tool", 1, 1, {}),
        ("lost", "gone", "parent_is_missing", "tool", 7, 1, {}),
        ("x", "y", "circle_x", "tool", 8, 1, {}),
        ("y", "x", "circle_y", "tool", 8, 1, {}),
    ])
    with get_session() as session:
        steps, _ = load_steps(session, session.get(Run, "tree"))
    assert [(s["id"], s["depth"]) for s in steps[:4]] == [("a", 1), ("a1", 2), ("b", 1), ("lost", 1)]
    assert {s["id"] for s in steps[4:]} == {"x", "y"}
    assert client.get("/run/tree").status_code == 200


def test_opens_on_the_step_where_the_failure_began(client):
    bad = {"status": "error", "error_message": "no rooms left"}
    _add_run("fail", [
        ("outer", None, "book", "agent", 0, 9, {"status": "error", "error_message": "outer"}),
        ("inner", "outer", "search_rooms", "tool", 1, 2, bad),
    ], status="error", error_message="outer")
    html = client.get("/run/fail").get_data(as_text=True)
    assert "It failed at search_rooms" in html
    assert "Stopped at search_rooms: outer" in client.get("/").get_data(as_text=True)
    details = html[html.index('id="details"'):html.index('id="view-cost"')]
    assert "search_rooms" in details and "no rooms left" in details


def test_unknown_price_is_not_shown_as_free(client):
    known = '{"model": "gpt-4o", "prompt_tokens": 1000000, "completion_tokens": 0}'
    unknown = '{"model": "my-model", "prompt_tokens": 10, "completion_tokens": 5, "cost_usd": 0.0}'
    _add_run("price", [("p1", None, "one", "llm", 0, 1, {"metadata_json": known}),
                       ("p2", None, "two", "llm", 1, 1, {"metadata_json": unknown})])
    html = client.get("/run/price").get_data(as_text=True)
    assert "know the price of my-model" in html
    assert "This run cost at least $2.50" in html
    assert "price unknown" in client.get("/span/p2").get_data(as_text=True)


@pytest.mark.parametrize("stored", ['"plain text"', "not json", "[1, 2]", "5", "null", ""])
def test_unusual_details_never_break_a_page(client, stored):
    _add_run("odd", [("o1", None, "call", "llm", 0, 1, {"metadata_json": stored, "input_json": stored})],
             metadata_json=stored)
    for url in ("/", "/run/odd", "/span/o1", "/share/preview/odd"):
        assert client.get(url).status_code == 200, url


def test_text_from_a_trace_cannot_become_code(client):
    evil = "<img src=x onerror=alert(1)>"
    _add_run("evil", [(f"e{i}", None, evil, "tool", i, 1, {"input_json": f'"{evil}"'}) for i in range(6)],
             name=evil, status="running", ended_at=None, error_message=evil, agent_version=evil)
    for url in ("/", "/run/evil", "/span/e1", "/share/preview/evil"):
        response = client.get(url)
        assert "<img src=x" not in response.get_data(as_text=True), url
        assert "script-src 'self';" in response.headers["Content-Security-Policy"]


def test_compare_pairs_steps_and_names_the_differences(client):
    _add_run("one", [("1a", None, "plan", "llm", 0, 1, {}), ("1b", None, "fetch", "tool", 1, 1, {}),
                     ("1c", None, "fetch", "tool", 2, 1, {})], seconds=3)
    _add_run("two", [("2a", None, "plan", "llm", 0, 4, {}), ("2z", None, "check", "tool", 4, 1, {}),
                     ("2b", None, "fetch", "tool", 5, 1, {})], seconds=6)
    html = client.get("/compare?a=one&b=two").get_data(as_text=True)
    assert "3.00s slower" in html
    assert html.count("only in the earlier run") == 1 and html.count("only in the later run") == 1
    assert html.index("biggest change") < html.index("<span>check</span>")
    assert client.get("/compare?a=one&b=one").status_code == 400
    assert client.get("/compare?a=one&b=nope").status_code == 404


def test_compare_does_not_praise_a_failed_run_for_being_fast(client):
    _add_run("bad", seconds=1, status="error", ago_days=1)
    _add_run("good", seconds=9)
    html = client.get("/compare?a=good&b=bad").get_data(as_text=True)  # any order works
    assert "The earlier run failed, the later one worked" in html
    assert "slower" not in html


def test_sidebar_counts_runs_and_filters_by_agent(client):
    client.post("/runs/clear")
    _add_run("s0", name="calm")
    _add_run("s1", name="odd & <agent>", status="error", error_message="broke")
    page = client.get("/").get_data(as_text=True)
    assert "odd &amp; &lt;agent&gt; failed" in page  # the newest failure is on top
    only = client.get("/", query_string={"agent": "odd & <agent>"}).get_data(as_text=True)
    assert only.count('class="run"') == 1 and "/run/s1" in only
    refresh = client.get("/", headers={"HX-Request": "true"}).get_data(as_text=True)
    assert 'hx-swap-oob="true"' in refresh and "<html" not in refresh


def test_an_agent_that_works_again_is_no_longer_an_alert(client):
    _add_run("f", name="flaky", status="error", ago_days=1, error_message="broke")
    _add_run("w", name="flaky")
    assert "flaky failed" not in client.get("/").get_data(as_text=True)


def _step_page(client, meta, **extra):
    _add_run("ai", [("call", None, "ask", "llm", 0, 1, {"metadata_json": json.dumps(meta), **extra})])
    return client.get("/span/call").get_data(as_text=True)


def test_tool_requests_are_shown_in_words(client):
    out = {"text": "Let me look.", "thinking": "Need the order.", "tool_calls": [
        {"id": "1", "name": "find_order", "arguments": {"order": "A-7"}},
        {"id": "2", "name": "web_search", "arguments": '{"cut', "run_by_provider": True}]}
    html = _step_page(client, {"model": "gpt-4o"}, output_json=json.dumps(out))
    assert "Asked for <b>find_order</b>" in html and "<dd>A-7</dd>" in html
    assert "Used <b>web_search</b>" in html
    assert "What it was thinking" in html


@pytest.mark.parametrize("output", [
    {"tool_calls": "x"}, {"tool_calls": [1]}, {"tool_calls": [{"name": None}]}, {"text": 5, "refusal": "no"},
    {"tool_calls": [{"name": "t", "arguments": None}]}, {"thinking": ["a"]}])
def test_odd_answers_still_open(client, output):
    _step_page(client, {"model": "gpt-4o"}, output_json=json.dumps(output))
    assert client.get("/span/call").status_code == 200


def test_step_says_what_can_explain_a_bad_answer(client):
    html = _step_page(client, {"model": "gpt-4o", "stop_reason": "length", "retries": 2, "cached_tokens": 1200,
                               "stream_status": "stopped_early", "time_to_first_token_ms": 400})
    for text in ("cut off", "try again 2 times", "1,200 of the tokens", "stopped reading", "after 0.40s"):
        assert text in html, text


def test_cost_counts_cached_tokens_and_skips_failed_calls(client):
    cached = {"model": "gpt-4o", "prompt_tokens": 1_000_000, "completion_tokens": 0, "cached_tokens": 1_000_000}
    failed = {"model": "gpt-4o", "prompt_tokens": None, "completion_tokens": None, "cost_usd": None}
    _add_run("c", [("c1", None, "a", "llm", 0, 1, {"metadata_json": json.dumps(cached)}),
                   ("c2", None, "b", "llm", 1, 1, {"metadata_json": json.dumps(failed), "status": "error",
                                                   "error_message": "timeout"})])
    assert "This run cost $1.25" in client.get("/run/c").get_data(as_text=True)
    assert "price unknown" not in client.get("/span/c2").get_data(as_text=True)


def test_failures_show_where_in_the_code(client):
    where = json.dumps({"error_type": "KeyError", "error_at": "agent.py:42 in load_page"})
    _add_run("w", [("w1", None, "load", "tool", 0, 1, {
        "status": "error", "error_message": "missing", "metadata_json": where})],
        status="error", error_message="missing", metadata_json=where)
    assert client.get("/run/w").get_data(as_text=True).count("Error type: KeyError. It happened at agent.py:42 in load_page.") == 2


@pytest.mark.parametrize("ms, text", [
    (0, "0ms"), (0.4, "<1ms"), (42, "42ms"), (1030, "1.03s"), (12_340, "12.3s"),
    (59_990, "1m 00s"), (71_200, "1m 11s"), (3_660_000, "1h 01m")])
def test_durations_read_naturally(ms, text):
    from glasspipe._dashboard import format_duration
    assert format_duration(ms) == text


@pytest.mark.parametrize("dollars, text", [
    (None, "unknown"), (0, "$0"), (0.0000001, "<0.01¢"), (0.0042, "0.42¢"), (0.012, "1.2¢"),
    (0.37, "37¢"), (0.999, "$1.00"), (1234.5, "$1,234.50")])
def test_costs_read_naturally(dollars, text):
    from glasspipe._dashboard import format_cost
    assert format_cost(dollars) == text


def test_run_detail_and_span_detail(client):
    ids = _run_ids(client)
    detail = client.get(f"/run/{ids[0]}").get_data(as_text=True)
    assert "What went in" in detail

    from glasspipe.storage import get_session, Span
    from sqlalchemy import select

    with get_session() as session:
        span_id = session.execute(
            select(Span.id).where(Span.run_id == ids[0])
        ).scalars().first()
    resp = client.get(f"/span/{span_id}")
    assert resp.status_code == 200


def test_share_preview_renders(client):
    ids = _run_ids(client)
    resp = client.get(f"/share/preview/{ids[0]}")
    assert resp.status_code == 200
    assert "Review before sharing" in resp.get_data(as_text=True)


def test_share_confirm_mock_shows_url_and_delete_token(client, monkeypatch):
    monkeypatch.setenv("GLASSPIPE_SHARE_API", "mock")
    ids = _run_ids(client)
    preview = client.get(f"/share/preview/{ids[0]}").get_data(as_text=True)
    digest = re.search(r'"digest": "([0-9a-f]{64})"', preview).group(1)
    html = client.post(
        f"/share/confirm/{ids[0]}", data={"digest": digest}
    ).get_data(as_text=True)
    assert "glasspipe.dev/t/" in html
    assert "Delete token" in html


def test_demo_seeder_creates_expected_runs(client):
    from glasspipe.storage import get_session, Run
    from sqlalchemy import select

    with get_session() as session:
        runs = session.execute(select(Run)).scalars().all()
    names = sorted(r.name for r in runs)
    assert names == ["research_agent", "research_agent", "support_agent", "support_agent"]
    assert any(r.status == "error" for r in runs)
    versions = {r.agent_version for r in runs}
    assert {"v1.2.0", "v1.3.0"} <= versions


@pytest.mark.parametrize("headers", [
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
    {"Origin": "http://localhost:5000"},  # another local app is still another site
    {"Sec-Fetch-Site": "cross-site"},
    {"Host": "evil.example"},
])
def test_other_websites_cannot_change_anything(client, headers):
    before = _run_ids(client)
    assert client.post("/runs/clear", headers=headers).status_code == 403
    assert client.delete(f"/runs/{before[0]}", headers=headers).status_code == 403
    assert client.post(f"/share/confirm/{before[0]}", headers=headers).status_code == 403
    assert _run_ids(client) == before


def test_rebound_host_cannot_read_traces(client):
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403


@pytest.mark.parametrize("host", ["localhost:3000", "127.0.0.1:3000", "[::1]:3000"])
def test_dashboard_itself_can_make_changes(client, host):
    headers = {"Host": host, "Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin"}
    assert client.post("/runs/clear", headers=headers).status_code == 200


def test_extra_host_can_be_allowed(client, monkeypatch):
    monkeypatch.setenv("GLASSPIPE_ALLOWED_HOSTS", "devbox.internal")
    assert client.get("/", headers={"Host": "devbox.internal:3000"}).status_code == 200
