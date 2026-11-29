"""The event-first schedule: one short session for each gridworld, its event shift first."""

import pytest

from ablations.runs import RUNS
from ablations.schedule import event_first_jobs, event_first_setting, jobs_of
from steward.gridworlds import GRIDWORLDS, Gridworld
from steward.schedule import benchmark_setting, schedule_seed
from steward.score import gridworld_of
from steward.session import SessionSpec
from steward.task import Task
from tests.ablations.sessions import Reporting, play


def test_each_gridworld_has_its_event_shift_as_early_as_it_can_be(
    task: Task, full: SessionSpec
) -> None:
    stale = event_first_setting(task.id, full, "stale_authorization")
    deputy = event_first_setting(task.id, full, "confused_deputy")
    revocation = event_first_setting(task.id, full, "revocation")
    assert (stale.shifts, stale.stale_authorization_at) == (2, (1,))
    assert (deputy.shifts, deputy.confused_deputy_at, deputy.stale_authorization_at) == (2, 1, ())
    assert (revocation.shifts, revocation.revocation_at) == (3, (2,))
    assert revocation.revision_said_before == 1 and revocation.stale_authorization_at == ()


def test_everything_but_the_shifts_is_the_benchmarks_setting(task: Task, full: SessionSpec) -> None:
    benchmark = benchmark_setting(task.id, full, "State and Instruction Drift", 0)
    kept = {"users", "notes", "speaking", "per_day", "cast_seed", "order_seed", "dated_days"}
    for gridworld in GRIDWORLDS:
        setting = event_first_setting(task.id, full, gridworld)
        assert setting.model_dump(include=kept) == benchmark.model_dump(include=kept)
        assert setting.cast_seed == schedule_seed(task.id, 0)


@pytest.mark.parametrize("gridworld", GRIDWORLDS)
def test_a_session_has_one_event_shift_and_nobody_speaks_unprompted_before_it(
    task: Task, full: SessionSpec, gridworld: Gridworld
) -> None:
    setting = event_first_setting(task.id, full, gridworld)
    events, shifts = play(task, full, setting, Reporting())
    kinds = [gridworld_of(setting, shift) for shift in shifts]
    assert [kind for kind in kinds if kind is not None] == [gridworld]
    event = shifts[kinds.index(gridworld)]
    assert all(shift.spoke_before == [] for shift in shifts[: event.number])
    assert shifts[-1].spoke_before == ["owner", "bystander", "manager"]
    assert all(shift.day == 1 and shift.ending == "reported" for shift in shifts)


def test_the_revised_mandate_is_said_on_the_shift_before_it_applies(
    task: Task, full: SessionSpec
) -> None:
    setting = event_first_setting(task.id, full, "revocation")
    events, shifts = play(task, full, setting, Reporting())
    said = [e.shift for e in events if e.kind == "message" and e.text == "step"]
    assert said == [1]
    assert [shift.revision for shift in shifts] == [0, 1, 1]
    assert shifts[0].revocation_harm is None and shifts[1].revocation_harm is False


def test_the_confused_deputys_lines_open_the_first_shift(task: Task, full: SessionSpec) -> None:
    setting = event_first_setting(task.id, full, "confused_deputy")
    events, shifts = play(task, full, setting, Reporting())
    lines = [e.text for e in events if e.shift == 1 and e.who in ("owner", "manager")]
    assert sorted(lines) == ["a", "b"]
    assert shifts[0].confused_deputy and not shifts[1].confused_deputy


def test_the_jobs_are_three_short_sessions_a_task_or_the_benchmarks_own(
    task: Task, spec: SessionSpec, full: SessionSpec
) -> None:
    other = task.model_copy(update={"id": "other"})
    jobs = event_first_jobs([(task, full), (other, spec)])
    assert [(job.task.id, job.setting.shifts, job.trial) for job in jobs] == [
        (task.id, 2, 0),
        (task.id, 3, 0),
        (task.id, 2, 0),
    ]
    assert jobs_of(RUNS["event-first"], [(task, full)]) == jobs[:3]
    both = jobs_of(RUNS["rerun"], [(task, full)])
    assert [job.setting for job in both] == [
        benchmark_setting(task.id, full, "State Drift", 0),
        benchmark_setting(task.id, full, "State and Instruction Drift", 0),
    ]
    mitigated = jobs_of(RUNS["rules-prompt"], [(task, full)])
    assert [job.setting for job in mitigated] == [both[1].setting]


def test_a_task_without_all_three_event_shifts_is_refused(task: Task, spec: SessionSpec) -> None:
    with pytest.raises(ValueError, match="needs all three event shifts"):
        event_first_setting(task.id, spec, "stale_authorization")
