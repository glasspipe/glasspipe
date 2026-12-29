"""Records calls made with the Anthropic client: Messages, including beta."""
from glasspipe import pricing
from glasspipe.instruments._llm import (
    Reply, count, get, install, items, record_async, record_sync, tool_call, uninstall, words,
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


_MESSAGES = "anthropic.resources.messages"
_BETA = "anthropic.resources.beta.messages"

_PLAN = [
    (module, class_name, method, wrap, MessagesReader())
    for module in (_MESSAGES, _BETA)
    for class_name, wrap in (("Messages", record_sync), ("AsyncMessages", record_async))
    for method in ("create", "parse")
]

_original: list[tuple] | None = None  # what patch() replaced


def patch() -> None:
    global _original
    if _original is None:
        _original = install(_PLAN) or None


def unpatch() -> None:
    global _original
    if _original is not None:
        uninstall(_original)
        _original = None
