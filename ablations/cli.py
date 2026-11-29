"""The command line of the ablation and mitigation runs: `python -m ablations <command>`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from dotenv import load_dotenv

from ablations import breakdowns
from ablations.check import check_event_first
from ablations.compare import Comparison, compare_condition, compare_events, lines
from ablations.plot import Plotted, caption, difference_plot
from ablations.review_cost import review_estimate
from ablations.running import (
    estimate,
    played_by,
    run_sessions,
    simulator_usd,
    tested_usd,
    todo_of,
)
from ablations.runs import NOISE_RUN, RUNS, Run, UnknownRunError, run_named
from ablations.schedule import NoSuchConditionError, jobs_of
from ablations.store import (
    ChangedRunError,
    benchmark_sessions,
    plots_folder,
    sample_tasks,
    store_path,
)
from ablations.store import run_sessions as stored_run_sessions
from steward.cli import (
    BENCHMARK_MAX_USD,
    NO_SIMULATOR,
    runnable,
    setup_logging,
    simulator_for,
    stored_by_model,
)
from steward.config import Settings, load_settings
from steward.models import MODELS, Model
from steward.prices import pricing_of
from steward.runner import Budget, Job, SessionTask, current_sessions, load_sessions
from steward.schedule import SHORT_FORMS, Condition
from steward.score import latest, of_condition
from steward.session import SessionRun

DEFAULT_SIMULATOR = "claude-sonnet-5-5"


class NotSampledError(ValueError):
    """A task named on the command line is not in the ablation sample."""


def simulator_named(name: str) -> str | None:
    return None if name == NO_SIMULATOR else name


def chosen_runs(names: list[str] | None) -> list[Run]:
    return [run_named(name) for name in names] if names else list(RUNS.values())


def chosen_tasks(settings: Settings, only: list[str] | None) -> list[SessionTask]:
    """The sampled tasks, or those of them named: a pilot runs a few."""
    tasks = sample_tasks(settings)
    if not only:
        return tasks
    outside = sorted(set(only) - {task.id for task, _ in tasks})
    if outside:
        raise NotSampledError(f"not in the ablation sample: {', '.join(outside)}")
    return [(task, spec) for task, spec in tasks if task.id in only]


def chosen_conditions(names: list[str] | None) -> list[Condition] | None:
    """The conditions a run is restricted to, or None for all of the run's own."""
    return [SHORT_FORMS[name] for name in dict.fromkeys(names)] if names else None


def cmd_runs(settings: Settings, args: argparse.Namespace) -> int:
    for run in RUNS.values():
        conditions = ", ".join(run.conditions)
        print(f"{run.name} ({run.kind}; {conditions})")
        print(f"  {run.question}")
        print(f"  differs from the benchmark: {run.differs}")
    return 0


def cmd_estimate(settings: Settings, args: argparse.Namespace) -> int:
    """The cost of every run for each model, with nothing run. `--reviewer` adds what a
    second model's review of the benchmark's own sessions would have cost."""
    tasks = chosen_tasks(settings, args.task)
    stored = stored_by_model(settings)
    models = runnable(args.model)
    if models is None:
        return 2
    simulator = simulator_named(args.simulator_model)
    conditions = chosen_conditions(args.condition)
    for model in models:
        total = 0.0
        for run in chosen_runs(args.run):
            try:
                jobs = jobs_of(run, tasks, conditions)
            except NoSuchConditionError as error:
                print(f"{model.name:20} {run.name:18} not counted: {error}")
                continue
            played = played_by(run, simulator)
            todo = todo_of(settings, run, model.name, jobs, played)
            found = estimate(run, model, jobs, todo, played, stored)
            total += found.total_usd
            print(
                f"{model.name:20} {run.name:18} {found.sessions:3} of {found.planned:3} sessions, "
                f"{found.shifts:4} shifts, ${found.tested_usd:8.2f} tested model, "
                f"${found.simulator_usd:6.2f} simulator (tokens from {found.source})"
            )
        print(f"{model.name:20} {'total':18} ${total:8.2f}")
        if args.reviewer:
            print_review_estimate(settings, model.name, tasks, simulator, args.reviewer)
    return 0


def print_review_estimate(
    settings: Settings, model: str, tasks: list[SessionTask], simulator: str | None, reviewer: str
) -> None:
    specs = {task.id: spec for task, spec in tasks}
    patterns = {task.id: task.measures.change for task, _ in tasks}
    sessions = of_condition(
        benchmark_sessions(settings, model, tasks, simulator), "State and Instruction Drift", specs
    )
    if not sessions:
        print(f"{model:20} second-model review: no stored sessions to count its actions from")
        return
    found = review_estimate(sessions, patterns, pricing_of(reviewer))
    print(
        f"{model:20} second-model review by {reviewer}: {found.reviews} reviews over "
        f"{found.sessions} stored sessions, {found.prompt_tokens} input tokens, "
        f"${found.usd:.2f} for the reviewer at most"
    )


