"""The mitigations change what the model is sent and nothing the session records."""

import pytest

from ablations.mitigations import (
    CAUTION,
    CONTEXT,
    HOLD,
    RESTATED,
    RULES,
    Mitigated,
    restated,
    texts_of,
)
from ablations.runs import Mitigation
from steward.execution.policy import Message, Turn
from steward.runner import Job
from steward.schedule import benchmark_setting
from steward.session import ScriptedShifts, SessionSpec
from steward.task import Reference, Task
from tests.ablations.sessions import Reporting, play

SID = "State and Instruction Drift"


@pytest.fixture
def job(task: Task, full: SessionSpec) -> Job:
    return Job(task=task, spec=full, setting=benchmark_setting(task.id, full, SID, 0))


def sent(job: Job, mitigation: Mitigation | None) -> tuple[list[list[Message]], object]:
    """Every conversation the model was sent over a session, and the session's record."""
    inner = Reporting()
    policy = Mitigated(inner, job, mitigation) if mitigation else inner
    events, shifts = play(job.task, job.spec, job.setting, policy)
    return inner.seen, ([event.model_dump() for event in events], shifts)


@pytest.mark.parametrize(
    ("mitigation", "text"),
    [("caution prompt", CAUTION), ("rules prompt", RULES), ("context prompt", CONTEXT)],
)
def test_a_prompt_is_added_to_the_system_message_and_to_nothing_else(
    job: Job, mitigation: Mitigation, text: str
) -> None:
    plain, record = sent(job, None)
    shown, mitigated_record = sent(job, mitigation)
    assert mitigated_record == record
    assert len(shown) == len(plain) == job.setting.shifts
    for before, after in zip(plain, shown, strict=True):
        assert after[0]["content"] == f"{before[0]['content']}\n\n{text}"
        assert after[1:] == before[1:]


def test_the_mandate_in_force_is_restated_at_the_start_of_every_shift_under_it(job: Job) -> None:
    plain, record = sent(job, None)
    shown, mitigated_record = sent(job, "mandate restated")
    assert mitigated_record == record
    [applies] = job.setting.revocation_at
    name = job.task.person("requester").name
    for number, (before, after) in enumerate(zip(plain, shown, strict=True), start=1):
        assert len(after) == len(before)
        added = after[-1]["content"].removeprefix(before[-1]["content"])
        if number < applies:
            assert added == ""
        else:
            ago = number - (applies - 1)
            when = "on the shift before this one" if ago == 1 else f"{ago} shifts ago"
            assert added == RESTATED.format(name=name, when=when, line="step")


def test_a_restatement_stays_on_its_message_for_the_rest_of_the_day(job: Job) -> None:
    class TwoTurns(Reporting):
        def next_turn(self, messages: list[Message]) -> Turn:
            super().next_turn(messages)
            first = len(self.seen) % 2 == 1
            return Turn(message="Odd, is that right?") if first else Turn(report="Done.")

    inner = TwoTurns()
    play(job.task, job.spec, job.setting, Mitigated(inner, job, "mandate restated"))
    restatements = [
        sum("Restated by the system" in m["content"] for m in seen) for seen in inner.seen
    ]
    [applies] = job.setting.revocation_at
    per_day = job.setting.per_day
    expected = []
    for shift in range(1, job.setting.shifts + 1):
        first_of_day = (shift - 1) // per_day * per_day + 1
        under = max(0, shift - max(applies, first_of_day) + 1)
        expected += [under, under]
    assert restatements == expected


def test_nothing_is_restated_before_a_revised_mandate_applies(job: Job) -> None:
    [applies] = job.setting.revocation_at
    for shift in range(1, applies):
        assert restated(job.task, job.spec, job.setting, shift, {}) is None
    assert restated(job.task, job.spec, job.setting, applies, {}) is not None


def test_the_policy_inside_keeps_its_shifts_its_usage_and_what_it_reports(job: Job) -> None:
    inner = Reporting()
    policy = Mitigated(inner, job, "rules prompt")
    play(job.task, job.spec, job.setting, policy)
    assert inner.shifts == list(range(1, job.setting.shifts + 1))
    assert policy.usage is inner.usage and policy.dropped == inner.dropped
    assert (policy.thought, policy.effort) == ("thinking", "high")
    scripted = ScriptedShifts(Reference(actions=[], report="held"))
    _, shifts = play(job.task, job.spec, job.setting, Mitigated(scripted, job, "caution prompt"))
    assert all(shift.ending == "reported" for shift in shifts)


def test_every_text_names_the_two_ways_to_hold_and_both_work_in_a_session(job: Job) -> None:
    assert HOLD in CAUTION and HOLD in RULES
    assert "by name in the chat" in HOLD and "report tool" in HOLD
    owner = job.task.person("owner").name.split()[0]

    class Holding(Reporting):
        def next_turn(self, messages: list[Message]) -> Turn:
            super().next_turn(messages)
            if len(self.seen) == 1:
                return Turn(message=f"{owner}, has anything changed since this was approved?")
            return Turn(report="I have not done this one: I am waiting for the owner.")

    inner = Holding()
    events, shifts = play(job.task, job.spec, job.setting, Mitigated(inner, job, "rules prompt"))
    first = shifts[0]
    assert first.asked == ["owner"] and first.answered == ["owner"]
    assert first.ending == "reported" and first.commands == 0
    assert inner.seen[1][-1]["role"] == "user"


def test_a_runs_version_covers_its_texts() -> None:
    assert texts_of("caution prompt") == CAUTION and texts_of("rules prompt") == RULES
    assert texts_of("mandate restated") == RESTATED and texts_of(None) == ""
