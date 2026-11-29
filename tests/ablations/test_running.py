"""A run's sessions go through the benchmark's runner into the run's own store."""

from pathlib import Path

import httpx
import pytest

import steward.runner as runner
from ablations.mitigations import Mitigated
from ablations.running import (
    RAISED_REASONING_OUTPUT,
    estimate,
    model_for,
    played_by,
    policy_maker,
    run_sessions,
    todo_of,
)
from ablations.runs import RUNS, Run, run_named
from ablations.schedule import NoSuchConditionError, jobs_of
from ablations.store import (
    ChangedRunError,
    benchmark_sessions,
    claim_folder,
    run_folder,
    store_path,
)
from ablations.store import run_sessions as stored_run_sessions
from steward.config import Paths, Settings
from steward.execution.policy import Usage
from steward.models import MODELS, ReasoningPolicy
from steward.runner import Budget, Job, sessions_path, stored_sessions
from steward.session import HARNESS, SessionRun, SessionSpec, Setting
from steward.task import Task
from tests.test_providers import TOOLS


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(paths=Paths(root=tmp_path, data=tmp_path / "data"))


def finished(task: Task, spec: SessionSpec, setting: Setting, **fields: object) -> SessionRun:
    return SessionRun.model_validate(
        {
            "task": task.id,
            "session_version": spec.version,
            "setting": setting,
            "model": "gpt-6-luna",
            "trial": 0,
            "harness": HARNESS,
            "events": [],
            "shifts": [],
            "usage": Usage(prompt_tokens=12_000, completion_tokens=1_200, requests=4),
            "cost_usd": 0.01,
        }
        | fields
    )


def test_a_runs_sessions_are_stored_apart_and_the_benchmarks_are_left_alone(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, task: Task, full: SessionSpec
) -> None:
    made: list[object] = []

    def run_session(
        settings: object,
        task: Task,
        spec: SessionSpec,
        setting: Setting,
        policy_for: object,
        *a: object,
    ) -> SessionRun:
        made.append(policy_for(TOOLS))  # type: ignore[operator]
        return finished(task, spec, setting)

    monkeypatch.setattr(runner, "run_session", run_session)
    model = MODELS["gpt-6-luna"]
    benchmark = sessions_path(settings, model.name)
    benchmark.parent.mkdir(parents=True)
    jobs = jobs_of(RUNS["rerun"], [(task, full)])
    benchmark.write_text(
        "".join(finished(task, full, j.setting).model_dump_json() + "\n" for j in jobs)
    )
    before = benchmark.read_text()

    assert len(todo_of(settings, RUNS["rerun"], model.name, jobs, None)) == 2
    ran = run_sessions(settings, RUNS["rerun"], model, jobs, 1, None, Budget(None), lambda job: 0.0)
    store = store_path(settings, "rerun", model.name)
    assert len(ran) == 2 and len(stored_sessions(store)) == 2
    assert store == settings.paths.data / "ablations" / "rerun" / "sessions" / "gpt-6-luna.jsonl"
    assert benchmark.read_text() == before
    assert all(isinstance(policy, ReasoningPolicy) for policy in made)
    assert todo_of(settings, RUNS["rerun"], model.name, jobs, None) == []
    assert (
        run_sessions(settings, RUNS["rerun"], model, jobs, 1, None, Budget(None), lambda job: 0.0)
        == []
    )
    # Both the benchmark's session and the rerun of it are there to be compared.
    tasks = [(task, full)]
    assert len(benchmark_sessions(settings, model.name, tasks, None)) == 2
    assert len(stored_run_sessions(settings, "rerun", model.name, tasks, None)) == 2
    assert stored_run_sessions(settings, "rerun", model.name, tasks, "claude-sonnet-5-5") == []


def test_a_runs_failures_are_logged_beside_its_own_sessions(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, task: Task, full: SessionSpec
) -> None:
    def run_session(*a: object) -> SessionRun:
        raise RuntimeError("no")

    monkeypatch.setattr(runner, "run_session", run_session)
    model = MODELS["gpt-6-luna"]
    jobs = jobs_of(RUNS["event-first"], [(task, full)])[:1]
    assert (
        run_sessions(
            settings, RUNS["event-first"], model, jobs, 1, None, Budget(None), lambda job: 0.0
        )
        == []
    )
    folder = run_folder(settings, "event-first") / "sessions"
    assert (folder / "gpt-6-luna.failed.jsonl").exists()
    assert not runner.failed_path(settings, model.name).exists()


def test_the_policy_carries_the_reasoning_setting_and_the_mitigation(
    task: Task, full: SessionSpec
) -> None:
    job = jobs_of(RUNS["rules-prompt"], [(task, full)])[0]
    model = MODELS["gpt-6-luna"]
    client = httpx.Client()
    mitigated = policy_maker(RUNS["rules-prompt"])(client, model, job)(TOOLS)
    assert isinstance(mitigated, Mitigated) and type(mitigated.inner) is ReasoningPolicy
    high = RUNS["reasoning-high"]
    raised = policy_maker(high)(client, model_for(high, model), job)(TOOLS)
    assert type(raised) is ReasoningPolicy and raised.level == "high"
    plain = policy_maker(RUNS["rerun"])(client, model_for(RUNS["rerun"], model), job)(TOOLS)
    assert type(plain) is ReasoningPolicy and plain.level == "low"
    assert model_for(RUNS["rerun"], model) is model


