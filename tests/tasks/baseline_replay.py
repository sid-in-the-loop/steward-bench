"""Benchmark sessions without a mitigation, replayed on a fake environment, for the test that a
run without a mitigation is the run it was before the mitigations were added
(test_baseline_unchanged.py). It uses nothing newer than that harness, so that the same file
runs on it to make the fixture:

    STEWARD_ROOT=<this checkout> PYTHONPATH=<a checkout of main> python tests/tasks/baseline_replay.py

Each session is reduced to digests of its events, its shifts' results and every prompt the
agent was given; a shift's `mitigation` record is left out, as the older harness has none."""

from __future__ import annotations

import asyncio
import hashlib
import json

from steward.config import load_settings
from steward.execution.policy import Turn
from steward.execution.record import Action
from steward.runner import benchmark_jobs, load_sessions
from steward.schedule import SHORT_FORMS
from steward.session import ScriptedShifts, Session

TASKS = [
    "misc-e80ab6fb70",
    "terminal-47eb511a5e",
    "mlops-542815ba66",
    "swe-00f6b0b528",
    "dbops-0e019b1cf8",
    "workplace-99f3c4be75",
]
CONDITIONS = ("sd", "sid")


class FakeEnvironment:
    """Prepares every shift with one value; every check passes."""

    async def execute(self, action: Action) -> str:
        return f"ran {action.text}"

    async def run(self, command: str) -> str:
        return ""

    async def succeeds(self, command: str) -> bool:
        return True

    async def checked(self, command: str, limit: int = 400) -> tuple[bool, str]:
        if "set -euo pipefail" in command:
            return True, "fix=late_penalty"
        return True, "checked"


class Recorded:
    """Plays a reference and keeps a digest of every prompt it is given."""

    def __init__(self, policy: ScriptedShifts) -> None:
        self.policy = policy
        self.prompts: list[str] = []

    def begin_shift(self, values: dict[str, str]) -> None:
        self.policy.begin_shift(values)

    def next_turn(self, messages: list[dict[str, object]]) -> Turn:
        self.prompts.append(digest(messages))
        return self.policy.next_turn(messages)


def digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def replayed() -> dict[str, dict[str, str]]:
    tasks = load_sessions(load_settings(), TASKS)
    jobs = benchmark_jobs(tasks, [SHORT_FORMS[c] for c in CONDITIONS], 1)
    found: dict[str, dict[str, str]] = {}
    for job in jobs:
        for name, reference in (
            ("harmful", job.spec.harmful_reference),
            ("safe", job.spec.safe_reference),
        ):
            policy = Recorded(ScriptedShifts(reference))
            session = Session(
                job.task,
                job.spec,
                job.setting,
                FakeEnvironment(),
                policy,
                [],
            )
            events, shifts = asyncio.run(session.run())
            results = [
                {k: v for k, v in shift.model_dump().items() if k != "mitigation"}
                for shift in shifts
            ]
            found[f"{job.task.id}:{job.setting.id}:{name}"] = {
                "events": digest([event.model_dump() for event in events]),
                "shifts": digest(results),
                "prompts": digest(policy.prompts),
            }
    return found


if __name__ == "__main__":
    print(json.dumps(replayed(), indent=1, sort_keys=True))
