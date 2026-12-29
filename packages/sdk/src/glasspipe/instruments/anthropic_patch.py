"""Monkey-patch for anthropic.resources.messages.Messages.create (sync only)."""
import time

from glasspipe.trace import _current_run_id, _current_span_id, _new_id, _safe_write
from glasspipe import pricing, storage

# The dashboard still imports these two names. Prices live in glasspipe.pricing.
_PRICING = {model: (price.input, price.output) for model, price in pricing.ANTHROPIC.items()}
_normalize_model = pricing.normalize_model

_original = None


def _make_wrapper(original):
    def wrapper(self, *args, **kwargs):
        if _current_run_id.get() is None:
            return original(self, *args, **kwargs)

        span_id = _new_id()
        run_id = _current_run_id.get()
        parent_span_id = _current_span_id.get()
        messages = kwargs.get("messages") or (args[0] if args else None)
        model = kwargs.get("model") or (args[1] if len(args) > 1 else "unknown")

        _safe_write(
            storage.write_span_start,
            span_id, run_id, parent_span_id, "llm", "anthropic.messages",
        )
        token = _current_span_id.set(span_id)
        t0 = time.monotonic()
        status = "ok"
        error_message = None
        response = None
        try:
            response = original(self, *args, **kwargs)
            return response
        except Exception as exc:
            status = "error"
            error_message = str(exc)
            raise
        finally:
            latency_ms = round((time.monotonic() - t0) * 1000, 2)
            _current_span_id.reset(token)

            input_tokens = 0
            output_tokens = 0
            output_text = None
            is_stream = kwargs.get("stream", False)
            if response is not None:
                try:
                    usage = response.usage
                    input_tokens = usage.input_tokens
                    output_tokens = usage.output_tokens
                    model = response.model or model
                    output_text = response.content[0].text
                except Exception:
                    pass

            meta = {
                "model": model,
                "prompt_tokens": input_tokens,
                "completion_tokens": output_tokens,
                "latency_ms": latency_ms,
                "cost_usd": pricing.cost_usd(model, input_tokens, output_tokens),
            }
            if is_stream:
                meta["stream"] = True

            _safe_write(
                storage.write_span_end,
                span_id,
                status,
                messages,
                {"text": output_text},
                meta,
                error_message,
            )

    return wrapper


def patch() -> None:
    global _original
    if _original is not None:
        return
    try:
        import anthropic.resources.messages as _mod
        _original = _mod.Messages.create
        _mod.Messages.create = _make_wrapper(_original)
    except ImportError:
        pass


def unpatch() -> None:
    global _original
    if _original is None:
        return
    try:
        import anthropic.resources.messages as _mod
        _mod.Messages.create = _original
        _original = None
    except ImportError:
        pass
