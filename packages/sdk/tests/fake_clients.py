"""Stand-ins for the OpenAI and Anthropic clients. No network, no keys.

They copy the parts of the real clients that recording touches: the module and
class names, how streams are built, and the .stream() helpers.
"""
import sys
import types
from types import SimpleNamespace as NS


def obj(value):
    """Turn nested dicts and lists into objects, like the clients' replies."""
    if isinstance(value, dict):
        return NS(**{k: (v if k in ("input", "arguments") else obj(v)) for k, v in value.items()})
    if isinstance(value, list):
        return [obj(v) for v in value]
    return value


class FakeHTTPResponse:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1

    async def aclose(self):
        self.closed += 1


class Stream:
    """Same shape as openai.Stream and anthropic.Stream."""

    def __init__(self, events):
        self.response = FakeHTTPResponse()
        self._events = events
        self._iterator = self.__stream__()

    def __stream__(self):
        try:
            for event in self._events:
                if isinstance(event, BaseException):
                    raise event
                yield event
        finally:
            self.response.close()

    def __next__(self):
        return self._iterator.__next__()

    def __iter__(self):
        for item in self._iterator:
            yield item

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.response.close()


class AsyncStream:
    def __init__(self, events):
        self.response = FakeHTTPResponse()
        self._events = events
        self._iterator = self.__stream__()

    async def __stream__(self):
        try:
            for event in self._events:
                if isinstance(event, BaseException):
                    raise event
                yield event
        finally:
            await self.response.aclose()

    async def __anext__(self):
        return await self._iterator.__anext__()

    async def __aiter__(self):
        async for item in self._iterator:
            yield item

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self.close()

    async def close(self):
        await self.response.aclose()


class MessageStreamManager:
    """What anthropic's messages.stream() returns: nothing is sent until `with`."""

    def __init__(self, api_request):
        self.__api_request = api_request

    def __enter__(self):
        self.stream = self.__api_request()
        return self.stream

    def __exit__(self, *_):
        self.stream.close()


class AsyncMessageStreamManager:
    def __init__(self, api_request):
        self.__api_request = api_request

    async def __aenter__(self):
        self.stream = await self.__api_request
        return self.stream

    async def __aexit__(self, *_):
        await self.stream.close()


class _Resource:
    def __init__(self, answer, base_url="https://api.example.com/v1/"):
        self.answer = answer
        self.sent = []
        self._client = NS(base_url=base_url)

    def _reply(self, kwargs, stream_class):
        self.sent.append(kwargs)
        answer = self.answer(kwargs) if callable(self.answer) else self.answer
        if isinstance(answer, BaseException):
            raise answer
        return stream_class(answer) if kwargs.get("stream") else answer


def _module(name, **names):
    module = types.ModuleType(name)
    module.__path__ = []
    vars(module).update(names)
    sys.modules[name] = module
    parent, _, child = name.rpartition(".")
    if parent:
        setattr(sys.modules[parent], child, module)


def install():
    def sync_class(name):
        def create(self, **kwargs):
            return self._reply(kwargs, Stream)
        return type(name, (_Resource,), {"create": create})

    def async_class(name):
        async def create(self, **kwargs):
            return self._reply(kwargs, AsyncStream)
        return type(name, (_Resource,), {"create": create})

    completions, async_completions = sync_class("Completions"), async_class("AsyncCompletions")
    responses, async_responses = sync_class("Responses"), async_class("AsyncResponses")
    for name in ("openai", "openai.resources", "openai.resources.chat"):
        _module(name)
    _module("openai._streaming", Stream=Stream, AsyncStream=AsyncStream)
    _module("openai.resources.chat.completions", Completions=completions, AsyncCompletions=async_completions)
    _module("openai.resources.responses", Responses=responses, AsyncResponses=async_responses)

    messages, async_messages = sync_class("Messages"), async_class("AsyncMessages")

    def stream(self, **kwargs):
        return MessageStreamManager(lambda: self._reply({**kwargs, "stream": True}, Stream))

    def async_stream(self, **kwargs):
        async def request():
            return self._reply({**kwargs, "stream": True}, AsyncStream)
        return AsyncMessageStreamManager(request())

    messages.stream, async_messages.stream = stream, async_stream
    for name in ("anthropic", "anthropic.resources"):
        _module(name)
    _module("anthropic.resources.messages", Messages=messages, AsyncMessages=async_messages)

    return NS(
        Completions=completions, AsyncCompletions=async_completions,
        Responses=responses, AsyncResponses=async_responses,
        Messages=messages, AsyncMessages=async_messages,
    )
