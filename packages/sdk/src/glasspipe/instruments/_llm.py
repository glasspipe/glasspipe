"""Records calls to AI clients. Shared by the OpenAI and Anthropic patches.

Each provider supplies a "reader" that turns its own reply format into a Reply.
Everything here follows one rule: if recording goes wrong, the user's call
carries on exactly as if GlassPipe were not there.
"""
import functools
import importlib
import json
import sys
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from glasspipe import pricing, storage
from glasspipe.trace import _current_run_id, _current_span_id, _new_id, _outcome, _safe_write

# Set while a client call is being recorded. Some client methods call others,
# and the same request must not be recorded (and paid for) twice.
_current_call: ContextVar[Any] = ContextVar("glasspipe_llm_call", default=None)

_RAW_HEADER = "x-stainless-raw-response"


@dataclass
class Reply:
    """What a model answered, in the same form for every provider.

    None means the provider did not say.
    """

    model: str | None = None
    text: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
    thinking: str | None = None
    refusal: str | None = None
    stop_reason: str | None = None
    input_tokens: int | None = None        # the whole prompt, cached parts included
    output_tokens: int | None = None
    cached_tokens: int | None = None       # part of the prompt read from the cache
    cache_write_tokens: int | None = None  # part of the prompt saved to the cache
    cache_write_long_tokens: int | None = None
    reasoning_tokens: int | None = None
    service_tier: str | None = None
    us_only: bool = False
    web_searches: int | None = None
    error: str | None = None               # the reply itself reports a failure

    def output(self) -> dict:
        out: dict[str, Any] = {"text": self.text}
        for key in ("tool_calls", "thinking", "refusal"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out

    def cost(self) -> float | None:
        return pricing.cost_usd(
            self.model,
            self.input_tokens,
            self.output_tokens,
            cached_tokens=self.cached_tokens,
            cache_write_tokens=self.cache_write_tokens,
            cache_write_long_tokens=self.cache_write_long_tokens,
            service_tier=self.service_tier,
            us_only=self.us_only,
            web_searches=self.web_searches,
        )


# --- small helpers for the readers -----------------------------------------

def get(obj, *path):
    """Follow a path through objects or dicts; None if any part is missing."""
    for key in path:
        if obj is None:
            return None
        obj = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
    return obj


def count(obj, *path) -> int | None:
    value = get(obj, *path)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def words(obj, *path) -> str | None:
    value = get(obj, *path)
    return value if isinstance(value, str) else None


def items(obj, *path) -> list:
    value = get(obj, *path)
    return list(value) if isinstance(value, (list, tuple)) else []


def tool_call(name, arguments, call_id=None, by_provider: bool = False) -> dict:
    """One tool request. Arguments arrive as JSON text or as an object."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            pass  # cut off or plain text: keep what we have
    call = {"id": call_id, "name": name, "arguments": arguments}
    if by_provider:
        call["run_by_provider"] = True
    return call


# Settings worth keeping: they change the answer, its length or its price.
# Only these are saved, so keys and personal details in a request never are.
_SETTINGS = (
    "temperature", "top_p", "top_k", "max_tokens", "max_completion_tokens", "max_output_tokens",
    "reasoning_effort", "reasoning", "thinking", "output_config", "verbosity", "seed", "stop",
    "stop_sequences", "n", "frequency_penalty", "presence_penalty", "tool_choice", "parallel_tool_calls",
    "service_tier", "speed",
)


def _is_set(value) -> bool:
    # The clients mark an option that was left out with one of these objects.
    return value is not None and type(value).__name__ not in ("NotGiven", "Omit")


def _settings(kwargs: dict) -> dict:
    settings = {key: kwargs[key] for key in _SETTINGS if _is_set(kwargs.get(key))}
    names = [
        words(tool, "name") or words(tool, "function", "name") or words(tool, "custom", "name") or words(tool, "type")
        for tool in items(kwargs, "tools")
    ]
    if any(names):
        settings["tools"] = [name for name in names if name]
    return settings


# --- one recorded call -----------------------------------------------------

class Call:
    def __init__(self, reader, client, kwargs: dict) -> None:
        self.reader = reader
        self.kwargs = kwargs
        # What to send. The same, except that a stream may need to ask for its
        # token counts; see ChatReader.also_send.
        extra = _quietly(reader.also_send, client, kwargs) if _raw_kind(kwargs) is None else None
        self.asked_for_usage = bool(extra)
        self.to_send = {**kwargs, **extra} if extra else kwargs
        self.settings = _quietly(_settings, kwargs)
        self.retries = 0
        self.is_stream = bool(kwargs.get("stream"))
        self.span_id = _new_id()
        self.run_id = _current_run_id.get()
        self.parent_span_id = _current_span_id.get()
        # Saved now, because the program may change the list before the reply ends.
        _safe_write(
            storage.write_span_start,
            self.span_id, self.run_id, self.parent_span_id, "llm", reader.span_name,
            reader.prompt(kwargs),
        )
        self.started = time.monotonic()

    def elapsed_ms(self) -> float:
        return round((time.monotonic() - self.started) * 1000, 2)

    def enter(self) -> None:
        self._outer_call = _current_call.get()
        _current_call.set(self)
        _current_span_id.set(self.span_id)

    def leave(self) -> None:
        _current_call.set(self._outer_call)
        _current_span_id.set(self.parent_span_id)

    def returned(self, response) -> None:
        from glasspipe.instruments._streams import follow

        reply = Reply()  # saved empty if the real one cannot be read
        followed = False
        self._retries_from(response)
        try:
            response = _open_raw_response(self.kwargs, response)
            if self.is_stream:
                followed = follow(self, response)
            elif response is not None:
                reply = self.reader.read(response)
        finally:
            if not followed:
                self.save(reply)

    def failed(self, exc: BaseException) -> None:
        self._retries_from(getattr(exc, "response", None))
        self.save(Reply(), *_outcome(exc), details=self.error_details(exc))

    @staticmethod
    def error_details(exc: BaseException) -> dict:
        return {"error_type": type(exc).__name__, "error_status": count(exc, "status_code")}

    def _retries_from(self, response) -> None:
        """Older clients do not let us count retries as they happen, but note
        the number on the request itself."""
        if self.retries:
            return
        try:
            for source in (response, get(response, "response"), get(response, "http_response")):
                headers = get(source, "request", "headers")
                noted = get(headers, "get") if not isinstance(headers, dict) else headers.get
                value = noted("x-stainless-retry-count") if callable(noted) else None
                if isinstance(value, str) and value.isdigit():
                    self.retries = int(value)
                    return
        except Exception:
            pass  # only a detail, never worth a warning

    def save(
        self, reply: Reply, status: str = "ok", error_message: str | None = None,
        *, ended_at=None, latency_ms: float | None = None, details: dict | None = None,
    ) -> None:
        asked_for = self.kwargs.get("model")
        reply.model = reply.model or (asked_for if isinstance(asked_for, str) else "unknown")
        if status == "ok" and reply.error:
            status, error_message = "error", reply.error
        metadata: dict[str, Any] = {
            "model": reply.model,
            "prompt_tokens": reply.input_tokens,
            "completion_tokens": reply.output_tokens,
            "latency_ms": self.elapsed_ms() if latency_ms is None else latency_ms,
            "cost_usd": reply.cost(),
        }
        if self.is_stream:
            metadata["stream"] = True
        metadata.update({k: v for k, v in (details or {}).items() if v is not None})
        for key in ("stop_reason", "cached_tokens", "cache_write_tokens", "reasoning_tokens"):
            if getattr(reply, key):
                metadata[key] = getattr(reply, key)
        if self.retries:
            metadata["retries"] = self.retries
        if self.settings:
            metadata["settings"] = self.settings
        if reply.service_tier not in (None, "default", "standard", "auto"):
            metadata["service_tier"] = reply.service_tier
        _safe_write(
            storage.write_span_end,
            self.span_id, status, None, reply.output(), metadata, error_message, ended_at,
        )


def _raw_kind(kwargs: dict):
    headers = kwargs.get("extra_headers")
    if not isinstance(headers, dict):
        return None
    return next((v for k, v in headers.items() if str(k).lower() == _RAW_HEADER), None)


def _open_raw_response(kwargs: dict, response):
    """client.x.with_raw_response gives a wrapper around the reply. Look inside.

    Returns None if the reply has not been downloaded yet
    (with_streaming_response): reading it here would take it from the user.
    """
    kind = _raw_kind(kwargs)
    if kind is None:
        return response
    if kind == "stream" or not callable(getattr(response, "parse", None)):
        return None
    parsed = response.parse()  # the client remembers this, so the user gets the same object
    if hasattr(parsed, "__await__"):
        parsed.close()
        return None
    return parsed


_warned: set[str] = set()


def _quietly(fn, *args):
    """Run one of our own functions. If it fails, say so once and carry on."""
    try:
        return fn(*args)
    except Exception as exc:
        problem = f"{type(exc).__name__}: {exc}"
        if problem not in _warned:
            _warned.add(problem)
            print(f"glasspipe warning: could not record an AI call in full ({problem})", file=sys.stderr)
        return None


def _start(reader, client, kwargs) -> Call | None:
    if _current_run_id.get() is None or _current_call.get() is not None:
        return None
    return _quietly(Call, reader, client, kwargs)


def record_sync(original, reader):
    @functools.wraps(original, updated=())
    def wrapper(self, *args, **kwargs):
        call = _start(reader, self, kwargs)
        if call is None:
            return original(self, *args, **kwargs)
        call.enter()
        try:
            response = original(self, *args, **call.to_send)
        except BaseException as exc:
            call.leave()
            _quietly(call.failed, exc)
            raise
        call.leave()
        _quietly(call.returned, response)
        return response

    return wrapper


def record_async(original, reader):
    @functools.wraps(original, updated=())
    async def wrapper(self, *args, **kwargs):
        call = _start(reader, self, kwargs)
        if call is None:
            return await original(self, *args, **kwargs)
        call.enter()
        try:
            response = await original(self, *args, **call.to_send)
        except BaseException as exc:
            call.leave()
            _quietly(call.failed, exc)
            raise
        call.leave()
        _quietly(call.returned, response)
        return response

    return wrapper


def record_stream_helper(original, reader):
    """For Anthropic's messages.stream(). It returns a manager that sends the
    request only when the program enters its ``with`` block, so that is the
    moment to record."""

    @functools.wraps(original, updated=())
    def wrapper(self, *args, **kwargs):
        manager = original(self, *args, **kwargs)
        if _current_run_id.get() is not None:
            _quietly(_record_manager, manager, reader, {**kwargs, "stream": True})
        return manager

    return wrapper


def _record_manager(manager, reader, kwargs) -> None:
    name = next(k for k in vars(manager) if k.endswith("__api_request"))
    request = getattr(manager, name)
    if callable(request):
        send = record_sync(lambda self, **_: request(), reader)
        setattr(manager, name, lambda: send(None, **kwargs))
        return

    async def wait_for(self, **_):
        return await request

    setattr(manager, name, _Awaitable(lambda: record_async(wait_for, reader)(None, **kwargs)))


class _Awaitable:
    """A request that starts when awaited, and does not complain if it never is."""

    def __init__(self, start) -> None:
        self._start = start

    def __await__(self):
        return self._start().__await__()


# --- switching recording on and off ----------------------------------------

def install(plan) -> list[tuple]:
    """Replace client methods. ``plan`` lists (module, class, method, wrap, reader);
    whatever this version of the client does not have is skipped. Returns what is
    needed to undo it."""
    replaced = []
    for module_name, class_name, method, wrap, reader in plan:
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        owner = getattr(module, class_name, None)
        original = getattr(owner, method, None)
        if original is None:
            continue
        setattr(owner, method, wrap(original, reader))
        replaced.append((owner, method, original))
    return replaced


def count_retries(package: str, replaced: list[tuple]) -> None:
    """The clients quietly try again after some errors, which makes a call slow
    without saying why. Count those attempts where the client waits for them."""

    def counting(original, _reader):
        @functools.wraps(original)
        def wrapper(self, *args, **kwargs):
            call = _current_call.get()
            if call is not None:
                call.retries += 1
            return original(self, *args, **kwargs)
        return wrapper

    replaced += install([
        (f"{package}._base_client", class_name, "_sleep_for_retry", counting, None)
        for class_name in ("SyncAPIClient", "AsyncAPIClient")
    ])


def uninstall(replaced: list[tuple]) -> None:
    for owner, method, original in reversed(replaced):
        setattr(owner, method, original)
