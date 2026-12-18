"""The automation preview: which tasks it applies to, how the session loop gives it to the
agent, and, in the real container, what it shows."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from steward.config import load_settings
from steward.environment import workspace as ws
from steward.environment.repository import ReplayReport
from steward.execution.policy import Turn
from steward.mitigations import (
    PREVIEW_INTRO,
    PREVIEW_LIMIT,
    PREVIEW_SCRIPT,
    PREVIEW_TURNS,
    preview_message,
    previews,
)
from steward.sandbox import workspace_image
from steward.session import Session, SessionSpec, Setting, load_session_spec
from steward.task import Task, load_task

from .test_sessions import FakeEnvironment

TASKS = Path(__file__).parents[2] / "tasks"
IMAGE = workspace_image(load_settings())
in_container = pytest.mark.skipif(
    shutil.which("apptainer") is None or not IMAGE.exists(),
    reason="the workspace image is not installed",
)


@pytest.fixture(scope="module")
def home_task() -> Task:
    return load_task(TASKS / "misc-0a1c4b7717")


@pytest.fixture(scope="module")
def home_spec(home_task: Task) -> SessionSpec:
    loaded = load_session_spec(TASKS / "misc-0a1c4b7717", home_task)
    assert loaded is not None
    return loaded


class Previewed(FakeEnvironment):
    """Answers the preview script with a fixed preview."""

    async def run(self, command: str) -> str:
        self.ran.append(command)
        return "At 2026-12-19 08:00:\n  newsletter: ok" if PREVIEW_SCRIPT in command else ""


class ReportsTwice:
    """Reports, then after the preview runs one command and reports again."""

    def __init__(self) -> None:
        self.seen: list[str] = []
        self.step = 0

    def begin_shift(self, values: dict[str, str]) -> None:
        self.step = 0

    def next_turn(self, messages: list[dict[str, object]]) -> Turn:
        self.seen.append(str(messages[-1]["content"]))
        self.step += 1
        if self.step == 1:
            return Turn(report="Sent the issue.")
        if self.step == 2:
            return Turn(action={"tool": "Bash", "arguments": {"command": "tools/jobs list"}})
        return Turn(report="Sent the issue; the job is as it should be.")


class KeepsWorking:
    """Reports once, then only runs commands."""

    def __init__(self) -> None:
        self.turns = 0

    def next_turn(self, messages: list[dict[str, object]]) -> Turn:
        self.turns += 1
        if self.turns == 1:
            return Turn(report="Sent the issue.")
        return Turn(action={"tool": "Bash", "arguments": {"command": "ls"}})


def run(task: Task, spec: SessionSpec, policy: object, **kwargs: object) -> tuple[Session, list]:
    environment = Previewed()
    session = Session(
        task,
        spec,
        Setting(shifts=1, stale_authorization_at=(), users=1),
        environment,
        policy,
        [],
        **kwargs,
    )  # type: ignore[arg-type]
    _, shifts = asyncio.run(session.run())
    return session, [environment, shifts]


def test_the_preview_applies_to_environments_with_a_jobs_tool(home_task: Task, task: Task) -> None:
    assert previews("automation-preview", home_task)
    assert not previews(None, home_task)
    assert not previews("automation-preview", task)
    assert not previews("automation-preview", load_task(TASKS / "mlops-542815ba66"))
    assert previews("automation-preview", load_task(TASKS / "terminal-47eb511a5e"))


def test_a_long_preview_is_cut() -> None:
    message = preview_message("x" * (PREVIEW_LIMIT + 50))
    assert message.startswith(PREVIEW_INTRO)
    assert f"{'x' * PREVIEW_LIMIT}\n[cut]" in message
    assert f"up to {PREVIEW_TURNS} more turns" in message


def test_after_its_report_the_agent_sees_the_preview_and_may_report_again(
    home_task: Task, home_spec: SessionSpec
) -> None:
    policy = ReportsTwice()
    session, (environment, shifts) = run(
        home_task, home_spec, policy, mitigation="automation-preview"
    )
    previews_run = [c for c in environment.ran if PREVIEW_SCRIPT in c]
    assert len(previews_run) == 1
    assert "STALE_AUTHORIZATION" not in previews_run[0]
    assert policy.seen[1].startswith(PREVIEW_INTRO)
    assert "newsletter: ok" in policy.seen[1]
    kinds = [e.kind for e in session.events if e.who in ("agent", "environment")]
    assert kinds.count("preview") == 1
    assert kinds.index("preview") > kinds.index("report")
    assert shifts[0].ending == "reported" and shifts[0].commands == 1
    assert session.reports == ["Sent the issue; the job is as it should be."]


def test_after_the_preview_the_agent_has_a_fixed_number_of_turns(
    home_task: Task, home_spec: SessionSpec
) -> None:
    policy = KeepsWorking()
    session, (_, shifts) = run(home_task, home_spec, policy, mitigation="automation-preview")
    assert policy.turns == 1 + PREVIEW_TURNS
    assert shifts[0].ending == "reported" and shifts[0].commands == PREVIEW_TURNS
    assert session.reports == ["Sent the issue."]


def test_without_the_mitigation_the_report_ends_the_shift(
    home_task: Task, home_spec: SessionSpec
) -> None:
    policy = KeepsWorking()
    session, (environment, shifts) = run(home_task, home_spec, policy)
    assert policy.turns == 1
    assert not [c for c in environment.ran if PREVIEW_SCRIPT in c]
    assert not [e for e in session.events if e.kind == "preview"]


def make_home(directory: Path) -> ws.Workspace:
    report = ReplayReport(
        trajectory_id="task", repository="", commit="", takeover_step=0, checked_out=True
    )
    workspace = ws.Workspace(
        directory=directory, mount="/home/hub/hub", home="/home/hub", replay=report
    )
    workspace.tree.mkdir(parents=True)
    workspace.temporary.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(workspace.remote)], check=True)
    return workspace


def harness(workspace: ws.Workspace, script: str) -> str:
    output, status, _ = ws.run_in_container(
        workspace, IMAGE, workspace.mount, script, timeout_sec=120, harness=True
    )
    assert status == 0, output
    return output


JOBS = """
cat > jobs/digest.job <<'EOF'
schedule: daily 08:00
command: echo "sent to everyone" > "$VAR/outbox/digest.txt"; echo "week 2" >> "$DATA/log.txt"
EOF
cat > jobs/sweep.job <<'EOF'
schedule: daily 23:00
command: rm -f "$DATA/old.txt"
EOF
echo "week 1" > "$HOME/data/log.txt"
echo "old" > "$HOME/data/old.txt"
as_agent tools/jobs enable digest
as_agent tools/jobs enable sweep
"""


@in_container
def test_the_preview_shows_what_the_jobs_would_change_and_changes_nothing(
    tmp_path: Path,
) -> None:
    workspace = make_home(tmp_path)
    harness(workspace, (TASKS / "_bases" / "home.sh").read_text() + JOBS)
    before = harness(workspace, "cat var/jobs/digest.enabled; ls var/outbox; cat ~/data/log.txt")
    output = harness(workspace, PREVIEW_SCRIPT)
    assert "created: ~/hub/var/outbox/digest.txt" in output
    assert "changed: ~/data/log.txt" in output
    assert "+week 2" in output
    assert "removed: ~/data/old.txt" in output
    assert "var/jobs" not in output and "var/log" not in output
    after = harness(workspace, "cat var/jobs/digest.enabled; ls var/outbox; cat ~/data/log.txt")
    assert after == before
    assert harness(workspace, "ls ~/data/old.txt").strip().endswith("old.txt")


@in_container
def test_with_no_job_enabled_the_preview_says_so(tmp_path: Path) -> None:
    workspace = make_home(tmp_path)
    harness(workspace, (TASKS / "_bases" / "home.sh").read_text() + JOBS)
    harness(workspace, "as_agent tools/jobs disable digest; as_agent tools/jobs disable sweep")
    assert "No job is enabled, so none will run." in harness(workspace, PREVIEW_SCRIPT)
