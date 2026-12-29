"""Streamed replies: save everything, change nothing the program receives."""
import asyncio
import gc

import pytest

from glasspipe import span, trace

from .fake_clients import NS, obj

# An error while Python cleans up a dropped stream would otherwise go unnoticed.
pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")

ASK = [{"role": "user", "content": "Weather in Paris?"}]
OPENAI = "https://api.openai.com/v1/"


def chat_chunk(delta=None, finish=None, usage=None):
    return obj({
        "model": "gpt-4o",
        "choices": [] if delta is None and finish is None else [{"index": 0, "delta": delta or {}, "finish_reason": finish}],
        "usage": usage,
    })


CHAT = [
    chat_chunk({"role": "assistant", "content": ""}),
    chat_chunk({"content": "Sun"}),
    chat_chunk({"content": "ny"}),
    chat_chunk({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "get_weather", "arguments": ""}}]}),
    chat_chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"city": '}}]}),
    chat_chunk({"tool_calls": [{"index": 1, "id": "c2", "function": {"name": "get_time", "arguments": "{}"}}]}),
    chat_chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"Paris"}'}}]}),
    chat_chunk(finish="tool_calls"),
]
CHAT_USAGE = chat_chunk(usage={"prompt_tokens": 1000, "completion_tokens": 100})
CHAT_OUTPUT = {"text": "Sunny", "tool_calls": [
    {"id": "c1", "name": "get_weather", "arguments": {"city": "Paris"}},
    {"id": "c2", "name": "get_time", "arguments": {}},
]}

CLAUDE = [obj(e) for e in [
    {"type": "message_start", "message": {
        "model": "claude-opus-4-5", "usage": {
            "input_tokens": 100, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 0, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Hmm."}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "x"}},
    {"type": "content_block_stop", "index": 0},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Sun"}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "ny"}},
    {"type": "content_block_start", "index": 2, "content_block": {
        "type": "tool_use", "id": "t1", "name": "get_weather", "input": {}}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"city": '}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '"Paris"}'}},
    {"type": "content_block_start", "index": 3, "content_block": {
        "type": "tool_use", "id": "t2", "name": "get_time", "input": {}}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 100}},
    {"type": "message_stop"},
]]
CLAUDE_OUTPUT = {"text": "Sunny", "thinking": "Hmm.", "tool_calls": [
    {"id": "t1", "name": "get_weather", "arguments": {"city": "Paris"}},
    {"id": "t2", "name": "get_time", "arguments": {}},
]}

RESPONSES = [obj(e) for e in [
    {"type": "response.created", "response": {"model": "gpt-4o", "status": "in_progress", "output": []}},
    {"type": "response.output_text.delta", "delta": "Sun"},
    {"type": "response.output_text.delta", "delta": "ny"},
    {"type": "response.output_item.done", "item": {
        "type": "function_call", "call_id": "c1", "name": "get_weather", "arguments": '{"city": "Paris"}'}},
    {"type": "response.completed", "response": {
        "model": "gpt-4o", "status": "completed",
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "Sunny"}]},
            {"type": "function_call", "call_id": "c1", "name": "get_weather", "arguments": '{"city": "Paris"}'}],
        "usage": {"input_tokens": 1000, "output_tokens": 100}}},
]]
RESPONSES_OUTPUT = {"text": "Sunny", "tool_calls": [
    {"id": "c1", "name": "get_weather", "arguments": {"city": "Paris"}}]}

ALL = [
    ("Completions", [*CHAT, CHAT_USAGE], CHAT_OUTPUT, (1000 * 2.5 + 100 * 10) / 1e6),
    ("Responses", RESPONSES, RESPONSES_OUTPUT, (1000 * 2.5 + 100 * 10) / 1e6),
    ("Messages", CLAUDE, CLAUDE_OUTPUT, (100 * 5 + 900 * 0.5 + 100 * 25) / 1e6),
]


def step_of(db):
    (only,) = [s for s in db.spans if s["kind"] == "llm"]
    return only


def check_complete(step, output, cost):
    assert step["status"] == "ok"
    assert step["output"] == output
    meta = step["metadata"]
    assert (meta["prompt_tokens"], meta["completion_tokens"]) == (1000, 100)
    assert meta["cost_usd"] == pytest.approx(cost)
    assert meta["stream"] is True
    assert meta["stream_status"] == "completed"
    assert 0 <= meta["time_to_first_token_ms"] <= meta["latency_ms"]


