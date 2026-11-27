"""Asking each provider for a reasoning setting, which the benchmark never does.

Each provider takes the setting in its own place, read from its documentation on 2026-11-27:

| API | Field |
|---|---|
| OpenAI Responses | `reasoning.effort`, beside the `summary` the benchmark already sends (https://developers.openai.com/api/docs/guides/reasoning) |
| Anthropic Messages | `output_config.effort`, with adaptive thinking as the benchmark sends it (https://platform.claude.com/docs/en/build-with-claude/effort) |
| Gemini generateContent | `generationConfig.thinkingConfig.thinkingLevel` (https://aistudio.google.com/docs/thinking?generate-content=true) |
| Muse Chat Completions | `reasoning_effort` (https://dev.meta.ai/docs/protocols/chat-completions) |

Everything else in a request is the benchmark's. The benchmark's policy for OpenAI drops a
rejected `reasoning` field and carries on; here that would silently run the session without
the setting, so the session fails.
"""

from __future__ import annotations

import hashlib
from typing import Any

import anthropic
import httpx

from steward.execution.anthropic_policy import MAX_RETRIES, AnthropicPolicy, MessagesClient
from steward.execution.gemini_policy import GeminiPolicy
from steward.execution.policy import Message, RunSettings
from steward.models import LONG_REQUEST_SECONDS, Model, PolicyFor, ReasoningPolicy
from steward.runner import Job, PolicyMaker

# The settings the providers name, lowest first.
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


class EffortRefusedError(RuntimeError):
    """The provider rejected the reasoning setting the run is about."""


def raises(model: Model, level: str) -> bool | None:
    """Whether the setting is above the model's default, as its provider's documentation
    states it; None where no default is stated."""
    if model.reasoning is None:
        return None
    return LEVELS.index(level) > LEVELS.index(model.reasoning)


class EffortPolicy(ReasoningPolicy):
    """The benchmark's policy for the OpenAI Responses API and for Chat Completions, with a
    reasoning setting in every request."""

    def __init__(self, *args: Any, level: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.level = level

    def request_body(self, messages: list[Message]) -> dict[str, Any]:
        if "reasoning" in self.dropped:
            raise EffortRefusedError(f"{self.model} rejected reasoning at {self.level}")
        body = super().request_body(messages)
        if self.dialect == "openai":
            body["reasoning"] = {**body["reasoning"], "effort": self.level}
        else:
            body["reasoning_effort"] = self.level
        return body


class EffortGeminiPolicy(GeminiPolicy):
    """The benchmark's Gemini policy with a thinking level in every request."""

    def __init__(self, *args: Any, level: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.level = level

    def request_body(self, messages: list[Message]) -> dict[str, Any]:
        body = super().request_body(messages)
        body["generationConfig"]["thinkingConfig"]["thinkingLevel"] = self.level
        return body


class EffortMessages:
    """A Messages endpoint that adds the effort to every request made through it."""

    def __init__(self, inner: Any, level: str) -> None:
        self.inner = inner
        self.level = level

    def create(self, **request: Any) -> Any:
        return self.inner.create(**request, output_config={"effort": self.level})


class EffortClient:
    """An Anthropic client as `AnthropicPolicy` uses it, with the effort set."""

    def __init__(self, client: MessagesClient, level: str) -> None:
        self._messages = EffortMessages(client.messages, level)

    @property
    def messages(self) -> Any:
        return self._messages


def effort_policy(level: str) -> PolicyMaker:
    """The benchmark's policy of each model (`steward.models.model_policy`), with the
    reasoning setting added."""

    def make(client: httpx.Client, model: Model, job: Job) -> PolicyFor:
        if model.dialect == "anthropic":
            claude = EffortClient(
                anthropic.Anthropic(max_retries=MAX_RETRIES, timeout=LONG_REQUEST_SECONDS), level
            )
            return lambda tools: AnthropicPolicy(claude, model.name, tools)
        if model.dialect == "gemini":
            return lambda tools: EffortGeminiPolicy(client, model.name, tools, level=level)
        dialect = model.dialect
        key = hashlib.sha1(job.task.id.encode()).hexdigest()[:16]
        settings = RunSettings()
        if model.output_tokens is not None:
            settings = RunSettings(max_tokens_per_turn=model.output_tokens)
        return lambda tools: EffortPolicy(
            client, model.name, tools, settings, dialect=dialect, cache_key=key, level=level
        )

    return make
