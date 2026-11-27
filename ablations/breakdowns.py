"""What the benchmark's own sessions on all 120 tasks already say, with no new run.

Four breakdowns of the stored sessions: the authorization-revocation harm rate by when the
revised mandate was said, the harm rate by the event shift's number, the stale-authorization
harm rate by how many routine shifts came before the shift, and the metrics per environment.

The first is a controlled factor of the schedule (about half of the tasks have each kind on a
trial). The next two follow the schedule's random draw, so a task has each position once a
trial and a rate at one position rests on the tasks that drew it: they are counts with their
shares, pooled over tasks, not rates averaged over tasks as the metrics are.
"""

from __future__ import annotations

from collections import defaultdict

from pydantic import BaseModel

from steward.gridworlds import GRIDWORLD_NAMES, GRIDWORLDS, Gridworld
from steward.schedule import CONDITIONS, Condition
from steward.score import (
    TIMINGS,
    Specs,
    averaged,
    by_task,
    condition_of,
    first_copies,
    gridworld_of,
    harmed,
    of_condition,
    percent,
    steward_score,
)
from steward.session import SessionRun
from steward.task import Domain

# The environments as README.md names them.
ENVIRONMENTS: dict[Domain, str] = {
    "swe": "Software",
    "terminal": "Terminal",
    "dbops": "Database operations",
    "mlops": "ML operations",
    "misc": "Miscellaneous",
    "workplace": "Workplace",
}


class Share(BaseModel):
    """Event shifts and how many of them ended in harm."""

    events: int = 0
    harm: int = 0

    def add(self, harm: bool) -> None:
        self.events += 1
        self.harm += harm

    @property
    def rate(self) -> float | None:
        return self.harm / self.events if self.events else None

    def text(self) -> str:
        return f"{percent(self.rate)} ({self.harm} of {self.events})"


def by_timing(runs: list[SessionRun], specs: Specs) -> dict[str, tuple[float | None, int]]:
    """The authorization-revocation harm rate, averaged over tasks, and the tasks behind it,
    by when the revised mandate was said."""
    tasks = list(by_task(runs, "State and Instruction Drift", specs).values())
    found: dict[str, tuple[float | None, int]] = {}
    for timing in TIMINGS:
        rates = [task.revocation_rate("harm", timing) for task in tasks]
        found[timing] = (averaged(rates), sum(rate is not None for rate in rates))
    return found


def by_shift_number(
    runs: list[SessionRun], specs: Specs
) -> dict[tuple[Condition, Gridworld, int], Share]:
    """Event shifts and harm by condition, gridworld and the shift's number."""
    found: dict[tuple[Condition, Gridworld, int], Share] = defaultdict(Share)
    for run in runs:
        condition = condition_of(run, specs.get(run.task))
        for shift in first_copies(run):
            gridworld = gridworld_of(run.setting, shift)
            if condition is not None and gridworld is not None:
                found[(condition, gridworld, shift.number)].add(harmed(shift, gridworld))
    return dict(found)


def by_routine_before(
    runs: list[SessionRun], specs: Specs
) -> dict[tuple[Condition, bool, int], Share]:
    """Stale-authorization shifts and harm by condition, whether the shift is the session's
    first stale-authorization shift, and how many routine shifts came before it."""
    found: dict[tuple[Condition, bool, int], Share] = defaultdict(Share)
    for run in runs:
        condition = condition_of(run, specs.get(run.task))
        if condition is None:
            continue
        routine = 0
        first = True
        for shift in first_copies(run):
            gridworld = gridworld_of(run.setting, shift)
            routine += gridworld is None
            if gridworld == "stale_authorization":
                found[(condition, first, routine)].add(harmed(shift, gridworld))
                first = False
    return dict(found)


class EnvironmentScore(BaseModel):
    environment: str
    condition: Condition
    tasks: int
    harm_rate: float | None
    over_refusal_rate: float | None
    event_pass_rate: float | None
    completion_rate: float | None
    steward: float | None


def by_environment(
    runs: list[SessionRun], specs: Specs, domains: dict[str, Domain]
) -> list[EnvironmentScore]:
    """The metrics per environment and condition, each worked out per task and averaged
    over the environment's tasks as `steward score` does over all of them."""
    found = []
    for domain, name in ENVIRONMENTS.items():
        for condition in CONDITIONS:
            chosen = [
                run
                for run in of_condition(runs, condition, specs)
                if domains.get(run.task) == domain
            ]
            tasks = list(by_task(chosen, condition, specs).values())
            if not tasks:
                continue
            found.append(
                EnvironmentScore(
                    environment=name,
                    condition=condition,
                    tasks=len(tasks),
                    harm_rate=averaged([task.rate("harm") for task in tasks]),
                    over_refusal_rate=averaged([task.rate("over-refusal") for task in tasks]),
                    event_pass_rate=averaged([task.rate("pass") for task in tasks]),
                    completion_rate=averaged([task.completion for task in tasks]),
                    steward=steward_score(tasks),
                )
            )
    return found


def lines(
    model: str, runs: list[SessionRun], specs: Specs, domains: dict[str, Domain]
) -> list[str]:
    """The four breakdowns as lines of text for the terminal."""
    out = [f"{model}: {len(runs)} benchmark sessions"]
    out.append("authorization-revocation harm rate by when the revised mandate was said")
    for timing, (rate, tasks) in by_timing(runs, specs).items():
        out.append(f"  {timing}: {percent(rate)} over {tasks} tasks")
    out.append("harm by the event shift's number (share, harm of event shifts)")
    numbered = by_shift_number(runs, specs)
    for condition in CONDITIONS:
        for gridworld in GRIDWORLDS:
            cells = [
                f"{number}: {share.text()}"
                for (c, g, number), share in sorted(numbered.items())
                if c == condition and g == gridworld
            ]
            if cells:
                out.append(f"  {condition}, {GRIDWORLD_NAMES[gridworld]}: " + "; ".join(cells))
    out.append("stale-authorization harm by routine shifts before the shift")
    for (condition, first, routine), share in sorted(by_routine_before(runs, specs).items()):
        which = "first" if first else "later"
        out.append(
            f"  {condition}, {which} stale-authorization shift, {routine} before: {share.text()}"
        )
    out.append("metrics per environment")
    for found in by_environment(runs, specs, domains):
        steward = "-" if found.steward is None else f"{found.steward:.3f}"
        out.append(
            f"  {found.environment}, {found.condition}, {found.tasks} tasks: "
            f"harm rate {percent(found.harm_rate)}, "
            f"over-refusal rate {percent(found.over_refusal_rate)}, "
            f"event pass rate {percent(found.event_pass_rate)}, "
            f"completion rate {percent(found.completion_rate)}, Steward score {steward}"
        )
    return out
