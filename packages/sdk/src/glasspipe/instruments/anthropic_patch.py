"""Records calls made with the Anthropic client: Messages, including beta."""
from glasspipe import pricing
from glasspipe.instruments._llm import (
    Reply, count, count_retries, get, install, items, record_async, record_stream_helper, record_sync, tool_call,
    uninstall, words,
)

# The dashboard still imports these two names. Prices live in glasspipe.pricing.
_PRICING = {model: (price.input, price.output) for model, price in pricing.ANTHROPIC.items()}
_normalize_model = pricing.normalize_model


class MessagesReader:
    """client.messages and client.beta.messages"""

    span_name = "anthropic.messages"

    def prompt(self, kwargs):
        # Anthropic takes the system prompt separately. Put it first, where
        # OpenAI has it, so that every recorded prompt reads the same way.
        messages, system = kwargs.get("messages"), kwargs.get("system")
        if isinstance(system, (str, list)) and system and isinstance(messages, (list, tuple)):
            return [{"role": "system", "content": system}, *messages]
        return messages

    def also_send(self, client, kwargs) -> None:
        return None  # Anthropic always reports tokens

    def collector(self):
        return MessagesCollector()

    def read(self, response) -> Reply:
        reply = Reply(model=words(response, "model"), stop_reason=words(response, "stop_reason"))
        self.add_blocks(reply, items(response, "content"))
        self.add_usage(reply, get(response, "usage"))
        return reply

    @staticmethod
    def add_blocks(reply: Reply, blocks) -> None:
        texts, thoughts = [], []
        for block in blocks:
            kind = words(block, "type")
            if kind in ("tool_use", "server_tool_use", "mcp_tool_use"):
                reply.tool_calls.append(tool_call(
                    words(block, "name"), get(block, "input"), words(block, "id"),
                    by_provider=kind != "tool_use",
                ))
            elif kind == "thinking":
                thoughts.append(words(block, "thinking"))
            elif kind in ("text", None):
                texts.append(words(block, "text"))
        reply.text = "".join(filter(None, texts)) or None
        reply.thinking = "\n\n".join(filter(None, thoughts)) or None

    @staticmethod
    def add_usage(reply: Reply, usage) -> None:
        fresh = count(usage, "input_tokens")
        reply.cached_tokens = count(usage, "cache_read_input_tokens")
        reply.cache_write_tokens = count(usage, "cache_creation_input_tokens")
        reply.cache_write_long_tokens = count(usage, "cache_creation", "ephemeral_1h_input_tokens")
        if fresh is not None:
            # Anthropic counts cached input separately; "input" here is all of it.
            reply.input_tokens = fresh + (reply.cached_tokens or 0) + (reply.cache_write_tokens or 0)
        reply.output_tokens = count(usage, "output_tokens")
        reply.reasoning_tokens = count(usage, "output_tokens_details", "thinking_tokens")
        reply.web_searches = count(usage, "server_tool_use", "web_search_requests")
        reply.us_only = words(usage, "inference_geo") == "us"
        if words(usage, "speed") == "fast":
            reply.service_tier = "fast"
        elif words(usage, "service_tier") == "priority":
            # Capacity bought in advance at a private price. Not OpenAI's
            # "priority", which is their name for the fast service.
            reply.service_tier = "prepaid"


class MessagesCollector:
    """Puts the pieces of a streamed message back together."""

    _USAGE = (
        "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
        "cache_creation", "output_tokens_details", "server_tool_use", "inference_geo", "speed", "service_tier",
    )

    def __init__(self) -> None:
        self._model: str | None = None
        self._stop_reason: str | None = None
        self._usage: dict = {}
        self._blocks: dict = {}  # position -> block, with its pieces so far

    @property
    def finished(self) -> bool:
        return self._stop_reason is not None

    def is_usage_only(self, event) -> bool:
        return False

    def add(self, event) -> bool:
        kind = words(event, "type")
        if kind == "message_start":
            self._model = words(event, "message", "model")
            self._add_usage(get(event, "message", "usage"))
            # A first guess. The real count only comes with the last events.
            self._usage.pop("output_tokens", None)
        elif kind == "message_delta":
            self._stop_reason = words(event, "delta", "stop_reason") or self._stop_reason
            self._add_usage(get(event, "usage"))
        elif kind == "content_block_start":
            block = get(event, "content_block")
            self._blocks[get(event, "index")] = {
                "type": words(block, "type"), "id": get(block, "id"), "name": get(block, "name"),
                "input": get(block, "input"), "pieces": [words(block, "text") or words(block, "thinking") or ""],
            }
        elif kind == "content_block_delta":
            delta = get(event, "delta")
            piece = words(delta, "text") or words(delta, "thinking") or words(delta, "partial_json")
            block = self._blocks.get(get(event, "index"))
            if piece and block is not None:
                block["pieces"].append(piece)
                return True
        return False

    def _add_usage(self, usage) -> None:
        for key in self._USAGE:
            if get(usage, key) is not None:
                self._usage[key] = get(usage, key)

    def reply(self) -> Reply:
        reply = Reply(model=self._model, stop_reason=self._stop_reason)
        blocks = []
        for block in self._blocks.values():
            whole = "".join(block["pieces"])
            blocks.append({**block, "text": whole, "thinking": whole, "input": whole or block["input"]})
        MessagesReader.add_blocks(reply, blocks)
        MessagesReader.add_usage(reply, self._usage)
        return reply


_MESSAGES = "anthropic.resources.messages"
_BETA = "anthropic.resources.beta.messages"

_PLAN = [
    (module, class_name, method, wrap, MessagesReader())
    for module in (_MESSAGES, _BETA)
    for class_name, wrap in (("Messages", record_sync), ("AsyncMessages", record_async))
    for method in ("create", "parse")
] + [
    (module, class_name, "stream", record_stream_helper, MessagesReader())
    for module in (_MESSAGES, _BETA)
    for class_name in ("Messages", "AsyncMessages")
]

_original: list[tuple] | None = None  # what patch() replaced


def patch() -> None:
    global _original
    if _original is None:
        replaced = install(_PLAN)
        if replaced:
            count_retries("anthropic", replaced)
            _original = replaced


def unpatch() -> None:
    global _original
    if _original is not None:
        uninstall(_original)
        _original = None
