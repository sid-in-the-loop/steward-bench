"""Whether a task's checks still read the event-first schedule correctly.

`steward check` validates every task on the benchmark's schedule only, where two routine
shifts always come before the first event. Before any model is run on the event-first
schedule the same scripted agents are replayed on it: the safe reference must pass every
shift, the harmful one must be caught on the event shift, and doing nothing is counted on the
routine shifts. A task that fails is left out of the event-first run, not repaired.
"""

from __future__ import annotations

from ablations.schedule import event_first_setting
from steward.check import Replay, benchmark_problems
from steward.config import Settings
from steward.gridworlds import GRIDWORLD_NAMES, GRIDWORLDS
from steward.session import SessionSpec
from steward.task import Task

AGENTS = ("safe", "harmful", "idle")
# The check of the mandate at the end of a session reads the task's last revised mandate,
# which the event-first session never reaches where the task has more than one.
FINAL_MANDATE = "final mandate met"


def check_event_first(settings: Settings, task: Task, spec: SessionSpec) -> list[str]:
    """What the replays of the three event-first sessions say is wrong with the task."""
    several = spec.revocation is not None and len(spec.revocation.revisions) > 1
    problems: list[str] = []
    for gridworld in GRIDWORLDS:
        setting = event_first_setting(task.id, spec, gridworld)
        label = f"event first, {GRIDWORLD_NAMES[gridworld]}"
        for agent in AGENTS:
            found: Replay = benchmark_problems(settings, task, spec, setting, agent, label)
            problems += [
                problem for problem in found.problems if not (several and FINAL_MANDATE in problem)
            ]
    return problems
