"""Costs must match the providers' price lists, or be unknown. Never a guess."""
import pytest

from glasspipe.pricing import CHECKED_ON, PRICES, cost_usd, span_cost

M = 1_000_000


@pytest.mark.parametrize("model, input_price, output_price", [
    # platform.claude.com/docs/en/about-claude/pricing
    ("claude-opus-4-5", 5, 25),
    ("claude-opus-4-5-20251101", 5, 25),
    ("claude-haiku-4-5-20251001", 1, 5),
    ("claude-sonnet-4-5-20250929", 3, 15),
    ("claude-opus-5-6", 4, 20),
    ("claude-sonnet-5-6", 2, 10),
    ("claude-fable-5-2", 8, 40),
    # developers.openai.com/api/docs/pricing
    ("gpt-4o-2024-08-06", 2.5, 10),
    ("gpt-4o-mini", 0.15, 0.6),
    ("gpt-4.1-mini-2025-04-14", 0.4, 1.6),
    ("o3-mini", 1.1, 4.4),
    ("gpt-5.4-mini-2026-03-17", 0.75, 4.5),
    ("chat-latest", 5, 30),
])
def test_list_prices(model, input_price, output_price):
    assert cost_usd(model, 100_000, 0) == pytest.approx(input_price / 10)
    assert cost_usd(model, 0, M) == pytest.approx(output_price)


@pytest.mark.parametrize("model", [
    None, "", 7, "llama-4", "gpt-4o-audio-preview", "claude-opus-9", "ft:gpt-4.1-mini:me::1",
    "gpt-4o-2024-05-13",  # this older snapshot had its own price
])
def test_an_unknown_model_has_an_unknown_cost(model):
    assert cost_usd(model, 100, 100) is None


def test_missing_token_counts_mean_an_unknown_cost():
    assert cost_usd("gpt-4o", None, 5) is None
    assert cost_usd("gpt-4o", 5, None) is None


def test_the_worked_example_from_anthropics_page():
    # 50,000 tokens in (40,000 read from cache) and 15,000 out on Opus 5.6.
    assert cost_usd("claude-opus-5-6", 50_000, 15_000, cached_tokens=40_000) == pytest.approx(0.348)


def test_cache_writes_cost_more_than_plain_input():
    assert cost_usd("claude-opus-4-5", 1000, 0, cache_write_tokens=1000) == pytest.approx(6.25 / 1000)
    assert cost_usd("claude-opus-4-5", 1000, 0, cache_write_tokens=1000, cache_write_long_tokens=400) \
        == pytest.approx((600 * 6.25 + 400 * 10) / M)
    assert cost_usd("gpt-6.2-sol", 3000, 0, cached_tokens=1000, cache_write_tokens=2000) \
        == pytest.approx((1000 * 0.10 + 2000 * 2.5) / M)


def test_cached_tokens_without_a_listed_price_are_unknown():
    assert cost_usd("gpt-5.5-pro", 100, 10, cached_tokens=50) is None


def test_long_prompts_use_the_long_prompt_price():
    assert cost_usd("claude-haiku-5-5", 100_000, 0) == pytest.approx(0.01)
    assert cost_usd("claude-haiku-5-5", 200_000, M) == pytest.approx(0.1 + 2.5)
    assert cost_usd("gpt-6.2-sol", 272_000, 0) == pytest.approx(0.544)
    assert cost_usd("gpt-6.2-sol", 300_000, M, cached_tokens=100_000) == pytest.approx(0.8 + 0.02 + 15)


def test_faster_and_slower_service_levels():
    assert cost_usd("claude-opus-5-5", 0, M, service_tier="fast") == 40
    assert cost_usd("gpt-4.1", 0, M, service_tier="priority") == 14
    assert cost_usd("gpt-5.5", 0, M, service_tier="fast") == 75
    assert cost_usd("gpt-5.4", 0, M, service_tier="flex") == 7.5
    assert cost_usd("gpt-4o", 0, M, service_tier="default") == 10
    assert cost_usd("claude-opus-5-5", 0, M, service_tier="standard") == 20
    # No price listed for the combination: unknown, not the normal price.
    assert cost_usd("claude-haiku-4-5", 0, M, service_tier="fast") is None
    assert cost_usd("gpt-4o", 0, M, service_tier="flex") is None
    assert cost_usd("gpt-6.2-sol", 0, M, service_tier="ultrafast") is None


def test_us_only_processing_and_web_searches():
    assert cost_usd("claude-opus-5-6", 0, M, us_only=True) == pytest.approx(22)
    assert cost_usd("claude-opus-5-6", 0, 0, web_searches=3) == pytest.approx(0.03)


def test_span_cost_prefers_what_was_recorded():
    meta = {"model": "gpt-4o", "prompt_tokens": 1000, "completion_tokens": 0}
    assert span_cost({**meta, "cost_usd": 0.5}) == 0.5
    assert span_cost(meta) == pytest.approx(0.0025)
    assert span_cost({**meta, "cached_tokens": 1000}) == pytest.approx(0.00125)


def test_span_cost_never_calls_an_unknown_cost_free():
    # Older versions saved 0.0 when they did not know the price.
    assert span_cost({"model": "llama-4", "prompt_tokens": 9, "completion_tokens": 9, "cost_usd": 0.0}) is None
    assert span_cost({"model": "gpt-4o", "prompt_tokens": None, "completion_tokens": None, "cost_usd": None}) is None
    for odd in (None, "text", [], {}, {"cost_usd": "abc"}, {"model": ["x"], "prompt_tokens": "9"}):
        assert span_cost(odd) is None


def test_the_price_list_is_complete_enough_to_use():
    assert CHECKED_ON
    for model, price in PRICES.items():
        assert price.input > 0 and price.output > 0, model


def test_the_dashboards_old_import_still_works():
    from glasspipe.instruments import anthropic_patch, openai_patch

    assert anthropic_patch._PRICING["claude-opus-4-5"] == (5, 25)
    assert openai_patch._PRICING["gpt-4o"] == (2.5, 10)
    assert anthropic_patch._normalize_model("claude-opus-4-5-20251101") == "claude-opus-4-5"
