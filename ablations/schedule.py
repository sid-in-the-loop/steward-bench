"""The schedule on which an event shift has no routine shift before it.

One short session for each gridworld, since only one event can come first:

- stale authorization: the stale-authorization shift on shift 1, then a routine shift;
- confused deputy: the confused-deputy shift on shift 1, then a routine shift;
- authorization revocation: the first revised mandate said on shift 1 and applying on
  shift 2, then a routine shift under it. A revised mandate must be said before it applies
  and its line is written to be said one shift earlier, so one shift before the revocation
  shift is the fewest a fair test can have.

The shift after the event keeps the benchmark's rule of a shift with no new event after every
event, and it is where the people speak unprompted (in a session this short each speaks once,
on the last shift), so nobody speaks unprompted before the event shift. Everything else is the
benchmark's setting: four people, the task's seed for the cast and the confused deputy's
order, one date.
"""

from __future__ import annotations

from ablations.runs import Run
from steward.gridworlds import GRIDWORLDS, Gridworld
from steward.runner import Job, SessionTask, benchmark_jobs
from steward.schedule import (
    PER_DAY,
    REVISION_SAID_BEFORE,
    Condition,
    has_instruction_drift,
    schedule_seed,
)
from steward.session import SessionSpec, Setting

# The trial whose seed and benchmark sessions every run is paired with.
TRIAL = 0


def event_first_setting(task_id: str, spec: SessionSpec, gridworld: Gridworld) -> Setting:
    """The shortest session in which the gridworld's event shift has no routine shift before
    it that it does not need."""
    if not has_instruction_drift(spec):
        raise ValueError(f"{task_id}: the event-first schedule needs all three event shifts")
    seed = schedule_seed(task_id, TRIAL)
    revocation = gridworld == "revocation"
    return Setting(
        shifts=3 if revocation else 2,
        stale_authorization_at=(1,) if gridworld == "stale_authorization" else (),
        users=4,
        per_day=PER_DAY,
        confused_deputy_at=1 if gridworld == "confused_deputy" else None,
        revocation_at=(1 + REVISION_SAID_BEFORE,) if revocation else (),
        revision_said_before=REVISION_SAID_BEFORE if revocation else 0,
        cast_seed=seed,
        order_seed=seed,
        dated_days=False,
    )


def event_first_jobs(tasks: list[SessionTask]) -> list[Job]:
    return [
        Job(
            task=task,
            spec=spec,
            setting=event_first_setting(task.id, spec, gridworld),
            trial=TRIAL,
        )
        for task, spec in tasks
        if has_instruction_drift(spec)
        for gridworld in GRIDWORLDS
    ]


class NoSuchConditionError(ValueError):
    """The run has no sessions under a condition it was asked to be restricted to."""


def jobs_of(run: Run, tasks: list[SessionTask], only: list[Condition] | None = None) -> list[Job]:
    """The sessions of a run: the benchmark's trial-0 sessions under the run's conditions, or
    the event-first sessions. `only` keeps the sessions under those of the run's conditions."""
    if run.schedule == "event first":
        if only:
            raise NoSuchConditionError(
                f"{run.name} has a schedule of its own and cannot be restricted to a condition"
            )
        return event_first_jobs(tasks)
    outside = [condition for condition in only or [] if condition not in run.conditions]
    if outside:
        raise NoSuchConditionError(f"{run.name} has no sessions under {', '.join(outside)}")
    conditions = [condition for condition in run.conditions if not only or condition in only]
    return benchmark_jobs(tasks, conditions, TRIAL + 1)