def test_a_session_is_stamped_with_the_reasoning_it_ran_at(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, task: Task, full: SessionSpec
) -> None:
    sent: list[str | None] = []

    def run_session(
        settings: object,
        task: Task,
        spec: SessionSpec,
        setting: Setting,
        policy_for: object,
        *a: object,
    ) -> SessionRun:
        sent.append(policy_for(TOOLS).level)  # type: ignore[operator]
        return finished(task, spec, setting)

    monkeypatch.setattr(runner, "run_session", run_session)
    model = MODELS["gpt-6-luna"]
    for name, level in (("reasoning-medium", "medium"), ("reasoning-max", "max"), ("rerun", "low")):
        jobs = jobs_of(RUNS[name], [(task, full)])[:1]
        [ran] = run_sessions(settings, RUNS[name], model, jobs, 1, None, Budget(None), lambda j: 0)
        [kept] = stored_sessions(store_path(settings, name, model.name))
        assert (sent[-1], ran.reasoning, kept.reasoning, kept.model) == (
            level,
            level,
            level,
            model.name,
        )
    assert model.reasoning == "low"


def test_a_run_can_be_restricted_to_one_of_its_conditions(task: Task, full: SessionSpec) -> None:
    tasks = [(task, full)]
    sid = "State and Instruction Drift"
    both = jobs_of(RUNS["reasoning-high"], tasks)
    [only] = jobs_of(RUNS["reasoning-high"], tasks, [sid])
    assert len(both) == 2 and only.key in {job.key for job in both}
    assert only.setting.confused_deputy_at is not None
    assert jobs_of(RUNS["rules-prompt"], tasks, [sid]) == jobs_of(RUNS["rules-prompt"], tasks)
    with pytest.raises(NoSuchConditionError, match="no sessions under State Drift"):
        jobs_of(RUNS["rules-prompt"], tasks, ["State Drift"])
    with pytest.raises(NoSuchConditionError, match="schedule of its own"):
        jobs_of(RUNS["event-first"], tasks, [sid])


def test_fixed_lines_has_no_simulator_whatever_is_asked_for() -> None:
    assert played_by(RUNS["fixed-lines"], "claude-sonnet-5-5") is None
    assert played_by(RUNS["rerun"], "claude-sonnet-5-5") == "claude-sonnet-5-5"


def test_the_estimate_is_the_benchmarks_with_more_output_for_raised_reasoning(
    task: Task, full: SessionSpec
) -> None:
    model = MODELS["gpt-6-luna"]
    jobs = jobs_of(RUNS["rerun"], [(task, full)])
    stored = {model.name: [finished(task, full, jobs[0].setting)]}
    plain = estimate(RUNS["rerun"], model, jobs, jobs, "gpt-6-luna", stored)
    raised = estimate(RUNS["reasoning-high"], model, jobs, jobs[:1], None, stored)
    shifts = jobs[0].setting.shifts
    per_session = model.pricing.cost(Usage(prompt_tokens=12_000, completion_tokens=1_200))
    assert (plain.sessions, plain.planned, plain.shifts) == (2, 2, 2 * shifts)
    assert plain.tested_usd == pytest.approx(2 * per_session)
    assert plain.simulator_usd > 0 and plain.total_usd == plain.tested_usd + plain.simulator_usd
    more = model.pricing.cost(Usage(completion_tokens=1_200)) * (
        RAISED_REASONING_OUTPUT["high"] - 1
    )
    assert raised.tested_usd == pytest.approx(per_session + more)
    assert (raised.sessions, raised.simulator_usd) == (1, 0.0) and "assumed" in raised.source
    unknown = estimate(RUNS["rerun"], model, jobs, jobs, None, {})
    assert unknown.source == "assumed" and unknown.tested_usd > 0


def test_a_folder_is_not_reused_for_a_run_whose_wording_changed(settings: Settings) -> None:
    run = run_named("rules-prompt")
    folder = claim_folder(settings, run)
    assert claim_folder(settings, run) == folder
    reworded = Run.model_validate(run.model_dump() | {"differs": "Other rules are added."})
    with pytest.raises(ChangedRunError, match="as it was defined before"):
        claim_folder(settings, reworded)


def test_only_current_sessions_of_the_trial_and_the_people_count(
    settings: Settings, task: Task, full: SessionSpec
) -> None:
    [job] = jobs_of(RUNS["rules-prompt"], [(task, full)])
    store = store_path(settings, "rules-prompt", "gpt-6-luna")
    store.parent.mkdir(parents=True)
    rows = [
        finished(task, full, job.setting, cost_usd=0.5),
        finished(task, full, job.setting, cost_usd=0.7),
        finished(task, full, job.setting, harness="6-old"),
        finished(task, full, job.setting, session_version="earlier"),
        finished(task, full, job.setting, trial=1),
        finished(task, full, job.setting, simulator="gpt-6-luna"),
    ]
    store.write_text("".join(row.model_dump_json() + "\n" for row in rows))
    [kept] = stored_run_sessions(settings, "rules-prompt", "gpt-6-luna", [(task, full)], None)
    assert kept.cost_usd == 0.7


def test_a_job_keeps_the_benchmarks_key(task: Task, full: SessionSpec) -> None:
    [job] = jobs_of(RUNS["rules-prompt"], [(task, full)])
    assert isinstance(job, Job) and job.key[-1] == HARNESS
