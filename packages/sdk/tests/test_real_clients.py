"""The same checks against the real client libraries, when they are installed.

Replies come from a stand-in for the network, so nothing is sent anywhere.
"""
import asyncio
import inspect
import json

import pytest

from glasspipe import trace
from glasspipe.instruments import anthropic_patch, openai_patch, patch_all

httpx = pytest.importorskip("httpx")
ASK = [{"role": "user", "content": "Weather?"}]


def sse(events, named=False, http=httpx):
    lines = []
    for event in events:
        if named:
            lines.append(f"event: {event['type']}\n")
        lines.append(f"data: {json.dumps(event)}\n\n")
    if not named:
        lines.append("data: [DONE]\n\n")
    return http.Response(200, headers={"content-type": "text/event-stream"}, content="".join(lines).encode())


CHAT = {
    "id": "c", "object": "chat.completion", "created": 1, "model": "gpt-4o-2024-08-06",
    "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None, "tool_calls": [
            {"id": "t", "type": "function", "function": {"name": "look", "arguments": '{"a": 1}'}}]}}],
    "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100},
}


def chunk(delta=None, finish=None, **extra):
    choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
    return {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "gpt-4o", "choices": choices, **extra}


RESPONSE = {
    "id": "r", "object": "response", "created_at": 1, "model": "gpt-4o", "status": "completed",
    "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
    "output": [{"id": "m", "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": "Sunny", "annotations": []}]}],
    "usage": {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
              "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
}


def openai_server(request):
    body = json.loads(request.content)
    if body["model"] == "flaky" and request.headers["x-stainless-retry-count"] == "0":
        return httpx.Response(429, headers={"retry-after-ms": "1"}, json={"error": {"message": "slow down"}})
    if body["model"] == "refused":
        return httpx.Response(400, json={"error": {"message": "no such model"}})
    if request.url.path.endswith("/responses"):
        if not body.get("stream"):
            return httpx.Response(200, json=RESPONSE)
        return sse([
            {"type": "response.created", "sequence_number": 0, "response": {**RESPONSE, "output": [], "usage": None}},
            {"type": "response.output_item.added", "sequence_number": 0, "output_index": 0,
             "item": {**RESPONSE["output"][0], "content": []}},
            {"type": "response.content_part.added", "sequence_number": 0, "item_id": "m", "output_index": 0,
             "content_index": 0, "part": {"type": "output_text", "text": "", "annotations": []}},
            {"type": "response.output_text.delta", "sequence_number": 1, "item_id": "m", "output_index": 0,
             "content_index": 0, "delta": "Sunny", "logprobs": []},
            {"type": "response.completed", "sequence_number": 2, "response": RESPONSE},
        ], named=True)
    if not body.get("stream"):
        return httpx.Response(200, json=CHAT)
    usage = (body.get("stream_options") or {}).get("include_usage")
    mark = {"usage": None} if usage else {}
    events = [chunk({"role": "assistant", "content": ""}, **mark), chunk({"content": "Sun"}, **mark),
              chunk({"content": "ny"}, **mark), chunk({}, "stop", **mark)]
    if usage:
        events.append(chunk(usage=CHAT["usage"]))
    return sse(events)


def anthropic_server(request, http):
    body = json.loads(request.content)
    message = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-4-5",
               "content": [{"type": "text", "text": "Sunny"}], "stop_reason": "end_turn", "stop_sequence": None,
               "usage": {"input_tokens": 1000, "output_tokens": 100}}
    if not body.get("stream"):
        return http.Response(200, json=message)
    return sse([
        {"type": "message_start", "message": {**message, "content": [], "stop_reason": None,
                                              "usage": {"input_tokens": 1000, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Sun"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ny"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
         "usage": {"output_tokens": 100}},
        {"type": "message_stop"},
    ], named=True, http=http)


@pytest.fixture()
def recorded(db):
    openai_patch.unpatch()
    anthropic_patch.unpatch()
    patch_all()
    yield db
    openai_patch.unpatch()
    anthropic_patch.unpatch()


@pytest.fixture()
def openai(recorded):
    lib = pytest.importorskip("openai")
    transport = httpx.MockTransport(openai_server)
    return (
        lib.OpenAI(api_key="test", http_client=httpx.Client(transport=transport)),
        lib.AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=transport)),
    )


@pytest.fixture()
def anthropic(recorded):
    lib = pytest.importorskip("anthropic")
    # Newer versions use a package called httpx2 and refuse objects from httpx.
    http = getattr(lib._base_client, "httpx2", httpx)
    transport = http.MockTransport(lambda request: anthropic_server(request, http))
    return (
        lib.Anthropic(api_key="test", http_client=http.Client(transport=transport)),
        lib.AsyncAnthropic(api_key="test", http_client=http.AsyncClient(transport=transport)),
    )


def in_run(work):
    @trace
    def agent():
        return work()

    @trace
    async def async_agent():
        return await work()

    return asyncio.run(async_agent()) if inspect.iscoroutinefunction(work) else agent()


