"""What is saved for one AI call that is answered in one piece."""
import asyncio
import inspect

import pytest

from glasspipe import trace

from .fake_clients import NS, obj

ASK = [{"role": "user", "content": "Weather in Paris?"}]


def chat_reply(message=None, **extra):
    return obj({
        "model": "gpt-4o-2024-08-06",
        "choices": [{"finish_reason": "stop", "message": message or {"content": "Sunny"}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 100,
                  "prompt_tokens_details": {"cached_tokens": 400}},
        **extra,
    })


def claude_reply(*content, usage=None, **extra):
    return obj({
        "model": "claude-opus-4-5-20251101",
        "stop_reason": "end_turn",
        "content": list(content) or [{"type": "text", "text": "Sunny"}],
        "usage": usage or {"input_tokens": 1000, "output_tokens": 100},
        **extra,
    })


def run(call):
    """Make one call inside a traced function, sync or async."""
    @trace
    def agent():
        return call()

    @trace
    async def async_agent():
        return await call()

    return asyncio.run(async_agent()) if inspect.iscoroutinefunction(call) else agent()


def test_openai_tool_requests_are_saved(db, clients):
    reply = chat_reply({"content": None, "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'}},
        {"id": "call_2", "type": "function", "function": {"name": "broken", "arguments": '{"city": "Pa'}},
        {"id": "call_3", "type": "custom", "custom": {"name": "run_sql", "input": "select 1"}},
    ]})
    client = clients.Completions(reply)
    assert run(lambda: client.create(model="gpt-4o", messages=ASK)) is reply

    step = db.span("openai.chat.completions")
    assert step["input"] == ASK
    assert step["output"] == {"text": None, "tool_calls": [
        {"id": "call_1", "name": "get_weather", "arguments": {"city": "Paris"}},
        {"id": "call_2", "name": "broken", "arguments": '{"city": "Pa'},
        {"id": "call_3", "name": "run_sql", "arguments": "select 1"},
    ]}


def test_anthropic_tool_requests_are_saved(db, clients):
    client = clients.Messages(claude_reply(
        {"type": "thinking", "thinking": "I need the weather."},
        {"type": "text", "text": "Let me "},
        {"type": "text", "text": "check."},
        {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "paris"}},
        {"type": "tool_use", "id": "t1", "name": "get_weather", "input": {"city": "Paris"}},
    ))
    run(lambda: client.create(model="claude-opus-4-5", messages=ASK, system="Be brief."))

    step = db.span("anthropic.messages")
    assert step["input"] == [{"role": "system", "content": "Be brief."}, *ASK]
    assert step["output"] == {
        "text": "Let me check.",
        "thinking": "I need the weather.",
        "tool_calls": [
            {"id": "s1", "name": "web_search", "arguments": {"query": "paris"}, "run_by_provider": True},
            {"id": "t1", "name": "get_weather", "arguments": {"city": "Paris"}},
        ],
    }


def test_the_responses_api_is_recorded(db, clients):
    client = clients.Responses(obj({
        "model": "gpt-6.2-sol", "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"text": "Look it up."}]},
            {"type": "web_search_call", "id": "ws", "action": NS(query="paris")},
            {"type": "message", "content": [{"type": "output_text", "text": "Sunny"}]},
            {"type": "function_call", "id": "fc", "call_id": "c1", "name": "get_weather",
             "arguments": '{"city": "Paris"}'},
        ],
        "usage": {"input_tokens": 3000, "output_tokens": 10,
                  "input_tokens_details": {"cached_tokens": 1000, "cache_write_tokens": 2000}},
    }))
    run(lambda: client.create(model="gpt-6.2-sol", input="Weather?", instructions="Be brief."))

    step = db.span("openai.responses")
    assert step["input"] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Weather?"}]
    assert step["output"]["text"] == "Sunny"
    assert step["output"]["thinking"] == "Look it up."
    assert step["output"]["tool_calls"][0]["run_by_provider"] is True
    assert step["output"]["tool_calls"][1] == {"id": "c1", "name": "get_weather", "arguments": {"city": "Paris"}}
    assert step["metadata"]["cost_usd"] == pytest.approx((1000 * 0.1 + 2000 * 2.5 + 10 * 10) / 1e6)


def test_cached_tokens_are_counted_and_priced(db, clients):
    openai, claude = clients.Completions(chat_reply()), clients.Messages(claude_reply(usage={
        "input_tokens": 100, "output_tokens": 10,
        "cache_read_input_tokens": 700, "cache_creation_input_tokens": 200,
    }))
    run(lambda: (openai.create(model="gpt-4o", messages=ASK), claude.create(model="claude-opus-4-5", messages=ASK)))

    meta = db.span("openai.chat.completions")["metadata"]
    assert (meta["prompt_tokens"], meta["cached_tokens"]) == (1000, 400)
    assert meta["cost_usd"] == pytest.approx((600 * 2.5 + 400 * 1.25 + 100 * 10) / 1e6)

    meta = db.span("anthropic.messages")["metadata"]
    assert (meta["prompt_tokens"], meta["cached_tokens"], meta["cache_write_tokens"]) == (1000, 700, 200)
    assert meta["cost_usd"] == pytest.approx((100 * 5 + 700 * 0.5 + 200 * 6.25 + 10 * 25) / 1e6)


