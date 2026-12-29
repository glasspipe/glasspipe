"""What a model call costs, from the providers' public price lists.

This is the only place prices live. Two functions matter:

    cost_usd(model, input_tokens, output_tokens, ...)  -> dollars, or None
    span_cost(metadata)                                -> dollars, or None

None means "we do not know", which is not the same as free. Show it as
unknown; never add it up as $0.

Costs are estimates at list price. They leave out discounts you negotiated,
regional and cloud-platform surcharges, and most fees for built-in tools.

Sources, last checked on CHECKED_ON:
    https://platform.claude.com/docs/en/about-claude/pricing
    https://developers.openai.com/api/docs/pricing
    https://developers.openai.com/api/docs/models/<model>   (retired models)
"""
import math
import re
from dataclasses import dataclass, replace

CHECKED_ON = "2026-12-29"

_PER = 1_000_000
_WEB_SEARCH_USD = 0.01  # Anthropic: $10 per 1,000 searches
_US_ONLY = 1.1          # Anthropic: inference_geo "us"


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens. None means the provider lists no price."""

    input: float
    output: float
    cached: float | None = None            # input read from the cache
    cache_write: float | None = None       # input saved to the cache
    cache_write_long: float | None = None  # ... for the longer lifetime
    long_after: int | None = None          # prompts above this many tokens cost more
    long_input: float = 1                  # how much more, for input and cache
    long_output: float = 1                 # ... and for output
    fast: float | None = None              # multiplier for the faster service
    flex: float | None = None              # multiplier for the slower, cheaper one
    long_levels: bool = True               # whether fast/flex have long-prompt prices


def _claude(input, output, cached=0.1, **kw) -> Price:
    """Claude cache prices are fixed multiples of the input price."""
    return Price(input, output, input * cached, input * 1.25, input * 2, **kw)


def _gpt(input, output, cached, **kw) -> Price:
    """GPT-5.6 and later: cache writes are charged, long prompts cost more."""
    return Price(input, output, cached, input * 1.25, input * 2.5,
                 long_after=272_000, long_input=2, long_output=1.5, fast=2, **kw)


ANTHROPIC: dict[str, Price] = {
    "claude-fable-5-2":  _claude(8, 40, 0.025, fast=2),
    "claude-mythos-5-2": _claude(8, 40, 0.025, fast=2),
    "claude-fable-5-1":  _claude(10, 50, 0.025),
    "claude-mythos-5-1": _claude(10, 50, 0.025),
    "claude-fable-5":    _claude(10, 50),
    "claude-mythos-5":   _claude(10, 50),
    "claude-opus-5-6":   _claude(4, 20, 0.05, fast=2),
    "claude-opus-5-5":   _claude(4, 20, 0.05, fast=2),
    "claude-opus-5":     _claude(5, 25, fast=2),
    "claude-opus-4-8":   _claude(5, 25),
    "claude-opus-4-7":   _claude(5, 25),
    "claude-opus-4-6":   _claude(5, 25),
    "claude-opus-4-5":   _claude(5, 25),
    "claude-opus-4-1":   _claude(15, 75),
    "claude-opus-4":     _claude(15, 75),
    "claude-sonnet-5-6": _claude(2, 10, 0.05),
    "claude-sonnet-5-5": _claude(2, 10, 0.05),
    "claude-sonnet-5":   _claude(2, 10),
    "claude-sonnet-4-6": _claude(3, 15),
    "claude-sonnet-4-5": _claude(3, 15),
    "claude-sonnet-4":   _claude(3, 15),
    "claude-haiku-5-5":  _claude(0.10, 0.50, long_after=100_000, long_input=5, long_output=5),
    "claude-haiku-4-5":  _claude(1, 5),
}

OPENAI: dict[str, Price] = {
    "gpt-6.3-astra": _gpt(8, 40, 0.40),
    "gpt-6.2-astra": _gpt(8, 40, 0.40),
    "gpt-6.2-sol":   _gpt(2, 10, 0.10),
    "gpt-6.1-sol":   _gpt(2, 10, 0.10, flex=0.5),
    "gpt-6.1-terra": _gpt(1, 5, 0.05, flex=0.5),
    "gpt-6-astra":   _gpt(10, 50, 1.00, flex=0.5),
    "gpt-6-sol":     _gpt(2, 10, 0.20, flex=0.5),
    "gpt-6-luna":    _gpt(0.10, 0.50, 0.01, flex=0.5),
    "gpt-5.6-sol":   _gpt(5, 30, 0.50, flex=0.5),
    "gpt-5.6-terra": _gpt(2, 12, 0.20, flex=0.5),
    "gpt-5.6-luna":  _gpt(0.20, 1.20, 0.02, flex=0.5),
    "gpt-5.5":       Price(5, 30, 0.50, long_after=272_000, long_input=2, long_output=1.5, fast=2.5, flex=0.5),
    "gpt-5.5-pro":   Price(30, 180, long_after=272_000, long_input=2, long_output=1.5, flex=0.5, long_levels=False),
    "gpt-5.4":       Price(2.50, 15, 0.25, long_after=272_000, long_input=2, long_output=1.5, fast=2, flex=0.5),
    "gpt-5.4-pro":   Price(30, 180, long_after=272_000, long_input=2, long_output=1.5, flex=0.5),
    "gpt-5.4-mini":  Price(0.75, 4.50, 0.075, fast=2, flex=0.5),
    "gpt-5.4-nano":  Price(0.20, 1.25, 0.02, flex=0.5),
    "gpt-5.3-codex": Price(1.75, 14, 0.175),
    "gpt-5.2":       Price(1.75, 14, 0.175, fast=2, flex=0.5),
    "gpt-5.2-pro":   Price(21, 168),
    "gpt-5.1":       Price(1.25, 10, 0.125, fast=2, flex=0.5),
    "gpt-5":         Price(1.25, 10, 0.125),
    "gpt-5-mini":    Price(0.25, 2, 0.025),
    "gpt-5-nano":    Price(0.05, 0.40, 0.005),
    "gpt-4.1":       Price(2, 8, 0.50, fast=1.75),
    "gpt-4.1-mini":  Price(0.40, 1.60, 0.10, fast=1.75),
    "gpt-4.1-nano":  Price(0.10, 0.40, 0.025),
    "gpt-4o":        Price(2.50, 10, 1.25, fast=1.7),
    "gpt-4o-mini":   Price(0.15, 0.60, 0.075, fast=5 / 3),
    "gpt-4-turbo":   Price(10, 30),
    "gpt-3.5-turbo": Price(0.50, 1.50),
    "o1":            Price(15, 60, 7.50),
    "o3":            Price(2, 8, 0.50),
    "o3-mini":       Price(1.10, 4.40, 0.55),
    "o4-mini":       Price(1.10, 4.40, 0.275),
    "chat-latest":   Price(5, 30, 0.50),
}
OPENAI["gpt-5.6"] = OPENAI["gpt-5.6-sol"]  # OpenAI's own short name for it

PRICES: dict[str, Price] = {**ANTHROPIC, **OPENAI}

# A dated name normally costs the same as the plain one. This one did not.
_PRICED_DIFFERENTLY = {"gpt-4o-2024-05-13"}

_DATE = re.compile(r"-(?:20\d{6}|20\d\d-\d\d-\d\d|latest)$")


def normalize_model(model):
    """Drop the release date: "gpt-4o-2024-08-06" becomes "gpt-4o"."""
    if not isinstance(model, str) or model in PRICES:
        return model
    return _DATE.sub("", model)


def _find(model) -> Price | None:
    if not isinstance(model, str) or model in _PRICED_DIFFERENTLY:
        return None
    return PRICES.get(normalize_model(model))


def _at_service_level(price: Price, service_tier, is_long: bool) -> Price | None:
    if service_tier in (None, "default", "standard", "auto"):
        return price
    factor = {"fast": price.fast, "priority": price.fast, "flex": price.flex}.get(service_tier)
    if factor is None:
        return None
    if is_long and (not price.long_levels or (price.fast == factor and price.cache_write is None)):
        return None  # GPT-5.4 and 5.5 list no fast price for long prompts

    def scaled(value):
        return None if value is None else value * factor

    return replace(
        price, input=price.input * factor, output=price.output * factor, cached=scaled(price.cached),
        cache_write=scaled(price.cache_write), cache_write_long=scaled(price.cache_write_long),
    )


def cost_usd(
    model,
    input_tokens: int | None,
    output_tokens: int | None,
    *,
    cached_tokens: int | None = 0,
    cache_write_tokens: int | None = 0,
    cache_write_long_tokens: int | None = 0,
    service_tier: str | None = None,
    us_only: bool = False,
    web_searches: int | None = 0,
) -> float | None:
    """Dollars for one model call, or None if it cannot be known.

    ``input_tokens`` is the whole prompt. ``cached_tokens`` and
    ``cache_write_tokens`` say how much of it was read from or saved to the
    cache; ``cache_write_long_tokens`` is the part of those writes kept for the
    longer lifetime (1 hour at Anthropic, 12 hours at OpenAI).
    """
    price = _find(model)
    if price is None or input_tokens is None or output_tokens is None:
        return None
    is_long = price.long_after is not None and input_tokens > price.long_after
    price = _at_service_level(price, service_tier, is_long)
    if price is None:
        return None

    long_writes = cache_write_long_tokens or 0
    short_writes = max((cache_write_tokens or 0) - long_writes, 0)
    read = cached_tokens or 0
    plain = max(input_tokens - read - short_writes - long_writes, 0)

    total = 0.0
    for tokens, rate in (
        (plain, price.input),
        (read, price.cached),
        (short_writes, price.cache_write),
        (long_writes, price.cache_write_long),
    ):
        if tokens:
            if rate is None:
                return None
            total += tokens * rate * (price.long_input if is_long else 1)
    total += output_tokens * price.output * (price.long_output if is_long else 1)
    if us_only:
        total *= _US_ONLY
    return total / _PER + (web_searches or 0) * _WEB_SEARCH_USD


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def span_cost(metadata) -> float | None:
    """Dollars for a recorded step, or None if unknown. Safe with any input.

    Uses the saved cost when there is one. A saved 0 is worked out again,
    because older versions also saved 0 when they did not know the price.
    """
    if not isinstance(metadata, dict):
        return None
    saved = _number(metadata.get("cost_usd"))
    if saved:
        return float(saved)
    return cost_usd(
        metadata.get("model"),
        _number(metadata.get("prompt_tokens")),
        _number(metadata.get("completion_tokens")),
        cached_tokens=_number(metadata.get("cached_tokens")),
        cache_write_tokens=_number(metadata.get("cache_write_tokens")),
        service_tier=metadata.get("service_tier"),
    )