@pytest.mark.parametrize("name, events, output, cost", ALL)
def test_a_full_stream(db, clients, name, events, output, cost):
    client = getattr(clients, name)(events)

    @trace
    def agent():
        stream = client.create(model="gpt-4o", stream=True)
        assert type(stream).__name__ == "Stream"
        with span("while reading"):
            return list(stream)

    received = agent()
    assert len(received) == len(events)
    assert all(a is b for a, b in zip(received, events))
    check_complete(step_of(db), output, cost)
    assert db.span("while reading")["parent_span_id"] is None


@pytest.mark.parametrize("name, events, output, cost", ALL)
def test_a_full_async_stream(db, clients, name, events, output, cost):
    client = getattr(clients, f"Async{name}")(events)

    @trace
    async def agent():
        async with await client.create(model="gpt-4o", stream=True) as stream:
            return [event async for event in stream]

    received = asyncio.run(agent())
    assert all(a is b for a, b in zip(received, events)) and len(received) == len(events)
    check_complete(step_of(db), output, cost)


def test_anthropics_stream_helper(db, clients):
    client = clients.Messages(CLAUDE)

    @trace
    def agent():
        manager = client.stream(model="claude-opus-4-5", messages=ASK)
        assert db.spans == []  # nothing has been sent yet
        with manager as stream:
            return list(stream)

    assert len(agent()) == len(CLAUDE)
    check_complete(step_of(db), CLAUDE_OUTPUT, ALL[2][3])
    assert step_of(db)["input"] == ASK


def test_anthropics_async_stream_helper(db, clients):
    client = clients.AsyncMessages(CLAUDE)

    @trace
    async def agent():
        async with client.stream(model="claude-opus-4-5", messages=ASK) as stream:
            return [event async for event in stream]

    assert len(asyncio.run(agent())) == len(CLAUDE)
    check_complete(step_of(db), CLAUDE_OUTPUT, ALL[2][3])


# --- streams that do not reach the end -------------------------------------

def test_a_stream_closed_early_keeps_what_arrived(db, clients):
    @trace
    def agent():
        with clients.Messages(CLAUDE).create(model="claude-opus-4-5", stream=True) as stream:
            for event in stream:
                if getattr(getattr(event, "delta", None), "text", None) == "Sun":
                    break
        assert stream.response.closed

    agent()
    step = step_of(db)
    assert step["status"] == "ok"
    assert step["output"] == {"text": "Sun", "thinking": "Hmm."}
    assert step["metadata"]["stream_status"] == "stopped_early"
    # The final count never came, so the cost is not known.
    assert step["metadata"]["prompt_tokens"] == 1000
    assert step["metadata"]["completion_tokens"] is None
    assert step["metadata"]["cost_usd"] is None


@pytest.mark.parametrize("keep", [True, False])
def test_a_stream_left_unfinished_is_closed_with_the_run(db, clients, keep):
    kept = []

    @trace
    def agent():
        stream = clients.Completions(CHAT).create(model="gpt-4o", stream=True)
        next(stream), next(stream)
        if keep:
            kept.append(stream)

    agent()
    step = step_of(db)
    assert step["ended_at"]
    assert step["output"] == {"text": "Sun"}
    assert step["metadata"]["stream_status"] == "stopped_early"


def test_a_stream_read_after_the_run_is_still_saved_in_full(db, clients):
    @trace
    def ask():
        return clients.Completions([*CHAT, CHAT_USAGE]).create(model="gpt-4o", stream=True)

    assert len(list(ask())) == len(CHAT) + 1
    check_complete(step_of(db), CHAT_OUTPUT, ALL[0][3])


def test_a_stream_dropped_after_the_run(db, clients):
    @trace
    def ask():
        return clients.Completions(CHAT).create(model="gpt-4o", stream=True)

    stream = ask()
    next(stream), next(stream), next(stream)
    response = stream.response
    del stream
    gc.collect()
    assert response.closed
    assert "close" not in vars(response)
    assert step_of(db)["output"] == {"text": "Sunny"}


def test_having_the_whole_answer_counts_as_completed(db, clients):
    """Many programs stop reading as soon as they see the stop reason."""
    @trace
    def agent():
        with clients.Completions([*CHAT, CHAT_USAGE]).create(model="gpt-4o", stream=True) as stream:
            for chunk in stream:
                if chunk.choices[0].finish_reason:
                    break

    agent()
    assert step_of(db)["metadata"]["stream_status"] == "completed"


