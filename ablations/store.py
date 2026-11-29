"""Where the runs keep their sessions: `ablations/<run>/` under the data folder, apart from
the benchmark's `cases/sessions/`, which holds only the latest session of each kind and so
could not keep a rerun beside the session it repeats."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from ablations.mitigations import texts_of
from ablations.runs import Run
from ablations.schedule import TRIAL
from steward.ablation_sample import read_sample, sample_path
from steward.config import Settings
from steward.runner import (
    SessionTask,
    load_sessions,
    replace_text,
    sessions_path,
    stored_sessions,
)
from steward.score import latest
from steward.session import HARNESS, SessionRun

MANIFEST = "run.json"


def run_folder(settings: Settings, run: str) -> Path:
    return settings.paths.data / "ablations" / run


def store_path(settings: Settings, run: str, model: str) -> Path:
    return run_folder(settings, run) / "sessions" / f"{model}.jsonl"


def plots_folder(settings: Settings) -> Path:
    return settings.paths.data / "ablations" / "plots"


class Manifest(BaseModel):
    """What the sessions in a run's folder were run as."""

    run: Run
    version: str
    texts: str


class ChangedRunError(RuntimeError):
    """The folder holds sessions of the run as it was defined before."""


def manifest_of(run: Run) -> Manifest:
    texts = texts_of(run.mitigation)
    return Manifest(run=run, version=run.version(texts), texts=texts)


def claim_folder(settings: Settings, run: Run) -> Path:
    """The run's folder, with its manifest written. Refuses a folder whose sessions were run
    under another definition or wording of the run, so the two are never scored as one."""
    folder = run_folder(settings, run.name)
    path = folder / MANIFEST
    present = manifest_of(run)
    if path.exists():
        kept = Manifest.model_validate_json(path.read_text())
        if kept.version != present.version:
            raise ChangedRunError(
                f"{folder} holds sessions of {run.name} as it was defined before "
                f"({kept.version}, now {present.version}); move the folder away to run it anew"
            )
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    replace_text(path, present.model_dump_json(indent=2) + "\n")
    return folder


def sample_tasks(settings: Settings) -> list[SessionTask]:
    """The tasks of the fixed sample, each with its session."""
    return load_sessions(settings, read_sample(sample_path(settings)))


def scored(
    runs: list[SessionRun], versions: dict[str, str], simulator: str | None
) -> list[SessionRun]:
    """The sessions that count: trial 0 of a sampled task at its present version, run by the
    present harness with these people, the latest of each."""
    kept = [
        run
        for run in runs
        if run.trial == TRIAL
        and run.simulator == simulator
        and run.harness == HARNESS
        and versions.get(run.task) == run.session_version
    ]
    return latest(kept)[0]


def benchmark_sessions(
    settings: Settings, model: str, tasks: list[SessionTask], simulator: str | None
) -> list[SessionRun]:
    """The benchmark's own stored sessions of the sampled tasks, which every run is compared
    with."""
    versions = {task.id: spec.version for task, spec in tasks}
    return scored(stored_sessions(sessions_path(settings, model)), versions, simulator)


def run_sessions(
    settings: Settings, run: str, model: str, tasks: list[SessionTask], simulator: str | None
) -> list[SessionRun]:
    versions = {task.id: spec.version for task, spec in tasks}
    return scored(stored_sessions(store_path(settings, run, model)), versions, simulator)