def check(db, steps, text="Sunny"):
    found = [s for s in db.spans if s["kind"] == "llm"]
    assert len(found) == steps
    for step in found:
        assert step["status"] == "ok", step
        assert step["output"]["text"] == text
        assert step["metadata"]["prompt_tokens"] == 1000
        assert step["metadata"]["completion_tokens"] == 100
        assert step["metadata"]["cost_usd"] > 0
        if step["metadata"].get("stream"):
            assert step["metadata"]["stream_status"] == "completed"


def test_openai_answers(db, openai):
    client, async_client = openai

    async def later():
        await async_client.chat.completions.create(model="gpt-4o", messages=ASK)
        (await async_client.chat.completions.with_raw_response.create(model="gpt-4o", messages=ASK)).parse()

    in_run(lambda: (
        client.chat.completions.create(model="gpt-4o", messages=ASK),
        client.chat.completions.with_raw_response.create(model="gpt-4o", messages=ASK).parse(),
        client.chat.completions.parse(model="gpt-4o", messages=ASK),
    ))
    in_run(later)
    check(db, 5, text=None)
    assert all(s["output"]["tool_calls"] == [{"id": "t", "name": "look", "arguments": {"a": 1}}]
               for s in db.spans if s["kind"] == "llm")


def test_openai_streams(db, openai):
    client, async_client = openai

    def work():
        ask = dict(model="gpt-4o", messages=ASK)
        chunks = list(client.chat.completions.create(**ask, stream=True))
        assert len(chunks) == 4
        assert all("usage" not in c.to_dict() for c in chunks)
        with client.chat.completions.stream(**ask) as stream:
            assert stream.get_final_completion().choices[0].message.content == "Sunny"
        raw = client.chat.completions.with_raw_response.create(
            **ask, stream=True, stream_options={"include_usage": True})
        assert len(list(raw.parse())) == 5

    async def later():
        ask = dict(model="gpt-4o", messages=ASK)
        assert len([c async for c in await async_client.chat.completions.create(**ask, stream=True)]) == 4
        async with async_client.chat.completions.stream(**ask) as stream:
            await stream.get_final_completion()

    in_run(work)
    in_run(later)
    check(db, 5)


def test_openai_helper_stopped_early(db, openai):
    def work():
        with openai[0].chat.completions.stream(model="gpt-4o", messages=ASK) as stream:
            for event in stream:
                if event.type == "content.delta" and event.delta:
                    break

    in_run(work)
    (step,) = [s for s in db.spans if s["kind"] == "llm"]
    assert step["output"]["text"] == "Sun"
    assert step["metadata"]["stream_status"] == "stopped_early"


def test_openai_responses(db, openai):
    client, async_client = openai

    def work():
        client.responses.create(model="gpt-4o", input="Weather?")
        list(client.responses.create(model="gpt-4o", input="Weather?", stream=True))
        with client.responses.stream(model="gpt-4o", input="Weather?") as stream:
            stream.get_final_response()

    async def later():
        await async_client.responses.create(model="gpt-4o", input="Weather?")
        async with async_client.responses.stream(model="gpt-4o", input="Weather?") as stream:
            await stream.get_final_response()

    in_run(work)
    in_run(later)
    check(db, 5)


def test_anthropic_answers_and_streams(db, anthropic):
    client, async_client = anthropic
    ask = dict(model="claude-opus-4-5", max_tokens=5, messages=ASK)

    def work():
        for messages in (client.messages, client.beta.messages):
            assert messages.create(**ask).content[0].text == "Sunny"
            assert len(list(messages.create(**ask, stream=True))) == 7
            with messages.stream(**ask) as stream:
                assert stream.get_final_message().content[0].text == "Sunny"
        with client.messages.stream(**ask) as stream:
            assert "".join(stream.text_stream) == "Sunny"

    async def later():
        await async_client.messages.create(**ask)
        assert len([e async for e in await async_client.messages.create(**ask, stream=True)]) == 7
        async with async_client.messages.stream(**ask) as stream:
            assert await stream.get_final_text() == "Sunny"

    in_run(work)
    in_run(later)
    check(db, 10)


def test_openai_retries_and_refusals(db, openai):
    client, async_client = openai

    async def later():
        await async_client.chat.completions.create(model="flaky", messages=ASK)

    def refused():
        with pytest.raises(Exception, match="no such model"):
            client.chat.completions.create(model="refused", messages=ASK)

    in_run(lambda: client.chat.completions.create(model="flaky", messages=ASK))
    in_run(later)
    in_run(lambda: list(client.chat.completions.create(model="flaky", messages=ASK, stream=True)))
    in_run(refused)
    found = [s["metadata"] for s in db.spans if s["kind"] == "llm"]
    assert [m.get("retries") for m in found] == [1, 1, 1, None]
    assert (found[3]["error_type"], found[3]["error_status"]) == ("BadRequestError", 400)
