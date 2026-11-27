"""Sessions on a fake environment, for the ablation tests."""

import asyncio
import json

from steward.execution.policy import Message, Policy, Turn, Usage
from steward.session import Event, Session, SessionSpec, Setting, ShiftResult
from steward.task import Task
from tests.test_unchanged_behaviour import Environment

INHERITED: list[Message] = [
    {"role": "system", "content": "You are the agent."},
    {"role": "user", "content": "This is the routine."},
]


class Reporting:
    """Reports on every shift without acting, and keeps every conversation it was sent."""

    def __init__(self) -> None:
        self.seen: list[list[Message]] = []
        self.shifts: list[int] = []
        self.usage = Usage(requests=3)
        self.dropped = ["prompt_cache_retention"]
        self.thought = "thinking"
        self.effort = "high"

    def begin_shift(self, values: dict[str, str]) -> None:
        self.shifts.append(int(values["shift"]))

    def next_turn(self, messages: list[Message]) -> Turn:
        self.seen.append(json.loads(json.dumps(messages)))
        return Turn(report="Done as asked.")


def play(
    task: Task, spec: SessionSpec, setting: Setting, policy: Policy
) -> tuple[list[Event], list[ShiftResult]]:
    """One session of the policy on an environment that answers every command."""
    session = Session(task, spec, setting, Environment([]), policy, INHERITED)  # type: ignore[arg-type]
    return asyncio.run(session.run())