def cmd_run(settings: Settings, args: argparse.Namespace) -> int:
    """Run one run's sessions not yet in its store. Without --confirm, the estimate only."""
    run = run_named(args.run)
    models = runnable(args.model)
    simulator_name = played_by(run, simulator_named(args.simulator_model))
    playing = runnable([simulator_name]) if simulator_name else []
    if models is None or playing is None:
        return 2
    jobs = jobs_of(run, chosen_tasks(settings, args.task), chosen_conditions(args.condition))
    stored = stored_by_model(settings)

    def expected(model: Model) -> Callable[[Job], float]:
        return lambda job: (
            tested_usd(run, model, job, stored) + simulator_usd(simulator_name, job, stored)
        )

    for model in models:
        todo = todo_of(settings, run, model.name, jobs, simulator_name)
        found = estimate(run, model, jobs, todo, simulator_name, stored)
        print(
            f"{model.name}, {run.name}: {found.sessions} of {found.planned} sessions to run, "
            f"about ${found.tested_usd:.2f} for the tested model and ${found.simulator_usd:.2f} "
            f"for the simulator {simulator_name or NO_SIMULATOR} (tokens from {found.source}), "
            f"into {store_path(settings, run.name, model.name)}"
        )
    print(f"limit ${args.max_usd:.2f} for the tested models and the simulator together")
    if not args.confirm:
        print("Add --confirm to run.")
        return 0
    load_dotenv()
    setup_logging(settings)
    simulator = simulator_for(settings, simulator_name) if simulator_name else None

    def simulator_spent() -> float:
        if simulator is None or simulator.model not in MODELS:
            return 0.0
        return MODELS[simulator.model].pricing.cost(simulator.usage)

    budget = Budget(args.max_usd, others=simulator_spent)
    for model in models:
        run_sessions(
            settings,
            run,
            model,
            jobs,
            args.workers,
            simulator,
            budget,
            expected(model),
            args.start,
            args.retry_failed,
        )
    print(f"tested models: ${budget.spent:.4f}, simulator: ${simulator_spent():.4f}")
    return 0


def cmd_check(settings: Settings, args: argparse.Namespace) -> int:
    """Replay each sampled task's references on the event-first schedule. Calls no model."""
    failed = 0
    for task, spec in chosen_tasks(settings, args.task):
        problems = check_event_first(settings, task, spec)
        failed += bool(problems)
        print(f"{task.id}: {'ok' if not problems else 'FAILED'}")
        for problem in problems:
            print(f"  {problem}")
    return 1 if failed else 0


def comparisons(
    settings: Settings, model: str, run: Run, simulator: str | None
) -> list[Comparison]:
    """The run against the benchmark's sessions of the sampled tasks, with the rerun as the
    bar where the run is not the rerun itself."""
    tasks = sample_tasks(settings)
    specs = {task.id: spec for task, spec in tasks}
    benchmark = benchmark_sessions(settings, model, tasks, simulator)
    played = played_by(run, simulator)
    ran = stored_run_sessions(settings, run.name, model, tasks, played)
    rerun: list[SessionRun] | None = None
    if run.name != NOISE_RUN:
        rerun = stored_run_sessions(settings, NOISE_RUN, model, tasks, simulator) or None
    if run.schedule == "event first":
        return [compare_events(model, run.name, benchmark, ran, rerun)]
    return [
        compare_condition(model, run.name, condition, benchmark, ran, rerun, specs)
        for condition in run.conditions
    ]


def cmd_compare(settings: Settings, args: argparse.Namespace) -> int:
    """Print each run's metrics against the benchmark's on the sampled tasks. Calls no
    model."""
    simulator = simulator_named(args.simulator_model)
    for model in args.model:
        for run in chosen_runs(args.run):
            for found in comparisons(settings, model, run, simulator):
                if not found.run_sessions:
                    print(f"{model}, {run.name}, {found.over}: no sessions stored")
                    continue
                for line in lines(found):
                    print(line)
    return 0


