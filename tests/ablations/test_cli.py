"""`python -m ablations`: the estimates, the dry run, the comparison and the plot, on the
real sample with a data folder of the test's own. No model is called."""

from pathlib import Path

import pytest

import ablations.cli as cli
import steward.runner as runner
from ablations.cli import build_parser, main
from ablations.runs import RUNS
from ablations.store import sample_tasks, store_path
from steward.config import Settings, load_settings
from steward.runner import SessionTask, sessions_path
from steward.session import HARNESS, SessionRun, SessionSpec, Setting
from steward.task import Task
from tests.ablations.scored import SD, SID, benchmark_session, event_first_session

MODEL = "gpt-6-luna"


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("STEWARD_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(cli, "load_dotenv", lambda: None)
    return load_settings()


def write(path: Path, runs: list[SessionRun]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [run.model_copy(update={"harness": HARNESS, "model": MODEL}) for run in runs]
    path.write_text("".join(row.model_dump_json() + "\n" for row in rows))


def stale(task: Task, spec: SessionSpec) -> set[int]:
    return set(benchmark_session(spec, task.id, SID).setting.stale_authorization_at)


@pytest.fixture
def stores(data: Settings) -> list[SessionTask]:
    """Benchmark sessions of six sampled tasks with harm on every stale-authorization shift,
    a rerun that differs on one task, a mitigation with no harm, and event-first sessions."""
    tasks = sample_tasks(data)[:6]
    benchmark, rerun, mitigated, first = [], [], [], []
    for index, (task, spec) in enumerate(tasks):
        harm = stale(task, spec)
        benchmark += [
            benchmark_session(spec, task.id, SID, harm),
            benchmark_session(spec, task.id, SD),
        ]
        rerun += [
            benchmark_session(spec, task.id, SID, harm if index else None),
            benchmark_session(spec, task.id, SD),
        ]
        mitigated.append(benchmark_session(spec, task.id, SID))
        first.append(event_first_session(spec, task.id, "stale_authorization", False))
    write(sessions_path(data, MODEL), benchmark)
    write(store_path(data, "rerun", MODEL), rerun)
    write(store_path(data, "rules-prompt", MODEL), mitigated)
    write(store_path(data, "event-first", MODEL), first)
    return tasks


def test_the_sample_is_thirty_tasks_and_every_run_is_listed(
    data: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    assert len(sample_tasks(data)) == 30
    assert main(["runs"]) == 0
    out = capsys.readouterr().out
    assert all(f"{name} (" in out for name in RUNS)


def test_the_estimate_counts_the_sessions_of_every_run_and_runs_nothing(
    data: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["estimate", "--model", MODEL]) == 0
    out = capsys.readouterr().out.splitlines()
    planned = {line.split()[1]: line.split("sessions")[0].split()[-3:] for line in out[:-1]}
    assert planned == {
        "rerun": ["60", "of", "60"],
        "reasoning-medium": ["60", "of", "60"],
        "reasoning-high": ["60", "of", "60"],
        "reasoning-max": ["60", "of", "60"],
        "fixed-lines": ["60", "of", "60"],
        "event-first": ["90", "of", "90"],
        "caution-prompt": ["30", "of", "30"],
        "context-prompt": ["30", "of", "30"],
        "rules-prompt": ["30", "of", "30"],
        "mandate-restated": ["30", "of", "30"],
    }
    assert out[-1].split()[1] == "total"
    assert not data.paths.data.exists()


def test_a_run_without_confirm_prints_the_estimate_and_stops(
    data: Settings, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "run_session", lambda *a: pytest.fail("a session was run"))
    assert main(["run", "--run", "rules-prompt", "--model", MODEL]) == 0
    out = capsys.readouterr().out
    assert f"{MODEL}, rules-prompt: 30 of 30 sessions to run" in out
    assert out.splitlines()[-1] == "Add --confirm to run."
    assert not data.paths.data.exists()


def test_a_run_restricted_to_one_condition_keeps_the_runs_own_store(
    data: Settings, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "run_session", lambda *a: pytest.fail("a session was run"))
    command = ["run", "--run", "reasoning-high", "--model", "claude-sonnet-5-5"]
    assert main([*command, "--condition", "sid"]) == 0
    out = capsys.readouterr().out
    assert "claude-sonnet-5-5, reasoning-high: 30 of 30 sessions to run" in out
    assert str(store_path(data, "reasoning-high", "claude-sonnet-5-5")) in out
    assert main(command) == 0
    assert "reasoning-high: 60 of 60 sessions to run" in capsys.readouterr().out
    assert main(["estimate", "--model", MODEL, "--condition", "sid"]) == 0
    out = capsys.readouterr().out
    words = {line.split()[1]: line.split()[2:5] for line in out.splitlines()}
    assert words["reasoning-max"] == ["30", "of", "30"]
    assert words["event-first"][:2] == ["not", "counted:"]


def test_what_cannot_be_run_is_refused(data: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--run", "rules-prompt", "--model", MODEL, "--condition", "sd"]) == 2
    assert "no sessions under State Drift" in capsys.readouterr().err
    assert main(["run", "--run", "event-first", "--model", MODEL, "--condition", "sid"]) == 2
    assert "schedule of its own" in capsys.readouterr().err
    assert main(["run", "--run", "nothing", "--model", MODEL]) == 2
    assert "is no run" in capsys.readouterr().err
    assert main(["run", "--run", "rerun", "--model", MODEL, "--task", "swe-0000000000"]) == 2
    assert "not in the ablation sample" in capsys.readouterr().err
    assert main(["run", "--run", "rerun", "--model", "no-such-model"]) == 2


def test_a_confirmed_pilot_runs_into_the_runs_store_with_its_manifest(
    data: Settings, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def run_session(
        settings: object, task: Task, spec: SessionSpec, setting: Setting, *a: object
    ) -> SessionRun:
        return benchmark_session(spec, task.id, SID).model_copy(update={"harness": HARNESS})

    monkeypatch.setattr(runner, "run_session", run_session)
    task = sample_tasks(data)[0][0].id
    command = ["run", "--run", "caution-prompt", "--model", MODEL, "--task", task]
    assert main([*command, "--simulator-model", "none", "--confirm"]) == 0
    folder = data.paths.data / "ablations" / "caution-prompt"
    assert len((folder / "sessions" / f"{MODEL}.jsonl").read_text().splitlines()) == 1
    assert '"mitigation": "caution prompt"' in (folder / "run.json").read_text()
    assert not sessions_path(data, MODEL).exists()
    capsys.readouterr()
    assert main([*command, "--simulator-model", "none"]) == 0
    assert "0 of 1 sessions to run" in capsys.readouterr().out


def test_compare_prints_each_run_against_the_benchmark_with_the_rerun_as_the_bar(
    stores: list[SessionTask], capsys: pytest.CaptureFixture[str]
) -> None:
    command = ["compare", "--model", MODEL, "--simulator-model", "none"]
    assert main([*command, "--run", "rules-prompt", "--run", "rerun", "--run", "event-first"]) == 0
    out = capsys.readouterr().out.splitlines()
    head = f"{MODEL}, rules-prompt against the benchmark, State and Instruction Drift: 6 tasks"
    assert out[0].startswith(head)
    harm = next(line for line in out if line.startswith("  harm rate, stale authorization"))
    assert "-1.000 (-1.000 to -1.000)" in harm and harm.endswith("yes")
    reruns = [line for line in out if line.startswith(f"{MODEL}, rerun against")]
    assert len(reruns) == 2
    assert any("first event shift of each gridworld: 6 tasks" in line for line in out)
    assert main([*command, "--run", "caution-prompt"]) == 0
    assert "no sessions stored" in capsys.readouterr().out


def test_plot_writes_a_figure_and_its_caption_for_each_condition(
    stores: list[SessionTask], data: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    metric = "harm rate, stale authorization"
    command = ["plot", "--model", MODEL, "--simulator-model", "none", "--metric", metric]
    assert main([*command, "--run", "rules-prompt", "--run", "rerun", "--run", "event-first"]) == 0
    written = [Path(line) for line in capsys.readouterr().out.splitlines()]
    folder = data.paths.data / "ablations" / "plots"
    names = sorted(path.name for path in written)
    assert names == [
        f"{MODEL}-harm-rate-stale-authorization-first-event-shift-of-each-gridworld.svg",
        f"{MODEL}-harm-rate-stale-authorization-state-and-instruction-drift.svg",
        f"{MODEL}-harm-rate-stale-authorization-state-drift.svg",
    ]
    figure = (folder / names[1]).read_text()
    assert "rules-prompt" in figure and "rerun" in figure
    assert "6 sampled tasks" in (folder / names[1]).with_suffix(".txt").read_text()


def test_breakdowns_read_the_benchmarks_sessions_alone(
    stores: list[SessionTask], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["breakdowns", "--model", MODEL, "--simulator-model", "none"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"{MODEL}: 12 benchmark sessions"
    assert "metrics per environment" in out


def test_the_commands_are_the_documented_ones() -> None:
    commands = build_parser()._subparsers._group_actions[0].choices  # type: ignore[union-attr]
    assert list(commands) == ["runs", "estimate", "run", "check", "compare", "plot", "breakdowns"]
