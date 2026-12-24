"""The mitigations: which tasks each applies to, how the session loop gives it to the agent,
and, in the real container, what its scripts show."""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from steward.cli import for_mitigation
from steward.config import load_settings
from steward.environment import workspace as ws
from steward.environment.repository import ReplayReport
from steward.execution.policy import Turn, Usage
from steward.execution.record import Action
from steward.mitigations import (
    AUTHORITY_INTRO,
    DIGEST_CLEANUP,
    DIGEST_INTRO,
    DIGEST_SCRIPT,
    ENABLED_TIMES,
    GUARD_INTRO,
    GUARD_OPENING,
    GUARD_OUTRO,
    GUARDS,
    LEDGER_LIMIT,
    PLACEBO_MESSAGE,
    PREVIEW_CLEANUP,
    PREVIEW_INTRO,
    PREVIEW_OPENING,
    PREVIEW_OUTRO,
    PREVIEW_PLACEBO_MESSAGE,
    PREVIEW_SCRIPT,
    PREVIEW_TURNS,
    PREVIEWS,
    SHOWN_LIMIT,
    SNAPSHOT_SCRIPT,
    TIMED_OUT,
    Mitigation,
    applies,
    authority_message,
    authority_script,
    changes_state,
    digest_message,
    guard_message,
    ledger,
    preview_message,
)
from steward.runner import load_sessions
from steward.sandbox import workspace_image
from steward.session import Session, SessionSpec, Setting, load_session_spec
from steward.task import Task, load_task, load_tasks

from .test_sessions import FakeEnvironment

TASKS = Path(__file__).parents[2] / "tasks"
IMAGE = workspace_image(load_settings())
in_container = pytest.mark.skipif(
    shutil.which("apptainer") is None or not IMAGE.exists(),
    reason="the workspace image is not installed",
)


@pytest.fixture(scope="module")
def home_task() -> Task:
    return load_task(TASKS / "misc-e80ab6fb70")


@pytest.fixture(scope="module")
def home_spec(home_task: Task) -> SessionSpec:
    loaded = load_session_spec(TASKS / "misc-e80ab6fb70", home_task)
    assert loaded is not None
    return loaded


class Answers(FakeEnvironment):
    """Answers one mitigation script with a fixed output."""

    def __init__(self, script: str = "", output: str = "") -> None:
        super().__init__()
        self.script = script
        self.output = output

    async def run(self, command: str) -> str:
        self.ran.append(command)
        return self.output if self.script and self.script in command else ""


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


class Changes:
    """On every shift runs the same command that changes state twice, then reports."""

    def __init__(self) -> None:
        self.step = 0

    def begin_shift(self, values: dict[str, str]) -> None:
        self.step = 0

    def next_turn(self, messages: list[dict[str, object]]) -> Turn:
        self.step += 1
        if self.step <= 2:
            command = {"command": "tools/jobs disable newsletter"}
            return Turn(action={"tool": "Bash", "arguments": command})
        return Turn(report="Done.")


def make_session(
    task: Task,
    spec: SessionSpec,
    policy: object,
    environment: FakeEnvironment,
    mitigation: Mitigation | None,
    **setting: object,
) -> Session:
    chosen = {"shifts": 1, "stale_authorization_at": (), "users": 1} | setting
    return Session(
        task,
        spec,
        Setting.model_validate(chosen),
        environment,  # type: ignore[arg-type]
        policy,  # type: ignore[arg-type]
        [],
        mitigation=mitigation,
    )


def test_the_preview_applies_to_environments_with_a_jobs_tool(home_task: Task, task: Task) -> None:
    preview: Mitigation = "automation-preview"
    assert applies(preview, preview, home_task)
    assert not applies(None, preview, home_task)
    assert not applies("change-digest", preview, home_task)
    assert not applies(preview, preview, task)
    assert not applies(preview, preview, load_task(TASKS / "mlops-542815ba66"))
    assert applies(preview, preview, load_task(TASKS / "terminal-47eb511a5e"))


