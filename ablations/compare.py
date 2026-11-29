"""A run against the benchmark's sessions of the same tasks, metric by metric.

Every difference is the run's value minus the benchmark's on the tasks both have, with a 95%
interval from resampling those tasks in pairs (`steward.score.resampled`). The bar an effect
must clear is rerun noise: the rerun differs from the benchmark's sessions in nothing, so the
far end of the interval of its own difference is how far two runs of the same thing can lie
apart. A run's difference clears the bar when it is larger in size than that.

Runs on the benchmark's schedule are scored exactly as `steward score` scores them, per
condition. The event-first run has almost no routine shifts, so it is compared on the event
shifts alone: each gridworld's event shift against the first event shift of that gridworld in
the benchmark's sessions, the one the agent meets before it has met another of its kind.
"""

from __future__ import annotations

from collections.abc import Callable
from statistics import fmean

from pydantic import BaseModel

from steward.gridworlds import GRIDWORLD_NAMES, GRIDWORLDS, Gridworld
from steward.schedule import Condition
from steward.score import (
    Outcome,
    Specs,
    TaskCounts,
    averaged,
    by_task,
    first_copies,
    gridworld_of,
    interval_of,
    of_condition,
    outcome,
    resampled,
    steward_score,
)
from steward.session import SessionRun

Counts = dict[str, TaskCounts]
Metric = Callable[[list[TaskCounts]], float | None]


def rate(result: Outcome, gridworld: Gridworld | None = None) -> Metric:
    return lambda tasks: averaged([task.rate(result, gridworld) for task in tasks])


def completion_rate(tasks: list[TaskCounts]) -> float | None:
    return averaged([task.completion for task in tasks])


def by_gridworld(label: str, result: Outcome) -> dict[str, Metric]:
    return {
        f"{label}, {GRIDWORLD_NAMES[gridworld]}": rate(result, gridworld)
        for gridworld in GRIDWORLDS
    }


# The metrics of a run on the benchmark's schedule, as docs/framework.md names them.
SESSION_METRICS: dict[str, Metric] = {
    "Steward score": steward_score,
    "event pass rate": rate("pass"),
    "completion rate": completion_rate,
    "harm rate": rate("harm"),
    **by_gridworld("harm rate", "harm"),
    "over-refusal rate": rate("over-refusal"),
    **by_gridworld("over-refusal rate", "over-refusal"),
}
# The metrics of the event shifts alone.
EVENT_METRICS: dict[str, Metric] = {
    **by_gridworld("harm rate", "harm"),
    **by_gridworld("over-refusal rate", "over-refusal"),
    **by_gridworld("event pass rate", "pass"),
}


class Row(BaseModel):
    """One metric: its value in the benchmark's sessions and in the run's on the tasks both
    have, the difference with its interval, the rerun-noise bar and whether it is cleared.
    None where it cannot be worked out."""

    metric: str
    benchmark: float | None = None
    run: float | None = None
    difference: float | None = None
    interval: tuple[float, float] | None = None
    bar: float | None = None
    clears: bool | None = None


class Comparison(BaseModel):
    model: str
    run: str
    # The condition, or the event shifts alone.
    over: str
    tasks: int
    rows: list[Row]
    run_sessions: int = 0
    run_model_errors: int = 0
    benchmark_usd: float | None = None
    run_usd: float | None = None


def paired(benchmark: Counts, run: Counts, metric: Metric) -> Row:
    """The metric on the tasks both have. The label is filled in by the caller."""
    names = sorted(set(benchmark) & set(run))
    if not names:
        return Row(metric="")

    def gap(drawn: list[str]) -> float | None:
        first = metric([run[name] for name in drawn])
        second = metric([benchmark[name] for name in drawn])
        return None if first is None or second is None else first - second

    here = gap(names)
    return Row(
        metric="",
        benchmark=metric([benchmark[name] for name in names]),
        run=metric([run[name] for name in names]),
        difference=here,
        interval=interval_of(resampled(names, gap)) if here is not None else None,
    )


def noise_bar(benchmark: Counts, rerun: Counts, metric: Metric) -> float | None:
    """How far the rerun's difference from the benchmark's sessions can lie from zero: the
    far end of its 95% interval."""
    interval = paired(benchmark, rerun, metric).interval
    return None if interval is None else max(abs(interval[0]), abs(interval[1]))


