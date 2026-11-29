"""The price of every model the benchmark runs, each with the provider's pricing page it was
read from and the date it was read. A model that is not here has no confirmed price, and
nothing is run or estimated for it."""

from __future__ import annotations

from pydantic import BaseModel

from steward.execution.policy import Usage


class Pricing(BaseModel):
    """Prices in dollars per million tokens. Cached input is billed at its own rate. Where a
    request with more than `long_above` prompt tokens pays the `long` prices, a usage whose
    largest request was over it is priced at those throughout: an upper bound, since the
    tier is set request by request."""

    prompt: float
    completion: float
    cached: float | None = None
    cache_write: float | None = None
    long_above: int | None = None
    long: Pricing | None = None

    def cost(self, usage: Usage) -> float:
        long, above = self.long, self.long_above
        if long is not None and above is not None and usage.largest_prompt_tokens > above:
            return long.cost(usage)
        cached_price = self.prompt if self.cached is None else self.cached
        write_price = self.prompt if self.cache_write is None else self.cache_write
        fresh = usage.prompt_tokens - usage.cached_tokens - usage.cache_write_tokens
        dollars = (
            fresh * self.prompt
            + usage.cached_tokens * cached_price
            + usage.cache_write_tokens * write_price
            + usage.completion_tokens * self.completion
        )
        return dollars / 1_000_000


OPENAI = "https://developers.openai.com/api/docs/pricing"
ANTHROPIC = "https://platform.claude.com/docs/en/about-claude/pricing"
GOOGLE = "https://aistudio.google.com/docs/pricing"
META = "https://dev.meta.ai/docs/pricing-rate-limits"
TINKER = "https://thinkingmachines.ai/tinker/pricing/"
RIVER = "https://river.ai/pricing"
HUMANSAND = "https://ampersand.humansand.ai"
LOCAL = "local://vllm"
LOOKED_UP = "2026-11-27"
OPEN_WEIGHT_LOOKED_UP = "2026-12-12"
OPENAI_LONG = 272_000


class Price(BaseModel):
    pricing: Pricing
    source: str
    looked_up: str = LOOKED_UP


class UnpricedModelError(KeyError):
    def __str__(self) -> str:
        return (
            f"{self.args[0]} has no price confirmed from its provider's pricing page; add it "
            "to PRICES in steward/prices.py first"
        )


def openai(prompt: float, cached: float, write: float, completion: float, long: Pricing) -> Price:
    pricing = Pricing(
        prompt=prompt,
        cached=cached,
        cache_write=write,
        completion=completion,
        long_above=OPENAI_LONG,
        long=long,
    )
    return Price(pricing=pricing, source=OPENAI)


def openai_long(prompt: float, cached: float, completion: float) -> Pricing:
    # The guide's rule: a write costs 1.25 times the uncached input price.
    return Pricing(prompt=prompt, cached=cached, cache_write=1.25 * prompt, completion=completion)


def plain(
    source: str,
    prompt: float,
    cached: float,
    completion: float,
    looked_up: str = LOOKED_UP,
) -> Price:
    return Price(
        pricing=Pricing(prompt=prompt, cached=cached, completion=completion),
        source=source,
        looked_up=looked_up,
    )