def test_an_unknown_model_has_no_cost(db, clients):
    client = clients.Completions(chat_reply(model="my-own-model"))
    run(lambda: client.create(model="my-own-model", messages=ASK))
    meta = db.span("openai.chat.completions")["metadata"]
    assert meta["cost_usd"] is None
    assert meta["prompt_tokens"] == 1000


def test_fast_and_prepaid_service_levels(db, clients):
    usage = {"input_tokens": 0, "output_tokens": 1_000_000}
    fast = clients.Messages(claude_reply(model="claude-opus-5-5", usage={**usage, "speed": "fast"}))
    prepaid = clients.Messages(claude_reply(model="claude-opus-5-5", usage={**usage, "service_tier": "priority"}))
    run(lambda: (fast.create(model="x", messages=ASK), prepaid.create(model="x", messages=ASK)))
    assert [(s["metadata"]["service_tier"], s["metadata"]["cost_usd"]) for s in db.spans] \
        == [("fast", 40), ("prepaid", None)]


@pytest.mark.parametrize("name, step_name, reply, kwargs", [
    ("AsyncCompletions", "openai.chat.completions", chat_reply(), {"messages": ASK}),
    ("AsyncResponses", "openai.responses", obj({
        "model": "gpt-4o", "output": [{"type": "message", "content": [{"text": "Sunny"}]}],
        "usage": {"input_tokens": 1000, "output_tokens": 100}}), {"input": ASK}),
    ("AsyncMessages", "anthropic.messages", claude_reply(), {"messages": ASK}),
])
def test_async_clients_are_recorded(db, clients, name, step_name, reply, kwargs):
    client = getattr(clients, name)(reply)

    async def call():
        await asyncio.sleep(0)
        return await client.create(model="m", **kwargs)

    assert run(call) is reply
    step = db.span(step_name)
    assert step["status"] == "ok"
    assert step["output"] == {"text": "Sunny"}
    assert step["metadata"]["prompt_tokens"] == 1000
    assert step["metadata"]["cost_usd"] > 0


@pytest.mark.parametrize("error", [ValueError("bad request"), KeyboardInterrupt()])
def test_a_failed_call_is_saved_and_the_same_error_is_raised(db, clients, error):
    sync, asynchronous = clients.Completions(error), clients.AsyncMessages(error)

    async def call():
        await asynchronous.create(model="claude-opus-4-5", messages=ASK)

    for one in (lambda: sync.create(model="gpt-4o", messages=ASK), call):
        with pytest.raises(type(error)) as raised:
            run(one)
        assert raised.value is error or isinstance(error, KeyboardInterrupt)
    steps = [s for s in db.spans if s["kind"] == "llm"]
    assert [s["status"] for s in steps] == ["error", "error"]
    assert all(s["error_message"] and s["input"] == ASK for s in steps)
    assert steps[0]["metadata"]["model"] == "gpt-4o"
    assert steps[0]["metadata"]["cost_usd"] is None


def test_the_prompt_is_saved_as_it_was_sent(db, clients):
    messages = list(ASK)

    def answer(_):
        messages.append({"role": "assistant", "content": "added later"})
        return chat_reply()

    client = clients.Completions(answer)
    run(lambda: client.create(model="gpt-4o", messages=messages))
    assert db.span("openai.chat.completions")["input"] == ASK


def test_a_client_method_that_calls_another_is_recorded_once(db, clients):
    client = clients.Completions(None)
    client.answer = lambda kw: chat_reply() if kw.get("again") else client.create(model="gpt-4o", again=True)
    run(lambda: client.create(model="gpt-4o", messages=ASK))
    assert len(db.spans) == 1


def test_raw_responses_are_looked_into(db, clients):
    class Raw:
        def parse(self):
            return chat_reply()

    raw = Raw()
    client = clients.Completions(raw)
    result = run(lambda: client.create(
        model="gpt-4o", messages=ASK, extra_headers={"X-Stainless-Raw-Response": "true"}))
    assert result is raw
    assert db.span("openai.chat.completions")["output"] == {"text": "Sunny"}


def test_strange_replies_never_break_the_call(db, clients):
    class Hostile:
        def __getattr__(self, name):
            raise RuntimeError(f"no {name}")

    for reply in (None, "text", 5, Hostile()):
        for client in (clients.Completions(reply), clients.Responses(reply), clients.Messages(reply)):
            assert run(lambda: client.create(model="gpt-4o", messages=ASK)) is reply
    assert {s["status"] for s in db.spans} == {"ok"}


def test_calls_outside_a_run_are_left_alone(db, clients):
    client = clients.Completions(chat_reply())
    client.create(model="gpt-4o", messages=ASK)
    assert client.sent == [{"model": "gpt-4o", "messages": ASK}]
    with pytest.raises(Exception, match="no such table"):
        db.spans
