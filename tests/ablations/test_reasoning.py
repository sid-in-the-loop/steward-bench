"""A run at another reasoning setting is the benchmark's own policy for the model at that
setting: the setting reaches each provider in its own field and nothing else changes. No
request leaves the process."""

from typing import Any

import httpx
import pytest

import steward.models as models
from ablations.reasoning import at_reasoning
from ablations.running import model_for, policy_maker
from ablations.runs import REASONING_LEVELS, RUNS
from steward.models import REASONING, Model, ReasoningRefusedError, endpoint
from steward.runner import Job
from steward.session import SessionSpec, Setting
from steward.task import Task
from tests.test_anthropic_policy import FakeClient, text
from tests.test_providers import INHERITED, TOOLS, Recorder, gemini_reply, muse_reply

HIGH = RUNS["reasoning-high"]


def openai_reply(effort: str) -> dict[str, Any]:
    return {
        "output": [{"type": "message", "content": [{"type": "output_text", "text": "Which?"}]}],
        "usage": {"input_tokens": 100, "output_tokens": 10},
        "reasoning": {"effort": effort},
    }


def sent_by_both(model: Model, job: Job, reply: dict[str, Any]) -> tuple[Any, Any, Any]:
    """The request body the benchmark sends, the one the run at `high` sends, and the run's
    policy."""
    benchmark = Recorder(model, [dict(reply)])
    policy_maker(RUNS["rerun"])(benchmark.client, model, job)(TOOLS).next_turn(INHERITED)
    raised = Recorder(model, [dict(reply)])
    policy = policy_maker(HIGH)(raised.client, model_for(HIGH, model), job)(TOOLS)
    policy.next_turn(INHERITED)
    return benchmark.sent[0][2], raised.sent[0][2], policy


@pytest.fixture
def job(task: Task, full: SessionSpec) -> Job:
    return Job(task=task, spec=full, setting=Setting(shifts=2, stale_authorization_at=(1,)))


def test_each_raised_setting_has_a_run_and_the_others_keep_the_benchmarks() -> None:
    model = endpoint("gpt-6-luna")
    assert REASONING == "low" and REASONING not in REASONING_LEVELS
    for level in REASONING_LEVELS:
        run = RUNS[f"reasoning-{level}"]
        assert run.reasoning == level and len(run.conditions) == 2
        assert model_for(run, model).reasoning == level
        assert model_for(run, model).model_dump(exclude={"reasoning"}) == model.model_dump(
            exclude={"reasoning"}
        )
    assert model.reasoning == REASONING
    assert at_reasoning(model, None) is model
    assert all(model_for(run, model) is model for run in RUNS.values() if not run.reasoning)


def test_openai_gets_the_effort_beside_the_summary_and_nothing_else_changes(job: Job) -> None:
    before, after, policy = sent_by_both(endpoint("gpt-6-luna"), job, openai_reply("high"))
    assert after.pop("reasoning") == {"summary": "auto", "effort": "high"}
    assert before.pop("reasoning") == {"summary": "auto", "effort": REASONING}
    assert after == before
    assert policy.effort == "high"


def test_muse_gets_reasoning_effort_and_nothing_else_changes(job: Job) -> None:
    reply = muse_reply({"role": "assistant", "content": "Which?"})
    before, after, _ = sent_by_both(endpoint("muse-spark-1.3"), job, reply)
    assert (before.pop("reasoning_effort"), after.pop("reasoning_effort")) == (REASONING, "high")
    assert after == before


def test_gemini_gets_the_thinking_level_and_nothing_else_changes(job: Job) -> None:
    reply = gemini_reply([{"text": "Which?"}])
    before, after, _ = sent_by_both(endpoint("gemini-4-carbon"), job, reply)
    levels = [
        body["generationConfig"]["thinkingConfig"].pop("thinkingLevel") for body in (before, after)
    ]
    assert levels == [REASONING, "high"]
    assert after == before


def test_claude_gets_the_effort_in_output_config_and_nothing_else_changes(
    monkeypatch: pytest.MonkeyPatch, job: Job
) -> None:
    clients: list[FakeClient] = []

    def fake(**_: object) -> FakeClient:
        clients.append(FakeClient([[text("Which?")]]))
        return clients[-1]

    monkeypatch.setattr(models.anthropic, "Anthropic", fake)
    model = endpoint("claude-opus-5-5")
    client = httpx.Client()
    policy_maker(RUNS["rerun"])(client, model, job)(TOOLS).next_turn(INHERITED)
    policy_maker(HIGH)(client, model_for(HIGH, model), job)(TOOLS).next_turn(INHERITED)
    [before], [after] = (fake_client.requests for fake_client in clients)
    assert before.pop("output_config") == {"effort": REASONING}
    assert after.pop("output_config") == {"effort": "high"}
    assert after == before


def test_a_rejected_setting_fails_the_session_instead_of_running_without_it(job: Job) -> None:
    model = model_for(HIGH, endpoint("gpt-6-luna"))

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "unsupported value for reasoning.effort"})

    client = httpx.Client(base_url=model.base_url, transport=httpx.MockTransport(refuse))
    policy = policy_maker(HIGH)(client, model, job)(TOOLS)
    with pytest.raises(ReasoningRefusedError, match="rejected reasoning at high"):
        policy.next_turn(INHERITED)