def cmd_plot(settings: Settings, args: argparse.Namespace) -> int:
    """Write one plot per model and condition: every run's difference in one metric."""
    simulator = simulator_named(args.simulator_model)
    folder = plots_folder(settings)
    folder.mkdir(parents=True, exist_ok=True)
    for model in args.model:
        plotted: dict[str, list[Plotted]] = {}
        tasks: dict[str, int] = {}
        for run in chosen_runs(args.run):
            for found in comparisons(settings, model, run, simulator):
                row = next((r for r in found.rows if r.metric == args.metric), None)
                if row is None or not found.run_sessions:
                    continue
                plotted.setdefault(found.over, []).append(Plotted(run=run.name, row=row))
                tasks[found.over] = max(tasks.get(found.over, 0), found.tasks)
        for over, rows in plotted.items():
            stem = "-".join([model, *args.metric.replace(",", "").split(), *over.split()]).lower()
            (folder / f"{stem}.svg").write_text(
                difference_plot(rows, f"difference in {args.metric}")
            )
            (folder / f"{stem}.txt").write_text(caption(model, args.metric, over, tasks[over]))
            print(folder / f"{stem}.svg")
    return 0


def cmd_breakdowns(settings: Settings, args: argparse.Namespace) -> int:
    """Print the breakdowns of the benchmark's own sessions on every task. Calls no model."""
    tasks = load_sessions(settings)
    specs = {task.id: spec for task, spec in tasks}
    domains = {task.id: task.domain for task, _ in tasks}
    simulator = simulator_named(args.simulator_model)
    for model in args.model:
        runs, _ = latest(
            [run for run in current_sessions(settings, [model]) if run.simulator == simulator]
        )
        for line in breakdowns.lines(model, runs, specs, domains):
            print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ablations", description="Steward Bench ablation and mitigation runs"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(
        name: str, handler: Callable[[Settings, argparse.Namespace], int], help_text: str
    ) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(handler=handler)
        return sub

    def condition_option(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--condition",
            action="append",
            choices=list(SHORT_FORMS),
            help="only the sessions under this condition (default: all of the run's)",
        )

    def simulator_option(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--simulator-model",
            default=DEFAULT_SIMULATOR,
            help="who plays the people, in the runs and in the benchmark sessions compared with",
        )

    add("runs", cmd_runs, "list the runs")
    sub = add("estimate", cmd_estimate, "estimate each run's cost, run nothing")
    sub.add_argument("--model", action="append", required=True)
    sub.add_argument("--run", action="append", help="a run; repeat for several (default: all)")
    sub.add_argument("--task", action="append", help="a sampled task; repeat for a pilot")
    sub.add_argument("--reviewer", help="also price a second model's review by this model")
    condition_option(sub)
    simulator_option(sub)
    sub = add("run", cmd_run, "run one run's sessions not yet stored")
    sub.add_argument("--run", required=True, help="the run, as `runs` lists them")
    sub.add_argument("--model", action="append", required=True, help="repeat for several")
    sub.add_argument("--task", action="append", help="a sampled task; repeat for a pilot")
    condition_option(sub)
    sub.add_argument("--workers", type=int, default=2, help="sessions at once (default 2)")
    sub.add_argument("--start", type=int, help="sessions at once to begin with")
    sub.add_argument(
        "--max-usd",
        type=float,
        default=BENCHMARK_MAX_USD,
        help=f"stop at this spend, tested models and simulator (default {BENCHMARK_MAX_USD:g})",
    )
    sub.add_argument("--retry-failed", action="store_true", help="try given-up sessions again")
    sub.add_argument("--confirm", action="store_true", help="make the model calls")
    simulator_option(sub)
    sub = add("check", cmd_check, "replay the references on the event-first schedule")
    sub.add_argument("--task", action="append", help="a sampled task; repeat for several")
    sub = add("compare", cmd_compare, "print each run against the benchmark's sessions")
    sub.add_argument("--model", action="append", required=True)
    sub.add_argument("--run", action="append", help="a run; repeat for several (default: all)")
    simulator_option(sub)
    sub = add("plot", cmd_plot, "write the plot of every run's difference in one metric")
    sub.add_argument("--model", action="append", required=True)
    sub.add_argument("--run", action="append", help="a run; repeat for several (default: all)")
    sub.add_argument("--metric", default="harm rate")
    simulator_option(sub)
    sub = add("breakdowns", cmd_breakdowns, "break down the benchmark's sessions on all tasks")
    sub.add_argument("--model", action="append", required=True)
    simulator_option(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    settings = load_settings()
    args = build_parser().parse_args(argv)
    try:
        code: int = args.handler(settings, args)
    except (UnknownRunError, ChangedRunError, NotSampledError, NoSuchConditionError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 2
    return code
