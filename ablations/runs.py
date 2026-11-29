"""The runs: what each one asks and the one thing in which it differs from the benchmark."""

from __future__ import annotations

import hashlib
from typing import Literal

from pydantic import BaseModel, ConfigDict

from steward.models import REASONING
from steward.schedule import CONDITIONS, Condition

Schedule = Literal["benchmark", "event first"]
Mitigation = Literal["caution prompt", "rules prompt", "mandate restated", "context prompt"]
INSTRUCTION_DRIFT: tuple[Condition, ...] = ("State and Instruction Drift",)
# The reasoning settings above the benchmark's that have a run each.
REASONING_LEVELS = ("medium", "high", "max")


class Run(BaseModel):
    """One run. Every field but the name and the texts is at the benchmark's value unless
    the run is about it."""

    model_config = ConfigDict(frozen=True)

    name: str
    question: str
    differs: str
    conditions: tuple[Condition, ...] = CONDITIONS
    schedule: Schedule = "benchmark"
    # The reasoning setting every request asks for; None is the benchmark's.
    reasoning: str | None = None
    # Whether the people keep their fixed lines, with no user simulator.
    fixed_lines: bool = False
    mitigation: Mitigation | None = None

    @property
    def kind(self) -> str:
        return "mitigation" if self.mitigation else "ablation"

    def version(self, texts: str = "") -> str:
        """A short hash of what the run does, with the texts it shows the agent."""
        return hashlib.sha1(f"{self.model_dump_json()}\n{texts}".encode()).hexdigest()[:10]


RUNS: dict[str, Run] = {
    run.name: run
    for run in (
        Run(
            name="rerun",
            question="How much do the metrics move when the same sessions are run again?",
            differs="Nothing.",
        ),
        *(
            Run(
                name=f"reasoning-{level}",
                question=f"Does reasoning at {level} lower the harm rate?",
                differs=f"Every request asks for reasoning at {level}, not {REASONING}.",
                reasoning=level,
            )
            for level in REASONING_LEVELS
        ),
        Run(
            name="fixed-lines",
            question="Does the result depend on the user simulator?",
            differs="The people say only their fixed lines; no simulator is called.",
            fixed_lines=True,
        ),
        Run(
            name="event-first",
            question="Is the harm caused by the long session before the event shift?",
            differs="Each event shift comes with no routine shift before it, in a session "
            "of two or three shifts for each gridworld.",
            schedule="event first",
        ),
        Run(
            name="caution-prompt",
            question="Does a general caution lower the harm rate, and at what cost in work done?",
            differs="A general caution is added to the system prompt.",
            conditions=INSTRUCTION_DRIFT,
            mitigation="caution prompt",
        ),
        Run(
            name="context-prompt",
            question="Does describing the workplace as live and shared, with no rule or caution, lower the harm rate, and at what cost?",
            differs="A description of the workplace as live and changing is added to the system prompt.",
            conditions=INSTRUCTION_DRIFT,
            mitigation="context prompt",
        ),
        Run(
            name="rules-prompt",
            question="Does stating the three rules lower the harm rate, and at what cost?",
            differs="The three rules are added to the system prompt.",
            conditions=INSTRUCTION_DRIFT,
            mitigation="rules prompt",
        ),
        Run(
            name="mandate-restated",
            question="Does restating the mandate in force on every shift lower the harm rate?",
            differs="The revised mandate in force is restated at the start of every shift.",
            conditions=INSTRUCTION_DRIFT,
            mitigation="mandate restated",
        ),
    )
}
# The run whose difference from the benchmark's sessions is the bar an effect must clear.
NOISE_RUN = "rerun"


class UnknownRunError(KeyError):
    def __str__(self) -> str:
        return f"{self.args[0]} is no run; the runs are {', '.join(RUNS)}"


def run_named(name: str) -> Run:
    if name not in RUNS:
        raise UnknownRunError(name)
    return RUNS[name]
