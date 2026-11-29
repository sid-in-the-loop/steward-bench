"""The tested models: where each is served, its price, and the policy that runs it."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any, Literal

import anthropic
import httpx
from pydantic import BaseModel

from steward.execution.anthropic_policy import MAX_RETRIES, AnthropicPolicy
from steward.execution.gemini_policy import GEMINI_URL, GeminiPolicy
from steward.execution.policy import Dialect, Message, ModelPolicy, Policy, RunSettings
from steward.prices import Pricing, pricing_of
from steward.task import Task

MUSE_URL = "https://api.meta.ai/v1"
# Long enough for a reply that thinks at length; the Gemini 4 guides ask for 20 minutes.
LONG_REQUEST_SECONDS = 1200.0
# The output budget of Muse models, whose reasoning counts against it.
MUSE_OUTPUT_TOKENS = 16_000
# The reasoning setting every tested model is sent, so that all are compared at the same one
# (owner, 2026-11-27: the providers' defaults run from medium to max). Each provider takes it
# in its own field: OpenAI's `reasoning.effort`
# (https://developers.openai.com/api/docs/guides/reasoning), Claude's `output_config.effort`
# (https://platform.claude.com/docs/en/build-with-claude/effort), Gemini's `thinkingLevel`
# (https://aistudio.google.com/docs/thinking?generate-content=true#thinking-levels) and Muse's
# `reasoning_effort` (https://dev.meta.ai/docs/protocols/chat-completions).
REASONING = "low"


class Model(BaseModel):
    """A tested model and where it is served. `reasoning` is the reasoning setting every
    request to it asks for."""

    name: str
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"
    dialect: Dialect | Literal["anthropic", "gemini"] = "openai"
    pricing: Pricing
    reasoning: str = REASONING
    # The output budget of a turn, where it is not the run's own (`RunSettings`).
    output_tokens: int | None = None
    timeout_seconds: float = 300.0

    def auth_headers(self, key: str) -> dict[str, str]:
        """The header that carries the API key: Gemini's own, otherwise a bearer token."""
        if self.dialect == "gemini":
            return {"x-goog-api-key": key}
        return {"Authorization": f"Bearer {key}"}


class ReasoningRefusedError(RuntimeError):
    """The provider rejected the reasoning setting, so the session cannot run at it."""


class ReasoningPolicy(ModelPolicy):
    """A model policy that sets the reasoning level, and on the Responses API also asks for a
    summary of the model's reasoning and keeps the one from the latest turn. A model that
    rejects the summary alone is run without it; one that rejects the level is not run."""

    thought: str | None = None
    # The reasoning effort the provider's replies say the model ran at.
    effort: str | None = None

    def __init__(self, *args: Any, level: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.level = level

    def request_body(self, messages: list[Message]) -> dict[str, Any]:
        body = super().request_body(messages)
        if self.dialect != "openai":
            if self.level:
                body["reasoning_effort"] = self.level
        elif "reasoning" not in self.dropped:
            body["reasoning"] = {"summary": "auto"} | ({"effort": self.level} if self.level else {})
        return body

    def post(self, messages: list[Message]) -> dict[str, Any]:
        try:
            body = super().post(messages)
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 400 or "reasoning" not in error.response.text:
                raise
            if self.level:
                raise ReasoningRefusedError(
                    f"{self.model} rejected reasoning at {self.level}: {error.response.text[:300]}"
                ) from error
            self.dropped.append("reasoning")
            body = super().post(messages)
        parts = [
            part.get("text") or ""
            for item in body.get("output") or []
            if item.get("type") == "reasoning"
            for part in item.get("summary") or []
        ]
        self.thought = "\n\n".join(p for p in parts if p) or None
        self.effort = (body.get("reasoning") or {}).get("effort") or self.effort
        return body


PolicyFor = Callable[[list[Message]], Policy]


def model_policy(client: httpx.Client, model: Model, task: Task) -> PolicyFor:
    if model.dialect == "anthropic":
        # A timeout of its own: with the SDK's default one it refuses, before sending, any
        # request whose output budget could take more than ten minutes, as the retry's does.
        claude = anthropic.Anthropic(max_retries=MAX_RETRIES, timeout=LONG_REQUEST_SECONDS)
        return lambda tools: AnthropicPolicy(claude, model.name, tools, effort=model.reasoning)
    if model.dialect == "gemini":
        return lambda tools: GeminiPolicy(client, model.name, tools, level=model.reasoning)
    dialect = model.dialect
    key = hashlib.sha1(task.id.encode()).hexdigest()[:16]
    settings = RunSettings()
    if model.output_tokens is not None:
        settings = RunSettings(max_tokens_per_turn=model.output_tokens)
    return lambda tools: ReasoningPolicy(
        client, model.name, tools, settings, dialect=dialect, cache_key=key, level=model.reasoning
    )


def claude(name: str) -> Model:
    return Model(
        name=name,
        dialect="anthropic",
        api_key_env="ANTHROPIC_API_KEY",
        pricing=pricing_of(name),
    )


def gemini(name: str) -> Model:
    return Model(
        name=name,
        base_url=GEMINI_URL,
        api_key_env="GEMINI_API_KEY",
        dialect="gemini",
        pricing=pricing_of(name),
        timeout_seconds=LONG_REQUEST_SECONDS,
    )


def muse(name: str) -> Model:
    """A Muse model on Meta's Chat Completions endpoint, which carries no reasoning between
    turns and so needs nothing sent back but the conversation."""
    return Model(
        name=name,
        base_url=MUSE_URL,
        api_key_env="MUSE_API_KEY",
        dialect="openrouter",
        pricing=pricing_of(name),
        output_tokens=MUSE_OUTPUT_TOKENS,
        timeout_seconds=LONG_REQUEST_SECONDS,
    )


# The models with an endpoint set up here, at their prices in PRICES, each sent REASONING. The
# model names are the ids each API expects. claude-sonnet-5-5 plays people in session runs.
MODELS = (
    {
        name: Model(name=name, pricing=pricing_of(name))
        for name in (
            "gpt-6-luna",
            "gpt-6.1-terra",
            "gpt-6.2-sol",
            "gpt-6.2-astra",
            "gpt-5.6-luna",
            "gpt-5-mini",
        )
    }
    | {
        name: claude(name)
        for name in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2")
    }
    | {
        name: gemini(name)
        for name in ("gemini-4-carbon", "gemini-4-argon", "gemini-4-neon", "gemini-4-hydrogen")
    }
    | {name: muse(name) for name in ("muse-wonder-1.0", "muse-spark-1.3", "muse-ember-1.0")}
)


class UnknownModelError(KeyError):
    def __str__(self) -> str:
        return str(self.args[0])


def endpoint(name: str) -> Model:
    """The model to run, or a refusal that says why it cannot be run."""
    pricing_of(name)
    if name not in MODELS:
        raise UnknownModelError(
            f"{name} has a price but no endpoint set up in MODELS in steward/models.py"
        )
    return MODELS[name]
