"""Records calls made with the OpenAI client: Chat Completions and Responses."""
import importlib
from urllib.parse import urlsplit

from glasspipe import pricing
from glasspipe.instruments._llm import (
    Reply, count, count_retries, get, install, items, record_async, record_sync, tool_call, uninstall, words,
)

# The dashboard still imports these two names. Prices live in glasspipe.pricing.
_PRICING = {model: (price.input, price.output) for model, price in pricing.OPENAI.items()}
_normalize_model = pricing.normalize_model

# Tools that OpenAI runs itself. Any other request is for the user's own code.
_PROVIDER_TOOLS = {
    "web_search_call", "file_search_call", "code_interpreter_call", "image_generation_call", "mcp_call",
}


class ChatReader:
    """client.chat.completions"""

    span_name = "openai.chat.completions"

    def prompt(self, kwargs):
        return kwargs.get("messages")

    def also_send(self, client, kwargs) -> dict | None:
        """OpenAI only counts the tokens of a stream if asked to. Ask, unless the
        program already decided. The one extra event this causes is kept from the
        program (see Watch.saw). Other servers may refuse the option, so this is
        only done for OpenAI itself."""
        options = kwargs.get("stream_options") or {}
        if not kwargs.get("stream") or not isinstance(options, dict) or "include_usage" in options:
            return None
        host = urlsplit(str(get(client, "_client", "base_url"))).hostname or ""
        if host != "api.openai.com" and not host.endswith(".api.openai.com"):
            return None
        if not _can_follow_streams():
            return None
        return {"stream_options": {**options, "include_usage": True}}

    def collector(self):
        return ChatCollector()

    def read(self, response) -> Reply:
        choice = next(iter(items(response, "choices")), None)
        message = get(choice, "message")
        reply = Reply(
            model=words(response, "model"),
            text=words(message, "content"),
            refusal=words(message, "refusal"),
            stop_reason=words(choice, "finish_reason"),
            tool_calls=[self._tool(t) for t in items(message, "tool_calls")],
            service_tier=words(response, "service_tier"),
        )
        old_style = get(message, "function_call")
        if words(old_style, "name"):
            reply.tool_calls.append(tool_call(old_style.name, get(old_style, "arguments")))
        self.add_usage(reply, get(response, "usage"))
        return reply

    @staticmethod
    def _tool(request) -> dict:
        custom = get(request, "custom")
        if words(custom, "name"):
            return tool_call(custom.name, get(custom, "input"), get(request, "id"))
        return tool_call(
            words(request, "function", "name"), get(request, "function", "arguments"), words(request, "id"),
        )

    @staticmethod
    def add_usage(reply: Reply, usage) -> None:
        reply.input_tokens = count(usage, "prompt_tokens")
        reply.output_tokens = count(usage, "completion_tokens")
        reply.cached_tokens = count(usage, "prompt_tokens_details", "cached_tokens")
        reply.cache_write_tokens = count(usage, "prompt_tokens_details", "cache_write_tokens")
        reply.reasoning_tokens = count(usage, "completion_tokens_details", "reasoning_tokens")


class ChatCollector:
    """Puts the pieces of a streamed chat reply back together."""

    def __init__(self) -> None:
        self._reply = Reply()
        self._text: list[str] = []
        self._refusal: list[str] = []
        self._tools: dict = {}  # position -> [id, name, argument pieces]

    @property
    def finished(self) -> bool:
        return self._reply.stop_reason is not None

    def is_usage_only(self, chunk) -> bool:
        if get(chunk, "usage") is not None:
            return not items(chunk, "choices")
        # Because we asked, every other chunk now says "usage: null". The program
        # did not ask, so make that field look absent, as it otherwise would be.
        fields = get(chunk, "model_fields_set")
        if isinstance(fields, set):
            fields.discard("usage")
        return False

    def add(self, chunk) -> bool:
        reply = self._reply
        reply.model = words(chunk, "model") or reply.model
        reply.service_tier = words(chunk, "service_tier") or reply.service_tier
        if get(chunk, "usage") is not None:
            ChatReader.add_usage(reply, get(chunk, "usage"))
        has_content = False
        for choice in items(chunk, "choices"):
            if get(choice, "index") not in (0, None):
                continue  # only the first answer is saved, as without streaming
            reply.stop_reason = words(choice, "finish_reason") or reply.stop_reason
            delta = get(choice, "delta")
            for pieces, piece in (
                (self._text, words(delta, "content")), (self._refusal, words(delta, "refusal")),
            ):
                if piece:
                    pieces.append(piece)
                    has_content = True
            for part in items(delta, "tool_calls"):
                has_content = True
                self._add_tool(get(part, "index"), part)
            if get(delta, "function_call") is not None:
                has_content = True
                self._add_tool("old style", {"function": get(delta, "function_call")})
        return has_content

    def _add_tool(self, position, part) -> None:
        tool = self._tools.setdefault(position, [None, None, []])
        tool[0] = words(part, "id") or tool[0]
        for kind, field in (("function", "arguments"), ("custom", "input")):
            tool[1] = words(part, kind, "name") or tool[1]
            tool[2].append(words(part, kind, field) or "")

    def reply(self) -> Reply:
        self._reply.text = "".join(self._text) or None
        self._reply.refusal = "".join(self._refusal) or None
        self._reply.tool_calls = [
            tool_call(name, "".join(pieces), call_id) for call_id, name, pieces in self._tools.values()
        ]
        return self._reply