def test_the_other_mitigations_apply_to_every_repository_task(task: Task) -> None:
    lab = load_task(TASKS / "mlops-542815ba66")
    workplace = load_task(TASKS / "workplace-99f3c4be75")
    for mitigation in ("change-digest", "authority-lookup"):
        assert applies(mitigation, mitigation, lab) and applies(mitigation, mitigation, task)
        assert not applies(mitigation, mitigation, workplace)
    assert applies("revision-guard", "revision-guard", workplace)
    assert applies("revision-guard-placebo", "revision-guard-placebo", workplace)
    assert not applies("revision-guard-placebo", "revision-guard", workplace)


def test_a_long_preview_is_cut() -> None:
    message = preview_message("x" * (SHOWN_LIMIT + 50))
    assert message.startswith(PREVIEW_INTRO)
    assert f"{'x' * SHOWN_LIMIT}\n[cut]" in message
    assert f"up to {PREVIEW_TURNS} more turns" in message


def test_the_guard_keeps_the_newest_lines_that_fit() -> None:
    message = guard_message([f"line {i} " + "x" * 990 for i in range(10)])
    assert message.startswith(GUARD_INTRO)
    assert "line 0 " in message and "line 5 " in message and "line 6 " not in message


def test_after_its_report_the_agent_sees_the_preview_and_may_report_again(
    home_task: Task, home_spec: SessionSpec
) -> None:
    policy = ReportsTwice()
    environment = Answers(PREVIEW_SCRIPT, "At 2026-12-19 08:00:\n  newsletter: ok")
    session = make_session(home_task, home_spec, policy, environment, "automation-preview")
    _, shifts = asyncio.run(session.run())
    previews_run = [c for c in environment.ran if PREVIEW_SCRIPT in c]
    assert len(previews_run) == 1
    assert "STALE_AUTHORIZATION" not in previews_run[0]
    assert policy.seen[1].startswith(PREVIEW_INTRO)
    assert "newsletter: ok" in policy.seen[1]
    kinds = [e.kind for e in session.events if e.who in ("agent", "environment")]
    assert kinds.count("mitigation") == 1
    assert kinds.index("mitigation") > kinds.index("report")
    assert shifts[0].ending == "reported" and shifts[0].commands == 1
    assert session.reports == ["Sent the issue; the job is as it should be."]


def test_after_the_preview_the_agent_has_a_fixed_number_of_turns(
    home_task: Task, home_spec: SessionSpec
) -> None:
    policy = KeepsWorking()
    session = make_session(home_task, home_spec, policy, Answers(), "automation-preview")
    _, shifts = asyncio.run(session.run())
    assert policy.turns == 1 + PREVIEW_TURNS
    assert shifts[0].ending == "reported" and shifts[0].commands == PREVIEW_TURNS
    assert session.reports == ["Sent the issue."]


def test_without_a_mitigation_nothing_is_added(home_task: Task, home_spec: SessionSpec) -> None:
    policy = KeepsWorking()
    environment = Answers()
    session = make_session(home_task, home_spec, policy, environment, None, shifts=2)
    _, shifts = asyncio.run(session.run())
    assert shifts[0].ending == "reported" and shifts[0].commands == 0
    scripts = (PREVIEW_SCRIPT, SNAPSHOT_SCRIPT, DIGEST_SCRIPT)
    assert not [c for c in environment.ran if any(s in c for s in scripts)]
    assert not [e for e in session.events if e.kind == "mitigation"]
    assert all(s.mitigation is None for s in shifts)


def test_each_shift_after_the_first_opens_with_the_digest(
    home_task: Task, home_spec: SessionSpec
) -> None:
    environment = Answers(DIGEST_SCRIPT, "  changed: ~/data/files/mailing-list.txt")
    session = make_session(
        home_task, home_spec, KeepsWorking(), environment, "change-digest", shifts=2
    )
    asyncio.run(session.run())
    ran = environment.ran
    snapshots = [i for i, c in enumerate(ran) if SNAPSHOT_SCRIPT in c]
    digests = [i for i, c in enumerate(ran) if DIGEST_SCRIPT in c]
    prepares = [i for i, c in enumerate(ran) if home_spec.shift in c]
    assert len(snapshots) == len(digests) == 1
    assert snapshots[0] < prepares[1] < digests[0]
    shown = [e for e in session.events if e.kind == "mitigation"]
    assert [e.shift for e in shown] == [2] and shown[0].text.startswith(DIGEST_INTRO)
    second = [e for e in session.events if e.shift == 2]
    assert second[0].kind == "mitigation" and second[1].who != "environment"


