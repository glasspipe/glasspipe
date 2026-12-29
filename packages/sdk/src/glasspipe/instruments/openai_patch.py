"""Records calls made with the OpenAI client: Chat Completions and Responses."""
from glasspipe import pricing
from glasspipe.instruments._llm import (
    Reply, count, get, install, items, record_async, record_sync, tool_call, uninstall, words,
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


class ResponsesReader:
    """client.responses"""

    span_name = "openai.responses"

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
        _original = install(_PLAN) or None


def unpatch() -> None:
    global _original
    if _original is not None:
        uninstall(_original)
        _original = None
