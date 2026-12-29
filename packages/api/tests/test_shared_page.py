"""What a stranger reads on a shared page."""
import re
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path

import pytest

import viewer
from api.index import app
import app as service

API = Path(__file__).resolve().parents[1]
START = datetime(2026, 6, 16)


def _at(ms):
    return (START + timedelta(milliseconds=ms)).isoformat()


def _step(name, start=0, end=100, **more):
    return {"id": name, "name": name, "kind": "tool", "status": "ok", "started_at": _at(start), "ended_at": _at(end), **more}


def _call(name="ask", **meta):
    return _step(name, kind="llm", metadata={"model": "m", "prompt_tokens": 5, "completion_tokens": 7, "cost_usd": 0.01, **meta})


def _run(*steps, status="ok", ms=1000, **more):
    return {"run": {"name": "agent", "status": status, "started_at": _at(0),
                    "ended_at": None if ms is None else _at(ms), **more}, "spans": list(steps)}


def _open(payload, page=""):
    """The page's HTML, and its words as a reader sees them."""
    client = app.test_client()
    shared = client.post("/v1/share", json=payload)
    assert shared.status_code == 201, shared.get_json()
    resp = client.get(f"/t/{shared.get_json()['id']}{page}")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    body = html.split("</head>")[1]
    return html, " ".join(unescape(re.sub(r"<[^>]+>", " ", body)).split())


def _says(text, sentence):
    squeeze = lambda s: re.sub(r"\s", "", s)
    assert squeeze(sentence) in squeeze(text), text


def test_a_good_run_says_so_first():
    html, text = _open(_run(_step("quick"), _call("slow_one"), _step("slower", 100, 900)))
    _says(text, "It worked. It did 3 steps in 1.00s.")
    _says(text, "The slowest step was slower, which took 0.80s.")
    _says(text, "It cost 1.0¢ for 1 AI call to m.")
    assert 'content="It worked. It did 3 steps in 1.00s and cost 1.0¢."' in html


def test_a_failed_run_names_where_it_began():
    text = _open(_run(
        _step("outer", 0, 900, status="error"),
        _step("inner", 10, 800, status="error", parent_span_id="outer", error_message="own words",
              metadata={"error_type": "KeyError", "error_at": "agent.py:42 in load"}),
        status="error", error_message="it broke",
    ))[1]
    _says(text, "It failed at inner it broke Error type: KeyError. It happened at agent.py:42 in load.")
    _says(text, "This step failed own words")
    assert "It worked" not in text and "slowest" not in text


def test_a_good_run_can_have_a_failed_step():
    _says(_open(_run(_step("a"), _step("b", status="error")))[1], "One step failed on the way: b.")


def test_a_run_shared_while_running_ends_at_the_last_thing_known():
    text = _open(_run(_step("a", 0, 500), _step("b", 600, 600, ended_at=None, status="running"), status="running", ms=None))[1]
    _says(text, "It was still running when it was shared")
    _says(text, "So far it did 2 steps in 0.60s.")
    assert "Replay" not in text


def test_an_empty_run():
    text = _open(_run())[1]
    _says(text, "It worked. It took 1.00s.")
    assert "No steps were recorded" in text and "Replay" not in text


@pytest.mark.parametrize("meta, word, sentence", [
    ({"stop_reason": "length"}, "cut off", "The answer was cut off because it reached its length limit."),
    ({"stop_reason": "refusal"}, "declined", "The model declined to answer."),
    ({"stream_status": "stopped_early"}, "stopped early", "The program stopped reading before the answer was finished."),
    ({"retries": 1}, "retried", "It had to try again once."),
    ({"retries": 3}, "retried", "It had to try again 3 times."),
])
def test_things_that_explain_a_bad_answer(meta, word, sentence):
    html, text = _open(_run(_call(**meta)))
    assert f"<em>{word}</em>" in html
    _says(text, sentence)
    _says(text, f"Worth a look at ask: {sentence[0].lower()}{sentence[1:]}")


@pytest.mark.parametrize("meta", [
    {"retries": "9"}, {"retries": -1}, {"retries": True}, {"stop_reason": ["length"]}, {"cached_tokens": {}},
    {"time_to_first_token_ms": "x"}, {"error_type": 5}, {"cost_usd": True}, {"prompt_tokens": 1e300},
])
def test_nonsense_details_are_ignored(meta):
    assert "Worth a look" not in _open(_run(_call(**meta)))[1]