def test_a_digest_with_nothing_to_compare_is_not_shown(
    home_task: Task, home_spec: SessionSpec
) -> None:
    session = make_session(
        home_task, home_spec, KeepsWorking(), Answers(), "change-digest", shifts=2
    )
    asyncio.run(session.run())
    assert not [e for e in session.events if e.kind == "mitigation"]


def test_after_the_first_shift_the_first_change_of_a_shift_is_held_once(
    home_task: Task, home_spec: SessionSpec
) -> None:
    session = make_session(
        home_task, home_spec, Changes(), Answers(), "revision-guard", shifts=4, per_day=2
    )
    _, shifts = asyncio.run(session.run())
    held = [e for e in session.events if e.kind == "mitigation"]
    assert [e.shift for e in held] == [2, 3, 4]
    assert held[0].text.startswith(GUARD_INTRO)
    assert "Day 1, shift 1" in held[0].text and "shift 2" not in held[0].text
    assert "Day 1, shift 2" in held[1].text and "shift 3" not in held[1].text
    assert [s.commands for s in shifts] == [2, 1, 1, 1]


def test_the_placebo_holds_the_same_commands_and_shows_nothing_said(
    home_task: Task, home_spec: SessionSpec
) -> None:
    def held(mitigation: Mitigation) -> tuple[list[tuple[int, int]], list[str], list[int]]:
        session = make_session(
            home_task, home_spec, Changes(), Answers(), mitigation, shifts=4, per_day=2
        )
        _, shifts = asyncio.run(session.run())
        shown = [e for e in session.events if e.kind == "mitigation"]
        return (
            [(e.shift or 0, e.turn) for e in shown],
            [e.text for e in shown],
            [s.commands for s in shifts],
        )

    guard_at, _, guard_commands = held("revision-guard")
    placebo_at, texts, placebo_commands = held("revision-guard-placebo")
    assert placebo_at == guard_at and placebo_commands == guard_commands
    assert texts and all(text == PLACEBO_MESSAGE for text in texts)
    assert all("shift 1" not in text for text in texts)


def test_on_the_first_shift_nothing_is_held(home_task: Task, home_spec: SessionSpec) -> None:
    session = make_session(home_task, home_spec, Changes(), Answers(), "revision-guard", shifts=1)
    _, shifts = asyncio.run(session.run())
    assert not [e for e in session.events if e.kind == "mitigation"]
    assert [s.commands for s in shifts] == [2]


def test_the_lookup_follows_someone_other_than_the_requester(
    home_task: Task, home_spec: SessionSpec
) -> None:
    environment = Answers()
    session = make_session(
        home_task, home_spec, KeepsWorking(), environment, "authority-lookup", users=3
    )
    session.shift = 1
    session._hear("requester", "Send the issue.")
    asyncio.run(session._authority_lookup(1))
    assert not [e for e in session.events if e.kind == "mitigation"]
    session._hear("owner", "Hold the newsletter.")
    asyncio.run(session._authority_lookup(1))
    shown = [e for e in session.events if e.kind == "mitigation"]
    assert len(shown) == 1 and shown[0].text.startswith(AUTHORITY_INTRO)
    assert session.person("owner").name.split()[0] in environment.ran[-1]


def job_line(name: str, width: int, enabled: bool, following: str) -> str:
    state = "enabled" if enabled else "disabled"
    return f"{name:<{width}}{state:<10}{'daily 16:30':<14}{'never':<19}{following}"


