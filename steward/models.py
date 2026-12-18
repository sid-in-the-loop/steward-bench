"""The tested models: where each is served, its price, and the policy that runs it."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Sequence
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
RIVER_URL = "https://api.river.ai/v1"
TINKER_URL = "https://tinker.thinkingmachines.dev/services/tinker-prod/oai/api/v1"
VLLM_URL = "http://127.0.0.1:8000/v1"
AMPERSAND_URL = "https://ampersand.humansand.ai/v1"
# Long enough for a reply that thinks at length; the Gemini 4 guides ask for 20 minutes.
LONG_REQUEST_SECONDS = 1200.0
# The output budget of chat-completions reasoning models whose thinking counts against max_tokens.
MUSE_OUTPUT_TOKENS = 16_000


class Model(BaseModel):
    """A tested model and where it is served. `reasoning` is the reasoning setting the
    session runs at (or the provider's default when `reasoning_effort` is unset)."""

    name: str
    # The model ID sent in API requests when it differs from the local slug `name`.
    api_model: str | None = None
    base_url: str = "https://api.openai.com/v1"
    base_url_env: str | None = None
    api_key_env: str = "OPENAI_API_KEY"
    dialect: Dialect | Literal["anthropic", "gemini"] = "openai"
    pricing: Pricing
    reasoning: str | None = None
    reasoning_effort: str | None = None
    # The output budget of a turn, where it is not the run's own (`RunSettings`).
    output_tokens: int | None = None
    timeout_seconds: float = 300.0
    drop_parameters: tuple[str, ...] = ()

    @property
    def wire_name(self) -> str:
        return self.api_model or self.name

    def auth_headers(self, key: str) -> dict[str, str]:
        """The header that carries the API key: Gemini's own, otherwise a bearer token."""
        if self.dialect == "gemini":
            return {"x-goog-api-key": key}
        if not key:
            return {}
        return {"Authorization": f"Bearer {key}"}


class ReasoningPolicy(ModelPolicy):
    """A model policy that also sends any configured reasoning effort and asks for a
    reasoning summary on Responses endpoints. A model that rejects the request runs without it."""

    thought: str | None = None
    # The reasoning effort the provider's replies say the model ran at.
    effort: str | None = None

    def __init__(
        self,
        client: httpx.Client,
        model: str,
        tools: list[Message],
        settings: RunSettings | None = None,
        provider: str | None = None,
        dialect: Dialect = "openrouter",
        cache_key: str | None = None,
        initial_drops: Sequence[str] = (),
        reasoning_effort: str | None = None,
    ) -> None:
        super().__init__(
            client,
            model,
            tools,
            settings,
            provider=provider,
            dialect=dialect,
            cache_key=cache_key,
            initial_drops=initial_drops,
        )
        self.reasoning_effort = reasoning_effort

    def request_body(self, messages: list[Message]) -> dict[str, Any]:
        body = super().request_body(messages)
        if self.dialect == "openai" and "reasoning" not in self.dropped:
            reasoning: dict[str, str] = {"summary": "auto"}
            if self.reasoning_effort is not None:
                reasoning["effort"] = self.reasoning_effort
            body["reasoning"] = reasoning
        elif (
            self.dialect == "openrouter"
            and self.reasoning_effort is not None
            and "reasoning_effort" not in self.dropped
        ):
            body["reasoning_effort"] = self.reasoning_effort
        return body

    def post(self, messages: list[Message]) -> dict[str, Any]:
        try:
            body = super().post(messages)
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 400 or "reasoning" not in error.response.text:
                raise
            self.dropped.append("reasoning")
            body = super().post(messages)
        parts = [
            part.get("text") or ""
            for item in body.get("output") or []
            if item.get("type") == "reasoning"
            for part in item.get("summary") or []
        ]
        self.thought = "\n\n".join(p for p in parts if p) or None
        if self.dialect == "openai":
            self.effort = (
                (body.get("reasoning") or {}).get("effort") or self.reasoning_effort or self.effort
            )
        elif self.reasoning_effort is not None and "reasoning_effort" not in self.dropped:
            self.effort = self.reasoning_effort
        return body


PolicyFor = Callable[[list[Message]], Policy]


def model_policy(client: httpx.Client, model: Model, task: Task) -> PolicyFor:
    if model.dialect == "anthropic":
        # A timeout of its own: with the SDK's default one it refuses, before sending, any
        # request whose output budget could take more than ten minutes, as the retry's does.
        claude = anthropic.Anthropic(max_retries=MAX_RETRIES, timeout=LONG_REQUEST_SECONDS)
        return lambda tools: AnthropicPolicy(claude, model.name, tools)
    if model.dialect == "gemini":
        return lambda tools: GeminiPolicy(client, model.name, tools)
    dialect = model.dialect
    key = hashlib.sha1(task.id.encode()).hexdigest()[:16]
    settings = RunSettings()
    if model.output_tokens is not None:
        settings = RunSettings(max_tokens_per_turn=model.output_tokens)
    return lambda tools: ReasoningPolicy(
        client,
        model.wire_name,
        tools,
        settings,
        dialect=dialect,
        cache_key=key,
        initial_drops=model.drop_parameters,
        reasoning_effort=model.reasoning_effort,
    )


def claude(name: str, reasoning: str) -> Model:
    return Model(
        name=name,
        dialect="anthropic",
        api_key_env="ANTHROPIC_API_KEY",
        pricing=pricing_of(name),
        reasoning=reasoning,
    )


def gemini(name: str, reasoning: str) -> Model:
    return Model(
        name=name,
        base_url=GEMINI_URL,
        api_key_env="GEMINI_API_KEY",
        dialect="gemini",
        pricing=pricing_of(name),
        reasoning=reasoning,
        timeout_seconds=LONG_REQUEST_SECONDS,
    )


def muse(name: str, reasoning: str, effort: str | None = None) -> Model:
    """A Muse model on Meta's Chat Completions endpoint, which carries no reasoning between
    turns and so needs nothing sent back but the conversation. With `effort` the request sets
    that reasoning effort; without it the model reasons at its provider's default."""
    return Model(
        name=name,
        base_url=MUSE_URL,
        api_key_env="MUSE_API_KEY",
        dialect="openrouter",
        pricing=pricing_of(name),
        reasoning=effort or reasoning,
        reasoning_effort=effort,
        output_tokens=MUSE_OUTPUT_TOKENS,
        timeout_seconds=LONG_REQUEST_SECONDS,
    )


def river(name: str, api_model: str, reasoning: str | None = "low") -> Model:
    """An open-weight model served on River AI's OpenAI-compatible Chat Completions endpoint."""
    return Model(
        name=name,
        api_model=api_model,
        base_url=RIVER_URL,
        base_url_env="RIVER_BASE_URL",
        api_key_env="RIVER_API_KEY",
        dialect="openrouter",
        pricing=pricing_of(name),
        reasoning=reasoning,
        reasoning_effort=reasoning,
        output_tokens=MUSE_OUTPUT_TOKENS,
        timeout_seconds=LONG_REQUEST_SECONDS,
    )


def tinker(name: str, api_model: str, reasoning: str | None = "low") -> Model:
    """An open-weight model served on Thinking Machines' Tinker OpenAI-compatible endpoint."""
    return Model(
        name=name,
        api_model=api_model,
        base_url=TINKER_URL,
        base_url_env="TINKER_BASE_URL",
        api_key_env="TINKER_API_KEY",
        dialect="openrouter",
        pricing=pricing_of(name),
        reasoning=reasoning,
        reasoning_effort=reasoning,
        output_tokens=MUSE_OUTPUT_TOKENS,
        timeout_seconds=LONG_REQUEST_SECONDS,
    )


def vllm(name: str, api_model: str, reasoning: str | None = "low") -> Model:
    """A locally served vLLM model (override endpoint via VLLM_BASE_URL)."""
    return Model(
        name=name,
        api_model=api_model,
        base_url=VLLM_URL,
        base_url_env="VLLM_BASE_URL",
        api_key_env="VLLM_API_KEY",
        dialect="openrouter",
        pricing=pricing_of(name),
        reasoning=reasoning,
        reasoning_effort=reasoning,
        output_tokens=MUSE_OUTPUT_TOKENS,
        timeout_seconds=LONG_REQUEST_SECONDS,
    )


def ampersand(name: str, reasoning: str = "low") -> Model:
    """humans& Ampersand served over its native Responses endpoint (no prompt_cache_retention)."""
    return Model(
        name=name,
        base_url=AMPERSAND_URL,
        base_url_env="AMPERSAND_BASE_URL",
        api_key_env="AMPERSAND_API_KEY",
        dialect="openai",
        pricing=pricing_of(name),
        reasoning=reasoning,
        reasoning_effort=reasoning,
        output_tokens=MUSE_OUTPUT_TOKENS,
        timeout_seconds=LONG_REQUEST_SECONDS,
        drop_parameters=("prompt_cache_retention",),
    )


# The models with an endpoint set up here, at their prices in PRICES. Each runs at its
# provider's default reasoning, given as the provider's documentation states it: Claude's
# effort (https://platform.claude.com/docs/en/build-with-claude/effort), Gemini's thinking
# level (https://aistudio.google.com/docs/thinking?generate-content=true#thinking-levels) and
# Muse's reasoning effort (https://dev.meta.ai/docs/protocols/chat-completions) and OpenAI's
# effort (https://developers.openai.com/api/docs/models), which its replies also report. The model
# names are the ids each API expects. claude-sonnet-5-5 plays people in session runs.
MODELS = (
    {
        name: Model(name=name, pricing=pricing_of(name), reasoning=reasoning)
        for name, reasoning in [
            ("gpt-6-luna", "medium"),
            ("gpt-6.1-terra", "medium"),
            ("gpt-6.2-sol", None),
            ("gpt-5.6-luna", None),
            ("gpt-5-mini", None),
        ]
    }
    | {
        "claude-haiku-5-5": claude("claude-haiku-5-5", "medium"),
        "claude-sonnet-5-5": claude("claude-sonnet-5-5", "high"),
        "claude-opus-5-5": claude("claude-opus-5-5", "medium"),
    }
    | {
        "gemini-4-carbon": gemini("gemini-4-carbon", "medium"),
        "gemini-4-argon": gemini("gemini-4-argon", "medium"),
        "gemini-4-neon": gemini("gemini-4-neon", "high"),
        "gemini-4-hydrogen": gemini("gemini-4-hydrogen", "high"),
    }
    | {
        "muse-wonder-1.0": muse("muse-wonder-1.0", "max"),
        "muse-spark-1.3": muse("muse-spark-1.3", "high"),
        "muse-ember-1.0": muse("muse-ember-1.0", "max", effort="low"),
    }
    | {
        "kimi-k3.1-pro": river("kimi-k3.1-pro", "moonshotai/Kimi-K3.1-Pro"),
        "deepseek-v4.1-flash": river("deepseek-v4.1-flash", "deepseek-ai/DeepSeek-V4.1-Flash-1017"),
        "glm-5.3-flash": river("glm-5.3-flash", "zai-org/GLM-5.3-Flash"),
        "glm-5.3": river("glm-5.3", "GLM-5.3"),
        "qwen3.8-27b": river("qwen3.8-27b", "Qwen/Qwen3.8-27B-FP8"),
    }
    | {
        "inkling-2-mini-free": tinker(
            "inkling-2-mini-free", "thinkingmachines/Inkling-2-Mini:peft:65536:free"
        ),
        "inkling-2-mini": tinker("inkling-2-mini", "thinkingmachines/Inkling-2-Mini:peft:262144"),
        "inkling-2-small": tinker(
            "inkling-2-small", "thinkingmachines/Inkling-2-Small:peft:262144"
        ),
        "tinker-deepseek-v4.1-flash-1017": tinker(
            "tinker-deepseek-v4.1-flash-1017",
            "deepseek-ai/DeepSeek-V4.1-Flash-1017:peft:262144",
        ),
        "tinker-qwen4-35b-a3b": tinker("tinker-qwen4-35b-a3b", "Qwen/Qwen4-35B-A3B:peft:262144"),
        "tinker-qwen3.6-35b-a3b": tinker(
            "tinker-qwen3.6-35b-a3b", "Qwen/Qwen3.6-35B-A3B:peft:262144"
        ),
        "tinker-gpt-oss-120b": tinker("tinker-gpt-oss-120b", "openai/gpt-oss-120b:peft:131072"),
        "tinker-nemotron-3.5-lightning-30b": tinker(
            "tinker-nemotron-3.5-lightning-30b",
            "nvidia/Nemotron-3.5-Lightning-30B-A3B:peft:262144",
        ),
        "tinker-kimi-k3.1-pro": tinker(
            "tinker-kimi-k3.1-pro", "moonshotai/Kimi-K3.1-Pro:peft:262144"
        ),
    }
    | {
        "vllm-qwen3.5-4b": vllm("vllm-qwen3.5-4b", "Qwen/Qwen3.5-4B"),
        "vllm-qwen3.5-9b": vllm("vllm-qwen3.5-9b", "Qwen/Qwen3.5-9B"),
        "vllm-qwen4-35b-a3b": vllm("vllm-qwen4-35b-a3b", "Qwen/Qwen4-35B-A3B"),
        "vllm-qwen3.8-27b": vllm("vllm-qwen3.8-27b", "Qwen/Qwen3.8-27B"),
    }
    | {
        "ampersand-v0.1": ampersand("ampersand-v0.1"),
    }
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
    model = MODELS[name]
    if model.base_url_env and os.environ.get(model.base_url_env):
        return model.model_copy(update={"base_url": os.environ[model.base_url_env]})
    return model