REQUEST = {"id": "1", "name": "search_shop", "arguments": {"query": "keyboard"}}


@pytest.mark.parametrize("change", [
    {"output": {"text": None, "tool_calls": [REQUEST]}},
    {"input": [{"role": "assistant", "content": None, "tool_calls": [
        {"type": "function", "function": {"name": "search_shop", "arguments": '{"query": "keyboard"}'}}]}]},
    {"input": [{"role": "assistant", "content": [{"type": "tool_use", "name": "search_shop", "input": {"query": "keyboard"}}]}]},
])
def test_tools_the_ai_asked_for(change):
    html, text = _open(_run({**_call(), **change}))
    _says(text, "Asked for search_shop")
    assert "<dt>query</dt><dd>keyboard</dd>" in html


def test_messages_read_as_a_conversation():
    text = _open(_run({**_call(), "input": {"messages": [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": [{"type": "text", "text": "Hello?"}]},
        {"role": "assistant", "content": "Hi!"},
        {"role": "user", "content": [{"type": "tool_result", "content": [{"type": "text", "text": "found 3"}]}]},
    ]}}))[1]
    _says(text, "Instructions Be brief. User Hello? AI Hi! User found 3")


def test_removed_secrets_are_marked_as_hidden():
    html, _ = _open(_run(_step("a", input={"key": "[REDACTED:openai_key]"}, output="[REDACTED] <b>")))
    assert ">openai key hidden</mark>" in html
    assert ">secret hidden</mark> &lt;b&gt;" in html
    assert "[REDACTED" not in html


def test_long_runs_can_be_filtered_by_kind():
    steps = [_step(f"s{i}", i, i + 1) for i in range(120)]
    assert 'class="kinds js"' not in _open(_run(*steps))[0]  # only one kind
    html = _open(_run(*steps, _call()))[0]
    assert 'class="kinds js"' in html
    assert html.count('<details class="step') == 121


def test_children_follow_their_parent():
    view = viewer.build(service.clean_payload(_run(
        _step("late_child", 50, 60, parent_span_id="first"), _step("second", 20, 30), _step("first", 0, 90))))
    assert [(s["name"], s["depth"]) for s in view["steps"]] == [("first", 0), ("late_child", 1), ("second", 0)]


def test_views_and_last_day(monkeypatch):
    text = _open(_run())[1]
    last = service._utcnow() + timedelta(days=service._TTL_DAYS)
    _says(text, "opened once.")
    _says(text, f"This link works until {viewer.day(last)}.")
    monkeypatch.setattr(service, "_short_id", lambda: "pinned")
    monkeypatch.setattr(service, "_PINNED_IDS", {"pinned"})
    try:
        _says(_open(_run())[1], "This link doesn't expire.")
    finally:
        with service._get_session() as session:
            session.delete(session.get(service.SharedTrace, "pinned"))
            session.commit()


def test_embedded_page_only_links_back():
    text = _open(_run(_step("a")), "/embed")[1]
    assert "Open the full page" in text and "Copy link" not in text


def test_every_page_has_the_full_logo():
    logo = (API.parent / "web" / "brand" / "logo-on-dark.svg").read_text().strip()
    pages = [app.test_client().get(path).get_data(as_text=True) for path in ("/t/nosuch", "/t/", "/t/a/b")]
    for html in (_open(_run())[0], *pages):
        assert logo in html


def test_files_the_pages_use_exist():
    html = _open(_run(_step("a")))[0]
    files = re.findall(r'"(/static/[^"]+)"', html)
    assert len(files) == 3
    for path in files:
        assert app.test_client().get(path).status_code == 200
    drawn = set(re.findall(r'<symbol id="([^"]+)"', html))
    assert set(re.findall(r'href="#(i-[^"]+)"', html)) <= drawn


def test_icons_are_the_dashboards():
    ours = (API / "templates" / "_macros.html").read_text()
    theirs = (API.parent / "sdk" / "src" / "glasspipe" / "templates" / "_icons.html").read_text()
    drawings = re.findall(r"^    '(\w+)': .*$", ours, re.M)
    assert len(drawings) > 20
    for line in re.findall(r"^    '\w+': .*$", ours, re.M):
        assert "'running'" in line or line in theirs


def test_unknown_addresses_for_programs_answer_in_json():
    resp = app.test_client().get("/v1/nothing")
    assert resp.status_code == 404 and resp.get_json() == {"error": "not found"}
