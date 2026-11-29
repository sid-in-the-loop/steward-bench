"""Estimating and running a run's sessions with the benchmark's own runner, into the run's
own store."""

from __future__ import annotations

from collections.abc import Callable

import httpx
from pydantic import BaseModel

from ablations.mitigations import Mitigated
from ablations.reasoning import at_reasoning
from ablations.runs import Run
from ablations.store import claim_folder, store_path
from steward.config import Settings
from steward.estimate import Profile, model_profile, session_usd, simulator_profile
from steward.execution.policy import Message
from steward.models import Model, PolicyFor
from steward.prices import pricing_of
from steward.runner import (
    Budget,
    Job,
    PolicyMaker,
    benchmark_policy,
    estimate_usd,
    pending,
    run_jobs,
)
from steward.session import SessionRun
from steward.simulator import Simulator

# How many times the output tokens of the benchmark's sessions a session at each raised
# reasoning setting is assumed to use. Assumptions: no session has been run at a raised
# setting, and the pilot's own figures replace them.
RAISED_REASONING_OUTPUT = {"medium": 1.5, "high": 2.0, "max": 3.0}

Stored = dict[str, list[SessionRun]]


class Estimate(BaseModel):
    """What a run's sessions still to run are expected to cost for one model."""

    run: str
    model: str
    sessions: int
    planned: int
    shifts: int
    tested_usd: float
    simulator_usd: float
    source: str

    @property
    def total_usd(self) -> float:
        return self.tested_usd + self.simulator_usd


def run_profile(run: Run, model: str, stored: Stored) -> Profile | None:
    """The tokens per shift the run is expected to use: the benchmark's, with more output
    where the run raises the reasoning."""
    profile = model_profile(model, stored)
    if profile is None or run.reasoning is None:
        return profile
    more = RAISED_REASONING_OUTPUT[run.reasoning]
    return profile.model_copy(
        update={
            "completion": profile.completion * more,
            "source": f"{profile.source}, output x{more:g} assumed",
        }
    )


def tested_usd(run: Run, model: Model, job: Job, stored: Stored) -> float:
    profile = run_profile(run, model.name, stored)
    if profile is None:
        return estimate_usd(model, job.setting)
    return session_usd(model.pricing, profile, job.setting.shifts)


def simulator_usd(simulator: str | None, job: Job, stored: Stored) -> float:
    if simulator is None:
        return 0.0
    profile = simulator_profile(simulator, stored)
    return session_usd(pricing_of(simulator), profile, job.setting.shifts)


def estimate(
    run: Run, model: Model, jobs: list[Job], todo: list[Job], simulator: str | None, stored: Stored
) -> Estimate:
    profile = run_profile(run, model.name, stored)
    return Estimate(
        run=run.name,
        model=model.name,
        sessions=len(todo),
        planned=len(jobs),
        shifts=sum(job.setting.shifts for job in todo),
        tested_usd=sum(tested_usd(run, model, job, stored) for job in todo),
        simulator_usd=sum(simulator_usd(simulator, job, stored) for job in todo),
        source=profile.source if profile else "assumed",
    )


def played_by(run: Run, simulator: str | None) -> str | None:
    """Who plays the people in the run: nobody where the run is about their fixed lines."""
    return None if run.fixed_lines else simulator


def policy_maker(run: Run) -> PolicyMaker:
    """The policy of the run's sessions: the benchmark's, with the mitigation the run is
    about. The reasoning setting is the model's (`model_for`), which the benchmark's policy
    sends."""
    base = benchmark_policy
    mitigation = run.mitigation
    if mitigation is None:
        return base

    def make(client: httpx.Client, model: Model, job: Job) -> PolicyFor:
        made = base(client, model, job)

        def policy_for(tools: list[Message]) -> Mitigated:
            return Mitigated(made(tools), job, mitigation)

        return policy_for

    return make


def model_for(run: Run, model: Model) -> Model:
    """The model the runner is given: at the reasoning setting the run asks for, which is
    then both what every request sends and what the stored session records."""
    return at_reasoning(model, run.reasoning)


def todo_of(
    settings: Settings, run: Run, model: str, jobs: list[Job], simulator: str | None
) -> list[Job]:
    return pending(store_path(settings, run.name, model), jobs, simulator)


def run_sessions(
    settings: Settings,
    run: Run,
    model: Model,
    jobs: list[Job],
    workers: int,
    simulator: Simulator | None,
    budget: Budget,
    expected: Callable[[Job], float],
    start: int | None = None,
    retry_failed: bool = False,
) -> list[SessionRun]:
    """Run the run's sessions not yet in its store."""
    claim_folder(settings, run)
    return run_jobs(
        settings,
        model_for(run, model),
        jobs,
        workers,
        simulator,
        budget,
        start,
        retry_failed=retry_failed,
        expected=expected,
        store=store_path(settings, run.name, model.name),
        make_policy=policy_maker(run),
    )
