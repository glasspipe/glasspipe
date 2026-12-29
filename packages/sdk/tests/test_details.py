"""Small facts that help explain a slow, wrong or expensive run."""
import json

import pytest

from glasspipe import span, trace

from .fake_clients import NS
from .test_llm_calls import ASK, chat_reply, claude_reply, run


def meta_of(db):
    (only,) = [s["metadata"] for s in db.spans if s["kind"] == "llm"]
    return only


def test_why_the_model_stopped_and_how_much_it_reasoned(db, clients):
    reply = chat_reply(usage={"prompt_tokens": 1, "completion_tokens": 90,
                              "completion_tokens_details": {"reasoning_tokens": 80}})
    reply.choices[0].finish_reason = "length"
    run(lambda: clients.Completions(reply).create(model="gpt-4o", messages=ASK))
    assert meta_of(db)["stop_reason"] == "length"
    assert meta_of(db)["reasoning_tokens"] == 80


def test_the_settings_that_were_used(db, clients):
    class NotGiven:
        def __bool__(self):
            return False

    run(lambda: clients.Messages(claude_reply()).create(
        model="claude-opus-4-5", messages=ASK, max_tokens=500, temperature=0, top_p=None, top_k=NotGiven(),
        thinking={"type": "enabled", "budget_tokens": 200},
        tools=[{"name": "get_weather", "input_schema": {"long": "definition"}}, {"type": "web_search_1"}],
        extra_headers={"authorization": "secret"}, metadata={"user_id": "someone"}, api_key="secret",
    ))
    assert meta_of(db)["settings"] == {
        "max_tokens": 500, "temperature": 0,
        "thinking": {"type": "enabled", "budget_tokens": 200},
        "tools": ["get_weather", "web_search_1"],
    }
    assert "secret" not in json.dumps(db.spans)


def test_openai_tool_names(db, clients):
    run(lambda: clients.Completions(chat_reply()).create(
        model="gpt-4o", messages=ASK, tools=[{"type": "function", "function": {"name": "look"}}]))
    assert meta_of(db)["settings"] == {"tools": ["look"]}


def test_plain_calls_have_no_empty_details(db, clients):
    run(lambda: clients.Messages(claude_reply()).create(model="claude-opus-4-5", messages=ASK))
    assert set(meta_of(db)) == {
        "model", "prompt_tokens", "completion_tokens", "latency_ms", "cost_usd", "stop_reason"}


def test_what_kind_of_error_an_ai_call_had(db, clients):
    class RateLimitError(Exception):
        status_code = 429

    with pytest.raises(RateLimitError):
        run(lambda: clients.Completions(RateLimitError("slow down")).create(model="gpt-4o", messages=ASK))
    assert (meta_of(db)["error_type"], meta_of(db)["error_status"]) == ("RateLimitError", 429)


def test_where_an_error_came_from(db):
    @trace
    def helper():
        return {}["missing"]

    @trace
    def agent():
        with span("step") as s:
            s.record(metadata={"mine": 1})
            helper()

    with pytest.raises(KeyError):
        agent()
    for metadata in (db.run["metadata"], db.span("helper")["metadata"], db.span("step")["metadata"]):
        assert metadata["error_type"] == "KeyError"
        assert metadata["error_at"].startswith("test_details.py:")
        assert metadata["error_at"].endswith(" in helper")
    assert db.span("step")["metadata"]["mine"] == 1


def test_an_error_inside_a_library_points_at_the_users_line(db):
    @trace
    def agent():
        json.loads("not json")

    with pytest.raises(ValueError):
        agent()
    assert db.run["metadata"]["error_at"].endswith(" in agent")


def test_error_details_never_replace_the_users_own(db):
    @trace
    def agent():
        with span("text") as s:
            s.record(metadata="note")
            with span("own") as own:
                own.record(metadata={"error_type": "mine"})
                raise ValueError("x")

    with pytest.raises(ValueError):
        agent()
    assert db.span("own")["metadata"]["error_type"] == "mine"
    assert db.span("text")["metadata"]["value"] == "note"
    assert db.span("text")["metadata"]["error_type"] == "ValueError"


def test_a_good_run_has_no_error_details(db):
    @trace
    def agent():
        with span("step"):
            pass

    agent()
    assert db.run["metadata"] is None and db.span("step")["metadata"] is None


def test_retries_from_the_request_when_nothing_else_is_known(db, clients):
    error = ValueError("still busy")
    error.response = NS(request=NS(headers={"x-stainless-retry-count": "2"}))
    with pytest.raises(ValueError):
        run(lambda: clients.Completions(error).create(model="gpt-4o", messages=ASK))
    assert meta_of(db)["retries"] == 2