# Dollars per million tokens. Every provider bills reasoning and thinking tokens as output.
# Anthropic cache writes are the 5-minute ones the policies ask for. Gemini caches implicitly,
# with no write or storage charge; Carbon and Argon are at the prices from 2026-12-01.
PRICES: dict[str, Price] = {
    "gpt-6-luna": openai(0.10, 0.01, 0.125, 0.50, openai_long(0.20, 0.02, 0.75)),
    "gpt-6.1-terra": openai(1.00, 0.05, 1.25, 5.00, openai_long(2.00, 0.10, 7.50)),
    "gpt-6.2-sol": openai(2.00, 0.10, 2.50, 10.00, openai_long(4.00, 0.20, 15.00)),
    "gpt-6.2-astra": openai(8.00, 0.40, 10.00, 40.00, openai_long(16.00, 0.80, 60.00)),
    "gpt-5.6-luna": openai(0.20, 0.02, 0.25, 1.20, openai_long(0.40, 0.04, 1.80)),
    "gpt-5-mini": plain(OPENAI, 0.25, 0.025, 2.00),
    "claude-opus-5-5": Price(
        pricing=Pricing(prompt=4.00, cached=0.20, cache_write=5.00, completion=20.00),
        source=ANTHROPIC,
    ),
    "claude-fable-5-2": Price(
        pricing=Pricing(prompt=8.00, cached=0.20, cache_write=10.00, completion=40.00),
        source=ANTHROPIC,
    ),
    "claude-sonnet-5-5": Price(
        pricing=Pricing(prompt=2.00, cached=0.10, cache_write=2.50, completion=10.00),
        source=ANTHROPIC,
    ),
    "claude-haiku-5-5": Price(
        pricing=Pricing(
            prompt=0.10,
            cached=0.01,
            cache_write=0.125,
            completion=0.50,
            long_above=100_000,
            long=Pricing(prompt=0.50, cached=0.05, cache_write=0.625, completion=2.50),
        ),
        source=ANTHROPIC,
    ),
    "gemini-4-carbon": plain(GOOGLE, 4.00, 0.20, 20.00),
    "gemini-4-argon": plain(GOOGLE, 4.00, 0.20, 20.00),
    "gemini-4-neon": plain(GOOGLE, 3.00, 0.15, 15.00),
    "gemini-4-hydrogen": plain(GOOGLE, 1.50, 0.075, 7.50),
    "muse-wonder-1.0": plain(META, 4.00, 0.20, 20.00),
    "muse-spark-1.3": plain(META, 1.25, 0.15, 4.25),
    "muse-ember-1.0": Price(
        pricing=Pricing(
            prompt=0.10,
            cached=0.004,
            completion=0.50,
            long_above=200_000,
            long=Pricing(prompt=0.30, cached=0.012, completion=1.50),
        ),
        source=META,
    ),
    # River AI open-weight inference API.
    "kimi-k3.1-pro": plain(RIVER, 2.00, 0.20, 10.00, OPEN_WEIGHT_LOOKED_UP),
    "deepseek-v4.1-flash": plain(RIVER, 0.12, 0.0024, 0.48, OPEN_WEIGHT_LOOKED_UP),
    "glm-5.3-flash": plain(RIVER, 0.12, 0.024, 0.40, OPEN_WEIGHT_LOOKED_UP),
    "glm-5.3": plain(RIVER, 1.12, 0.13, 3.52, OPEN_WEIGHT_LOOKED_UP),
    "qwen3.8-27b": plain(RIVER, 0.10, 0.02, 2.00, OPEN_WEIGHT_LOOKED_UP),
    # Tinker Serving / Sampling API.
    "inkling-2-mini-free": plain(TINKER, 0.00, 0.00, 0.00, OPEN_WEIGHT_LOOKED_UP),
    "inkling-2-mini": plain(TINKER, 0.15, 0.015, 0.50, OPEN_WEIGHT_LOOKED_UP),
    "inkling-2-small": plain(TINKER, 0.30, 0.03, 1.00, OPEN_WEIGHT_LOOKED_UP),
    "tinker-deepseek-v4.1-flash-1017": plain(TINKER, 0.35, 0.035, 1.40, OPEN_WEIGHT_LOOKED_UP),
    "tinker-qwen4-35b-a3b": plain(TINKER, 0.12, 0.012, 0.96, OPEN_WEIGHT_LOOKED_UP),
    "tinker-qwen3.6-35b-a3b": plain(TINKER, 0.45, 0.09, 1.335, OPEN_WEIGHT_LOOKED_UP),
    "tinker-gpt-oss-120b": plain(TINKER, 0.33, 0.066, 0.84, OPEN_WEIGHT_LOOKED_UP),
    "tinker-nemotron-3.5-lightning-30b": plain(TINKER, 0.184, 0.0368, 0.495, OPEN_WEIGHT_LOOKED_UP),
    "tinker-kimi-k3.1-pro": plain(TINKER, 4.00, 0.80, 15.00, OPEN_WEIGHT_LOOKED_UP),
    # Local vLLM server (e.g. CMU brisket GPUs).
    "vllm-qwen3.5-4b": plain(LOCAL, 0.00, 0.00, 0.00, OPEN_WEIGHT_LOOKED_UP),
    "vllm-qwen3.5-9b": plain(LOCAL, 0.00, 0.00, 0.00, OPEN_WEIGHT_LOOKED_UP),
    "vllm-qwen4-35b-a3b": plain(LOCAL, 0.00, 0.00, 0.00, OPEN_WEIGHT_LOOKED_UP),
    "vllm-qwen3.8-27b": plain(LOCAL, 0.00, 0.00, 0.00, OPEN_WEIGHT_LOOKED_UP),
    # humans& native Responses API.
    "ampersand-v0.1": plain(HUMANSAND, 1.00, 0.20, 5.20, OPEN_WEIGHT_LOOKED_UP),
}


def pricing_of(model: str) -> Pricing:
    if model not in PRICES:
        raise UnpricedModelError(model)
    return PRICES[model].pricing