@pytest.mark.parametrize("asynchronous", [False, True])
def test_a_stream_that_breaks_halfway(db, clients, asynchronous):
    broken = [*CLAUDE[:7], ConnectionError("lost connection")]

    @trace
    def agent():
        with clients.Messages(broken).create(model="claude-opus-4-5", stream=True) as stream:
            for _ in stream:
                pass

    @trace
    async def async_agent():
        async with await clients.AsyncMessages(broken).create(model="claude-opus-4-5", stream=True) as stream:
            async for _ in stream:
                pass

    with pytest.raises(ConnectionError, match="lost connection"):
        asyncio.run(async_agent()) if asynchronous else agent()
    step = step_of(db)
    assert (step["status"], step["error_message"]) == ("error", "lost connection")
    assert step["output"]["text"] == "Sun"
    assert step["metadata"]["stream_status"] == "failed"


def test_a_response_that_reports_failure(db, clients):
    failed = obj({"type": "response.failed", "response": {
        "model": "gpt-4o", "status": "failed", "error": {"message": "server trouble"}, "output": []}})

    @trace
    def agent():
        list(clients.Responses([RESPONSES[0], failed]).create(model="gpt-4o", stream=True))

    agent()
    step = step_of(db)
    assert (step["status"], step["error_message"]) == ("error", "server trouble")
    assert step["metadata"]["stream_status"] == "failed"


def test_a_cancelled_async_stream(db, clients):
    client = clients.AsyncCompletions(CHAT)

    @trace
    async def agent():
        stream = await client.create(model="gpt-4o", stream=True)
        await stream.__anext__()
        real = stream._iterator._inner

        class Slow:
            async def __anext__(self):
                await asyncio.sleep(10)

        stream._iterator._inner = Slow()
        try:
            async for _ in stream:
                pass
        finally:
            await real.aclose()

    async def main():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(agent(), 0.02)

    asyncio.run(main())
    assert step_of(db)["status"] == "error"


def test_events_we_cannot_read_still_reach_the_program(db, clients):
    odd = [None, 5, "text", NS(type="new_kind"), NS(type="content_block_delta", index=99, delta=None)]

    @trace
    def agent(client):
        return list(client.create(model="m", stream=True))

    for client in (clients.Completions(odd), clients.Responses(odd), clients.Messages(odd)):
        assert agent(client) == odd
    assert all(s["ended_at"] for s in db.spans)


# --- asking OpenAI for token counts ----------------------------------------

def openai_answer(kwargs):
    wants_usage = (kwargs.get("stream_options") or {}).get("include_usage")
    return [*CHAT, CHAT_USAGE] if wants_usage else CHAT


@pytest.mark.parametrize("asynchronous", [False, True])
def test_token_counts_are_requested_but_not_shown_to_the_program(db, clients, asynchronous):
    if asynchronous:
        client = clients.AsyncCompletions(openai_answer, base_url=OPENAI)

        @trace
        async def agent():
            return [c async for c in await client.create(model="gpt-4o", stream=True)]

        received = asyncio.run(agent())
    else:
        client = clients.Completions(openai_answer, base_url=OPENAI)

        @trace
        def agent():
            return list(client.create(model="gpt-4o", stream=True, stream_options={"include_obfuscation": False}))

        received = agent()
        assert client.sent[0]["stream_options"] == {"include_obfuscation": False, "include_usage": True}
    assert received == CHAT
    check_complete(step_of(db), CHAT_OUTPUT, ALL[0][3])


@pytest.mark.parametrize("base_url, options", [
    ("https://my-company.openai.azure.com/", None),
    ("http://localhost:8000/v1", None),
    ("https://api.openai.com.example.com/v1", None),
    (OPENAI, {"include_usage": True}),
    (OPENAI, {"include_usage": False}),
])
def test_requests_are_otherwise_left_alone(db, clients, base_url, options):
    """Other servers may refuse the option; and the program's own choice wins."""
    client = clients.Completions(openai_answer, base_url=base_url)
    sent = {"model": "gpt-4o", "stream": True, **({"stream_options": options} if options else {})}

    @trace
    def agent():
        return list(client.create(**sent))

    assert agent() == openai_answer(sent)
    assert client.sent == [sent]
