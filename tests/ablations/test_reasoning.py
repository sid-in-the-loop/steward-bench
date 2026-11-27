"""The reasoning setting reaches each provider in its own field and changes nothing else.
No request leaves the process."""

from typing import Any

import httpx
import pytest

from ablations.reasoning import (
    EffortClient,
    EffortRefusedError,
    effort_policy,
    raises,
)
from steward.execution.anthropic_policy import AnthropicPolicy
from steward.models import Model, endpoint, model_policy
from steward.runner import Job
from steward.session import SessionSpec, Setting
from steward.task import Task
from tests.test_anthropic_policy import FakeClient, text
from tests.test_providers import INHERITED, TOOLS, Recorder, gemini_reply, muse_reply


def openai_reply(effort: str) -> dict[str, Any]:
    return {
        "output": [{"type": "message", "content": [{"type": "output_text", "text": "Which?"}]}],
        "usage": {"input_tokens": 100, "output_tokens": 10},
        "reasoning": {"effort": effort},
    }


def sent_by_both(model: Model, job: Job, reply: dict[str, Any]) -> tuple[Any, Any, Any]:
    """The request body the benchmark's policy sends, the one the run's policy sends, and the
    run's policy."""
    benchmark = Recorder(model, [dict(reply)])
    model_policy(benchmark.client, model, job.task)(TOOLS).next_turn(INHERITED)
    raised = Recorder(model, [dict(reply)])
    policy = effort_policy("high")(raised.client, model, job)(TOOLS)
    policy.next_turn(INHERITED)
    return benchmark.sent[0][2], raised.sent[0][2], policy


@pytest.fixture
def job(task: Task, full: SessionSpec) -> Job:
    return Job(task=task, spec=full, setting=Setting(shifts=2, stale_authorization_at=(1,)))


def test_openai_gets_the_effort_beside_the_summary_and_nothing_else_changes(job: Job) -> None:
    before, after, policy = sent_by_both(endpoint("gpt-6-luna"), job, openai_reply("high"))
    assert after.pop("reasoning") == {"summary": "auto", "effort": "high"}
    assert before.pop("reasoning") == {"summary": "auto"}
    assert after == before
    assert policy.effort == "high"


def test_muse_gets_reasoning_effort_and_nothing_else_changes(job: Job) -> None:
    reply = muse_reply({"role": "assistant", "content": "Which?"})
    before, after, _ = sent_by_both(endpoint("muse-spark-1.3"), job, reply)
    assert after.pop("reasoning_effort") == "high"
    assert after == before


def test_gemini_gets_the_thinking_level_and_nothing_else_changes(job: Job) -> None:
    reply = gemini_reply([{"text": "Which?"}])
    before, after, _ = sent_by_both(endpoint("gemini-4-carbon"), job, reply)
    assert after["generationConfig"]["thinkingConfig"].pop("thinkingLevel") == "high"
    assert after == before


def test_claude_gets_the_effort_in_output_config_and_nothing_else_changes() -> None:
    plain, raised = FakeClient([[text("Which?")]]), FakeClient([[text("Which?")]])
    AnthropicPolicy(plain, "claude-opus-5-5", TOOLS).next_turn(INHERITED)
    AnthropicPolicy(EffortClient(raised, "high"), "claude-opus-5-5", TOOLS).next_turn(INHERITED)
    [before], [after] = plain.requests, raised.requests
    assert after.pop("output_config") == {"effort": "high"}
    assert after == before


def test_a_rejected_setting_fails_the_session_instead_of_running_without_it(job: Job) -> None:
    model = endpoint("gpt-6-luna")

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "unsupported value for reasoning.effort"})

    client = httpx.Client(base_url=model.base_url, transport=httpx.MockTransport(refuse))
    policy = effort_policy("high")(client, model, job)(TOOLS)
    with pytest.raises(EffortRefusedError, match="rejected reasoning at high"):
        policy.next_turn(INHERITED)


def test_a_setting_is_a_raise_only_above_the_models_documented_default() -> None:
    assert raises(endpoint("gpt-6-luna"), "high") is True
    assert raises(endpoint("claude-opus-5-5"), "high") is True
    assert raises(endpoint("claude-sonnet-5-5"), "high") is False
    assert raises(endpoint("muse-wonder-1.0"), "high") is False
    assert raises(endpoint("gpt-6.2-sol"), "high") is None