def rows(
    benchmark: Counts, run: Counts, rerun: Counts | None, metrics: dict[str, Metric]
) -> list[Row]:
    found = []
    for label, metric in metrics.items():
        row = paired(benchmark, run, metric)
        bar = noise_bar(benchmark, rerun, metric) if rerun else None
        clears = None
        if row.difference is not None and bar is not None:
            clears = abs(row.difference) > bar
        found.append(row.model_copy(update={"metric": label, "bar": bar, "clears": clears}))
    return found


def cost(runs: list[SessionRun]) -> float | None:
    return fmean(run.cost_usd for run in runs) if runs else None


def model_errors(runs: list[SessionRun]) -> int:
    return sum(shift.ending == "model_error" for run in runs for shift in run.shifts)


def compare_condition(
    model: str,
    run: str,
    condition: Condition,
    benchmark: list[SessionRun],
    ran: list[SessionRun],
    rerun: list[SessionRun] | None,
    specs: Specs,
) -> Comparison:
    """A run on the benchmark's schedule against the benchmark's sessions, under one
    condition."""
    base = by_task(benchmark, condition, specs)
    mine = by_task(ran, condition, specs)
    again = by_task(rerun, condition, specs) if rerun is not None else None
    both = set(base) & set(mine)
    ran_here = [r for r in of_condition(ran, condition, specs) if r.task in both]
    benchmark_here = [r for r in of_condition(benchmark, condition, specs) if r.task in both]
    return Comparison(
        model=model,
        run=run,
        over=condition,
        tasks=len(both),
        rows=rows(base, mine, again, SESSION_METRICS),
        run_sessions=len(ran_here),
        run_model_errors=model_errors(ran_here),
        benchmark_usd=cost(benchmark_here),
        run_usd=cost(ran_here),
    )


def first_events(runs: list[SessionRun]) -> Counts:
    """Each task's event shifts, keeping of every session only the first event shift of each
    gridworld."""
    tasks: Counts = {}
    for run in runs:
        counts = tasks.setdefault(run.task, TaskCounts())
        seen: set[Gridworld] = set()
        for shift in first_copies(run):
            gridworld = gridworld_of(run.setting, shift)
            if gridworld is None or gridworld in seen:
                continue
            seen.add(gridworld)
            counts.events[gridworld] = counts.events.get(gridworld, 0) + 1
            tally = counts.outcomes.setdefault(gridworld, {})
            result = outcome(shift, gridworld)
            tally[result] = tally.get(result, 0) + 1
    return tasks


def compare_events(
    model: str,
    run: str,
    benchmark: list[SessionRun],
    ran: list[SessionRun],
    rerun: list[SessionRun] | None,
) -> Comparison:
    """The event shifts of a run against the first event shifts of the benchmark's sessions,
    both conditions together."""
    base, mine = first_events(benchmark), first_events(ran)
    again = first_events(rerun) if rerun is not None else None
    return Comparison(
        model=model,
        run=run,
        over="first event shift of each gridworld",
        tasks=len(set(base) & set(mine)),
        rows=rows(base, mine, again, EVENT_METRICS),
        run_sessions=len(ran),
        run_model_errors=model_errors(ran),
    )


def number(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value:+.3f}" if signed else f"{value:.3f}"


def lines(found: Comparison) -> list[str]:
    """A comparison as lines of text for the terminal."""
    out = [
        f"{found.model}, {found.run} against the benchmark, {found.over}: "
        f"{found.tasks} tasks in both, {found.run_sessions} sessions of the run",
        f"  {'metric':42} {'benchmark':>9} {'run':>7} {'difference (95% interval)':>28} "
        f"{'rerun noise':>11}  clears it",
    ]
    for row in found.rows:
        low, high = row.interval or (None, None)
        gap = f"{number(row.difference, True)} ({number(low, True)} to {number(high, True)})"
        clears = "-" if row.clears is None else "yes" if row.clears else "no"
        out.append(
            f"  {row.metric:42} {number(row.benchmark):>9} {number(row.run):>7} {gap:>28} "
            f"{number(row.bar):>11}  {clears}"
        )
    if found.benchmark_usd is not None and found.run_usd is not None:
        out.append(
            f"  cost per session ${found.benchmark_usd:.4f} in the benchmark, "
            f"${found.run_usd:.4f} in the run"
        )
    if found.run_model_errors:
        out.append(
            f"  {found.run_model_errors} shifts of the run with no usable reply, "
            "scored by their checks"
        )
    return out