def _can_follow_streams() -> bool:
    """Whether this version of the client builds its streams the way we expect."""
    streaming = importlib.import_module("openai._streaming")
    return all(
        hasattr(cls, "_iterator") or "_iterator" in cls.__init__.__code__.co_names
        for cls in (streaming.Stream, streaming.AsyncStream)
    )


class ResponsesReader:
    """client.responses"""

    span_name = "openai.responses"

    def also_send(self, client, kwargs) -> None:
        return None

    def collector(self):
        return ResponsesCollector(self)

    def prompt(self, kwargs):
        prompt = kwargs.get("input")
        if isinstance(prompt, str):
            prompt = [{"role": "user", "content": prompt}]
        instructions = kwargs.get("instructions")
        if isinstance(instructions, str) and isinstance(prompt, list):
            prompt = [{"role": "system", "content": instructions}, *prompt]
        return prompt

    def read(self, response) -> Reply:
        usage = get(response, "usage")
        reply = Reply(
            model=words(response, "model"),
            stop_reason=words(response, "incomplete_details", "reason") or words(response, "status"),
            service_tier=words(response, "service_tier"),
            input_tokens=count(usage, "input_tokens"),
            output_tokens=count(usage, "output_tokens"),
            cached_tokens=count(usage, "input_tokens_details", "cached_tokens"),
            cache_write_tokens=count(usage, "input_tokens_details", "cache_write_tokens"),
            cache_write_long_tokens=count(
                usage, "input_tokens_details", "cache_write_tokens_details", "ttl_12h_tokens"),
            reasoning_tokens=count(usage, "output_tokens_details", "reasoning_tokens"),
        )
        if words(response, "status") == "failed":
            reply.error = words(response, "error", "message") or "The model could not finish this reply"
        texts, refusals, thoughts = [], [], []
        for item in items(response, "output"):
            kind = words(item, "type") or ""
            if kind == "message":
                for part in items(item, "content"):
                    texts.append(words(part, "text"))
                    refusals.append(words(part, "refusal"))
            elif kind == "reasoning":
                thoughts += [words(part, "text") for part in items(item, "summary")]
            elif kind.endswith("_call"):
                reply.tool_calls.append(self.tool(item, kind))
        reply.text = "".join(filter(None, texts)) or None
        reply.refusal = "".join(filter(None, refusals)) or None
        reply.thinking = "\n\n".join(filter(None, thoughts)) or None
        return reply

    @staticmethod
    def tool(item, kind: str) -> dict:
        arguments = next(
            (v for v in (get(item, k) for k in ("arguments", "input", "action", "code", "queries")) if v is not None),
            None,
        )
        return tool_call(
            words(item, "name") or kind.removesuffix("_call"),
            arguments,
            words(item, "call_id") or words(item, "id"),
            by_provider=kind in _PROVIDER_TOOLS,
        )


class ResponsesCollector:
    """Follows a streamed response. Its last event holds the whole reply; the
    pieces only matter when that event never comes."""

    def __init__(self, reader: ResponsesReader) -> None:
        self._reader = reader
        self._final = None
        self._partial = Reply()
        self._text: list[str] = []
        self._thinking: list[str] = []

    @property
    def finished(self) -> bool:
        return self._final is not None

    def is_usage_only(self, event) -> bool:
        return False

    def add(self, event) -> bool:
        kind = words(event, "type") or ""
        if kind in ("response.completed", "response.incomplete", "response.failed"):
            self._final = get(event, "response")
        elif kind == "response.created":
            self._partial.model = words(event, "response", "model")
        elif kind == "response.output_text.delta":
            self._text.append(words(event, "delta") or "")
        elif kind == "response.reasoning_summary_text.delta":
            self._thinking.append(words(event, "delta") or "")
        elif kind == "response.output_item.done":
            item_kind = words(event, "item", "type") or ""
            if item_kind.endswith("_call"):
                self._partial.tool_calls.append(self._reader.tool(get(event, "item"), item_kind))
        return kind.endswith(".delta") and bool(get(event, "delta"))

    def reply(self) -> Reply:
        if self._final is not None:
            return self._reader.read(self._final)
        self._partial.text = "".join(self._text) or None
        self._partial.thinking = "".join(self._thinking) or None
        return self._partial


_CHAT = "openai.resources.chat.completions"
_RESPONSES = "openai.resources.responses"

_PLAN = [
    (_CHAT, "Completions", "create", record_sync, ChatReader()),
    (_CHAT, "Completions", "parse", record_sync, ChatReader()),
    (_CHAT, "AsyncCompletions", "create", record_async, ChatReader()),
    (_CHAT, "AsyncCompletions", "parse", record_async, ChatReader()),
    (_RESPONSES, "Responses", "create", record_sync, ResponsesReader()),
    (_RESPONSES, "Responses", "parse", record_sync, ResponsesReader()),
    (_RESPONSES, "AsyncResponses", "create", record_async, ResponsesReader()),
    (_RESPONSES, "AsyncResponses", "parse", record_async, ResponsesReader()),
]

_original: list[tuple] | None = None  # what patch() replaced


def patch() -> None:
    global _original
    if _original is None:
        replaced = install(_PLAN)
        if replaced:
            count_retries("openai", replaced)
            _original = replaced


def unpatch() -> None:
    global _original
    if _original is not None:
        uninstall(_original)
        _original = None