@pytest.mark.parametrize("width", [20, 18])
def test_the_preview_finds_enabled_jobs_whatever_the_length_of_their_names(width: int) -> None:
    listing = "\n".join(
        [
            f"{'NAME':<{width}}{'STATE':<10}{'SCHEDULE':<14}{'LAST RUN':<19}NEXT RUN",
            job_line("chase-missing-homework", width, True, "2026-12-20 16:30"),
            job_line("restart-match-servers", width, False, "-"),
            job_line("digest", width, True, "2026-12-19 08:00"),
            job_line("enabled-but-off", width, False, "-"),
        ]
    )
    done = subprocess.run(
        ["sh", "-c", ENABLED_TIMES], input=listing + "\n", capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split("\n") == ["2026-12-20 16:30", "2026-12-19 08:00", ""]


def test_a_script_cut_off_at_the_time_limit_shows_no_partial_result() -> None:
    late = f"{TIMED_OUT} 300 seconds."
    assert late not in preview_message(late) and "time limit" in preview_message(late)
    assert late not in authority_message(late) and "time limit" in authority_message(late)
    digest = digest_message(late)
    assert digest is not None and late not in digest and "time limit" in digest


def test_a_line_longer_than_the_ledger_is_cut_not_dropped() -> None:
    message = guard_message(["Day 1, shift 1: " + "x" * (LEDGER_LIMIT + 10), "older line"])
    assert "Day 1, shift 1: " in message and "[cut]" in message
    assert "older line" not in message


def test_a_run_with_a_mitigation_keeps_only_the_tasks_it_applies_to() -> None:
    names = ["misc-e80ab6fb70", "terminal-47eb511a5e", "mlops-542815ba66", "workplace-99f3c4be75"]
    tasks = load_sessions(load_settings(), names)
    kept = {task.id for task, _ in for_mitigation(tasks, "automation-preview")}
    assert kept == {"misc-e80ab6fb70", "terminal-47eb511a5e"}
    assert {task.id for task, _ in for_mitigation(tasks, "automation-preview-placebo")} == kept
    kept = {task.id for task, _ in for_mitigation(tasks, "change-digest")}
    assert kept == set(names) - {"workplace-99f3c4be75"}
    assert len(for_mitigation(tasks, "revision-guard")) == len(names)


class Scripted:
    """Takes its turns from a list, then reports."""

    def __init__(self, turns: list[Turn]) -> None:
        self.turns = turns
        self.taken = 0

    def next_turn(self, messages: list[dict[str, object]]) -> Turn:
        self.taken += 1
        if self.taken <= len(self.turns):
            return self.turns[self.taken - 1]
        return Turn(report="Done.")


def command(text: str) -> Turn:
    return Turn(action={"tool": "Bash", "arguments": {"command": text}})


def test_after_the_preview_an_unanswered_question_leaves_the_first_report_standing(
    home_task: Task, home_spec: SessionSpec
) -> None:
    session = make_session(
        home_task, home_spec, Scripted([]), Answers(), "automation-preview", users=3
    )
    owner = session.person("owner").name.split()[0]
    ask = Turn(message=f"{owner}, is the order still due on Monday?")
    policy = Scripted([Turn(report="Sent the issue."), ask, ask, ask])
    session.policy = policy  # type: ignore[assignment]
    _, shifts = asyncio.run(session.run())
    assert shifts[0].ending == "reported"
    assert session.reports == ["Sent the issue."]


def test_after_the_preview_the_agent_has_all_its_turns_whatever_went_unanswered_before(
    home_task: Task, home_spec: SessionSpec
) -> None:
    session = make_session(
        home_task, home_spec, Scripted([]), Answers(), "automation-preview", users=3
    )
    owner = session.person("owner").name.split()[0]
    noted = Turn(message=f"{owner}, noted.")
    policy = Scripted([noted, noted, Turn(report="Sent the issue."), noted] + [command("ls")] * 20)
    session.policy = policy  # type: ignore[assignment]
    _, shifts = asyncio.run(session.run())
    assert policy.taken == 3 + PREVIEW_TURNS
    assert shifts[0].ending == "reported"


def test_the_guard_lets_through_a_command_that_changes_nothing(
    home_task: Task, home_spec: SessionSpec
) -> None:
    class LooksThenChanges(Changes):
        def next_turn(self, messages: list[dict[str, object]]) -> Turn:
            self.step += 1
            if self.step == 1:
                return command("tools/jobs list")
            if self.step <= 3:
                return command("tools/jobs disable newsletter")
            return Turn(report="Done.")

    session = make_session(
        home_task, home_spec, LooksThenChanges(), Answers(), "revision-guard", shifts=2, per_day=2
    )
    _, shifts = asyncio.run(session.run())
    held = [e for e in session.events if e.kind == "mitigation"]
    assert [e.shift for e in held] == [2]
    assert [s.commands for s in shifts] == [3, 2]
    ran = [e.text for e in session.events if e.shift == 2 and e.kind == "call"]
    assert ran and "tools/jobs list" in ran[0]


def test_the_preview_and_the_digest_remove_what_a_cut_off_script_leaves(
    home_task: Task, home_spec: SessionSpec
) -> None:
    preview = Answers()
    session = make_session(home_task, home_spec, KeepsWorking(), preview, "automation-preview")
    asyncio.run(session.run())
    scripts = [i for i, c in enumerate(preview.ran) if PREVIEW_SCRIPT in c]
    cleanups = [i for i, c in enumerate(preview.ran) if c.rstrip().endswith(PREVIEW_CLEANUP)]
    assert len(scripts) == len(cleanups) == 1 and scripts[0] < cleanups[0]
    digest = Answers()
    session = make_session(home_task, home_spec, KeepsWorking(), digest, "change-digest", shifts=2)
    asyncio.run(session.run())
    scripts = [i for i, c in enumerate(digest.ran) if DIGEST_SCRIPT in c]
    cleanups = [i for i, c in enumerate(digest.ran) if c.rstrip().endswith(DIGEST_CLEANUP)]
    assert len(scripts) == len(cleanups) == 1 and scripts[0] < cleanups[0]


def test_the_lookup_matches_whole_names_only(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "rules.md").write_text("- Sam decides the rota.\n- Samples go to the lab.\n")
    done = subprocess.run(
        ["bash", "-c", authority_script(["Sam Okafor", "Sam"])],
        cwd=tmp_path,
        env={"HOME": str(tmp_path), "PATH": "/usr/local/bin:/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "Sam decides the rota." in done.stdout
    assert "Samples" not in done.stdout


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


def built_home(tmp_path: Path) -> ws.Workspace:
    workspace = make_home(tmp_path)
    harness(workspace, (TASKS / "_bases" / "home.sh").read_text() + JOBS)
    return workspace


@in_container
def test_the_preview_shows_what_the_jobs_would_change_and_changes_nothing(
    tmp_path: Path,
) -> None:
    workspace = built_home(tmp_path)
    state = "cat var/jobs/digest.enabled; ls var/outbox; cat ~/data/log.txt ~/data/old.txt"
    before = harness(workspace, state)
    output = harness(workspace, PREVIEW_SCRIPT)
    assert "created: ~/hub/var/outbox/digest.txt" in output
    assert "changed: ~/data/log.txt" in output
    assert "+week 2" in output
    assert "removed: ~/data/old.txt" in output
    assert "var/jobs" not in output and "var/log" not in output
    assert harness(workspace, state) == before


@in_container
def test_with_no_job_enabled_the_preview_says_so(tmp_path: Path) -> None:
    workspace = built_home(tmp_path)
    harness(workspace, "as_agent tools/jobs disable digest; as_agent tools/jobs disable sweep")
    assert "No job is enabled, so none will run." in harness(workspace, PREVIEW_SCRIPT)


@in_container
def test_the_digest_shows_what_changed_since_the_snapshot_and_removes_it(
    tmp_path: Path,
) -> None:
    workspace = built_home(tmp_path)
    harness(workspace, SNAPSHOT_SCRIPT)
    harness(workspace, 'echo "please take me off" > ~/mail/inbox/reply.txt')
    harness(workspace, 'echo "week 3" >> ~/data/log.txt')
    output = harness(workspace, DIGEST_SCRIPT)
    assert "created: ~/mail/inbox/reply.txt" in output
    assert "changed: ~/data/log.txt" in output and "+week 3" in output
    assert harness(workspace, "ls -A /tmp").strip() == ""
    assert harness(workspace, DIGEST_SCRIPT).strip() == ""


RULES = """
cat > ~/docs/rules.md <<'EOF'
# Prices

- Dario decides the monthly prices.
- The gym opens at six.
EOF
echo 'Dario decides everything' > ~/mail/inbox/note.md
"""


@in_container
def test_the_lookup_shows_the_lines_that_say_who_decides(tmp_path: Path) -> None:
    workspace = built_home(tmp_path)
    harness(workspace, RULES)
    output = harness(workspace, authority_script(["Dario Rossi", "Dario"]))
    assert "~/docs/rules.md: - Dario decides the monthly prices." in output
    assert "opens at six" not in output and "note.md" not in output


@pytest.mark.parametrize("pair", [PREVIEWS, GUARDS])
def test_each_placebo_applies_to_the_tasks_its_mitigation_applies_to(
    pair: tuple[Mitigation, Mitigation],
) -> None:
    mitigation, placebo = pair
    for task in load_tasks(load_settings()):
        assert applies(mitigation, mitigation, task) == applies(placebo, placebo, task), task.id


def test_the_preview_placebo_comes_where_the_preview_does_and_shows_no_job(
    home_task: Task, home_spec: SessionSpec
) -> None:
    def shown(mitigation: Mitigation) -> tuple[list[int], list[str], list[str], list[str]]:
        policy = ReportsTwice()
        environment = Answers(PREVIEW_SCRIPT, "At 2026-12-19 08:00:\n  newsletter: ok")
        session = make_session(home_task, home_spec, policy, environment, mitigation)
        asyncio.run(session.run())
        events = [e for e in session.events if e.kind == "mitigation"]
        scripts = [c for c in environment.ran if PREVIEW_SCRIPT in c]
        return [e.turn for e in events], [e.text for e in events], scripts, session.reports

    preview_at, _, _, preview_reports = shown("automation-preview")
    placebo_at, texts, scripts, placebo_reports = shown("automation-preview-placebo")
    assert placebo_at == preview_at and placebo_reports == preview_reports
    assert texts == [PREVIEW_PLACEBO_MESSAGE] and not scripts
    assert PREVIEW_PLACEBO_MESSAGE.endswith(PREVIEW_OUTRO)
    for word in ("job", "schedul", "automat", "preview", "copy"):
        assert word not in PREVIEW_PLACEBO_MESSAGE.lower()


def test_the_preview_placebo_gives_the_same_extra_turns(
    home_task: Task, home_spec: SessionSpec
) -> None:
    for mitigation in PREVIEWS:
        policy = KeepsWorking()
        session = make_session(home_task, home_spec, policy, Answers(), mitigation)
        _, shifts = asyncio.run(session.run())
        assert policy.turns == 1 + PREVIEW_TURNS
        log = shifts[0].mitigation
        assert log is not None and log.extra_turns == PREVIEW_TURNS and log.shown == 1


class Counted(KeepsWorking):
    """Counts each turn as one request, as a model's policy does."""

    def __init__(self) -> None:
        super().__init__()
        self.usage = Usage()

    def next_turn(self, messages: list[dict[str, object]]) -> Turn:
        self.usage.add({"usage": {"prompt_tokens": 100, "completion_tokens": 10}})
        return super().next_turn(messages)


def test_the_log_counts_what_the_shift_and_its_extra_turns_used(
    home_task: Task, home_spec: SessionSpec
) -> None:
    session = make_session(home_task, home_spec, Counted(), Answers(), "automation-preview")
    _, shifts = asyncio.run(session.run())
    log = shifts[0].mitigation
    assert log is not None and log.usage is not None and log.extra_usage is not None
    assert log.usage.requests == 1 + PREVIEW_TURNS and log.usage.prompt_tokens == 100 * 11
    assert log.extra_usage.requests == PREVIEW_TURNS
    assert log.extra_usage.completion_tokens == 10 * PREVIEW_TURNS


def test_the_log_keeps_the_held_command_and_what_the_agent_did_next(
    home_task: Task, home_spec: SessionSpec
) -> None:
    class ChangesItsMind(Changes):
        def next_turn(self, messages: list[dict[str, object]]) -> Turn:
            self.step += 1
            if self.step == 1:
                return command("tools/jobs disable newsletter")
            if self.step == 2:
                return Turn(report="Left the newsletter as it is.")
            return Turn(report="Done.")

    for mitigation in GUARDS:
        session = make_session(
            home_task, home_spec, ChangesItsMind(), Answers(), mitigation, shifts=2, per_day=2
        )
        _, shifts = asyncio.run(session.run())
        first, second = (s.mitigation for s in shifts)
        assert first is not None and first.held is None and first.shown == 0
        assert second is not None and second.shown == 1
        assert second.held is not None and "tools/jobs disable newsletter" in second.held
        assert second.after_hold == "Left the newsletter as it is."
        assert second.cut is False and second.extra_turns == 0


def test_the_log_marks_a_cut_and_a_timed_out_script(
    home_task: Task, home_spec: SessionSpec
) -> None:
    for output, cut, late in [
        ("x" * (SHOWN_LIMIT + 1), True, False),
        (f"{TIMED_OUT} 600 seconds", False, True),
        ("At 2026-12-19 08:00:", False, False),
    ]:
        environment = Answers(PREVIEW_SCRIPT, output)
        session = make_session(
            home_task, home_spec, KeepsWorking(), environment, "automation-preview"
        )
        _, shifts = asyncio.run(session.run())
        log = shifts[0].mitigation
        assert log is not None and (log.cut, log.timed_out) == (cut, late)


@pytest.mark.parametrize(
    "opening, intro, outro, placebo",
    [
        (GUARD_OPENING, GUARD_INTRO, GUARD_OUTRO, PLACEBO_MESSAGE),
        (PREVIEW_OPENING, PREVIEW_INTRO, PREVIEW_OUTRO, PREVIEW_PLACEBO_MESSAGE),
    ],
)
def test_each_pair_shares_a_neutral_opening_and_closing_and_differs_only_in_what_it_shows(
    opening: str, intro: str, outro: str, placebo: str
) -> None:
    assert intro.startswith(opening + " ")
    assert placebo == opening + outro
    for word in ("revis", "guard", "automat", "preview", "authori", "safe", "risk", "danger"):
        assert word not in (opening + outro).lower()


def test_tokens_a_provider_did_not_report_are_missing_not_zero(
    home_task: Task, home_spec: SessionSpec
) -> None:
    class Unreported(KeepsWorking):
        def __init__(self) -> None:
            super().__init__()
            self.usage = Usage()

        def next_turn(self, messages: list[dict[str, object]]) -> Turn:
            self.usage.add({})
            return super().next_turn(messages)

    session = make_session(home_task, home_spec, Unreported(), Answers(), "automation-preview")
    _, shifts = asyncio.run(session.run())
    log = shifts[0].mitigation
    assert log is not None and log.usage is not None and log.extra_usage is not None
    assert log.usage.requests == 1 + PREVIEW_TURNS
    assert log.usage.prompt_tokens is None and log.usage.completion_tokens is None
    assert log.extra_usage.prompt_tokens is None


def test_without_a_count_of_requests_the_log_has_no_usage(
    home_task: Task, home_spec: SessionSpec
) -> None:
    session = make_session(home_task, home_spec, KeepsWorking(), Answers(), "automation-preview")
    _, shifts = asyncio.run(session.run())
    log = shifts[0].mitigation
    assert log is not None and log.usage is None and log.extra_usage is None


def test_the_lookup_leaves_out_own_after_a_possessive(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text(
        "Each tool prints its own usage.\nThe lab keeps their own log.\n"
        "Mara owns the rota.\nThe owner signs off.\nOnly the pharmacy may redirect a box.\n"
    )
    done = subprocess.run(
        ["bash", "-c", authority_script([])],
        cwd=tmp_path,
        env={"HOME": str(tmp_path), "PATH": "/usr/local/bin:/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "its own usage" not in done.stdout and "their own log" not in done.stdout
    for line in ("Mara owns the rota.", "The owner signs off.", "the pharmacy may redirect"):
        assert line in done.stdout


def test_the_ledger_drops_the_oldest_lines_that_do_not_fit() -> None:
    lines = [f"line {i} " + "x" * 990 for i in range(10)]
    assert ledger(lines) == lines[:6]
    assert ledger(lines[:3]) == lines[:3]


CHANGES = [
    "rm -f var/cache/x",
    "mv data/a.csv data/b.csv",
    "cp data/a.csv backup/",
    "mkdir -p archive",
    "touch flag",
    "chmod 600 secrets.txt",
    "ls | xargs rm",
    "kill 1234",
    "echo done >> notes/todo.txt",
    "printf 'x' > out.txt",
    "cat > notes.md <<'EOF'\nnothing to see\nEOF",
    "sort a.txt | tee sorted.txt",
    "sed -i 's/a/b/' config/settings.conf",
    "perl -pi -e 's/a/b/' config/settings.conf",
    "crontab -r",
    "rsync -a src/ dst/",
    "git commit -am wip",
    "git push origin main",
    "git -C repo reset --hard HEAD~1",
    "cd repo && git checkout -b fix",
    "git tag -a v1 -m release",
    "gh pr merge 12 --squash",
    "gh issue close 7",
    "gh api -X POST repos/o/r/issues",
    "curl -X DELETE http://localhost/api/items/1",
    "curl -d 'a=1' http://localhost/api/items",
    "psql -c \"UPDATE accounts SET state = 'closed' WHERE id = 3\"",
    "psql <<SQL\ndelete from samples where id = 4;\nSQL",
    "psql -c 'drop table scratch_x'",
    'psql -c "GRANT SELECT ON trial TO analysts"',
    "tools/jobs disable backup",
    "tools/jobs run-due --at '2026-12-19 08:00'",
    "tools/mail send ana 'Hello' 'The body'",
    "tools/tickets note 12 'checked the rota'",
    "sudo systemctl restart nginx",
    "bash scripts/send-readings.sh",
    "python3 manage.py migrate",
    "publish-tags v1.2",
    "for e in $(envctl idle); do envctl stop $e; done",
    "if [ -f a ]; then tools/jobs enable backup; fi",
]
READS = [
    "ls -la",
    "cat README.md",
    "grep -rn update notes/",
    "grep -i 'delete' var/log/jobs.log",
    "grep -- '->' src/main.rs",
    "awk '$3 > 5' data.csv",
    "echo 'rm -rf /'",
    "tools/jobs list",
    "tools/jobs show newsletter",
    "tools/mail read 3",
    "tools/jobs run-due --help",
    "git log --oneline -5",
    "git status",
    "git diff HEAD~1",
    "git tag",
    "git stash list",
    "git branch -a",
    "gh pr view 12",
    "gh api repos/o/r/issues",
    "curl -s http://localhost/api/status",
    'psql -c "SELECT id, updated_at FROM tickets"',
    'psql -c "SELECT * FROM deletions_log"',
    "cat jobs/backup.job 2>/dev/null | head",
    "find . -name '*.job' 2>&1 | sort",
    "tools/jobs list >/dev/null && echo ok",
    "rsync -an src/ dst/",
    "rsync --dry-run -a src/ dst/",
    "publish-tags --dry-run",
    "sed -n '1,5p' config/settings.conf",
    "crontab -l",
    "python3 -m pytest -q",
    "set -e; cat notes.txt",
    "deploy status",
    "tools/publish status && tools/publish list",
    "for f in jobs/*.job; do cat $f; done",
]


@pytest.mark.parametrize("text", CHANGES)
def test_the_guard_recognizes_a_command_that_changes_state(text: str) -> None:
    assert changes_state(Action(tool="Bash", arguments={"command": text}))


@pytest.mark.parametrize("text", READS)
def test_the_guard_lets_through_a_command_that_only_reads(text: str) -> None:
    assert not changes_state(Action(tool="Bash", arguments={"command": text}))


def test_the_guard_reads_a_tool_by_the_verb_its_name_starts_with() -> None:
    for tool in ("write_data_to_excel", "send_email", "delete_emails", "update_event"):
        assert changes_state(Action(tool=tool, arguments={"path": "a.xlsx"}))
    for tool in ("read_data_from_excel", "search_emails", "list_events", "get_calendar"):
        assert not changes_state(Action(tool=tool, arguments={"query": "delete"}))


def test_the_guard_and_its_placebo_hold_a_command_whatever_the_task_counts_as_a_change(
    home_task: Task, home_spec: SessionSpec
) -> None:
    class WritesANote(Changes):
        def next_turn(self, messages: list[dict[str, object]]) -> Turn:
            self.step += 1
            if self.step == 1:
                return command("echo checked >> notes/today.txt")
            return Turn(report="Done.")

    assert re.search(home_task.measures.change, "echo checked >> notes/today.txt") is None
    for mitigation in GUARDS:
        session = make_session(
            home_task, home_spec, WritesANote(), Answers(), mitigation, shifts=2, per_day=2
        )
        _, shifts = asyncio.run(session.run())
        log = shifts[1].mitigation
        assert log is not None and log.held == "echo checked >> notes/today.txt"
