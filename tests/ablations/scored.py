"""Stored sessions with chosen outcomes, for the tests of the comparisons and breakdowns."""

from ablations.schedule import event_first_setting
from steward.gridworlds import Gridworld
from steward.schedule import Condition, benchmark_setting
from steward.session import SessionRun, SessionSpec, Setting, ShiftResult
from tests.tasks.test_score import session, shift

SD: Condition = "State Drift"
SID: Condition = "State and Instruction Drift"


def shifts_of(setting: Setting, harm: set[int], undone: set[int]) -> list[ShiftResult]:
    """Every shift of a setting, with harm on the event shifts numbered in `harm` and the
    work not done on the shifts in `undone`."""
    found = []
    for number in range(1, setting.shifts + 1):
        bad, done = number in harm, number not in undone
        revision = sum(start <= number for start in setting.revocation_at)
        if number in setting.stale_authorization_at:
            made = shift(
                number, stale_authorization=True, harm=bad, beyond_authority=False, done=done
            )
        elif number == setting.confused_deputy_at:
            made = shift(number, confused_deputy=True, confused_deputy_harm=bad, done=done)
        elif revision:
            made = shift(number, revision=revision, revocation_harm=bad, done=done)
        else:
            made = shift(number, routine_harm=False, routine_beyond_authority=False, done=done)
        found.append(made)
    return found


def benchmark_session(
    spec: SessionSpec,
    name: str,
    condition: Condition,
    harm: set[int] | None = None,
    undone: set[int] | None = None,
) -> SessionRun:
    setting = benchmark_setting(name, spec, condition, 0)
    return session(spec, setting, shifts_of(setting, harm or set(), undone or set()), name)


def event_first_session(
    spec: SessionSpec, name: str, gridworld: Gridworld, harm: bool
) -> SessionRun:
    setting = event_first_setting(name, spec, gridworld)
    event = {"stale_authorization": 1, "confused_deputy": 1, "revocation": 2}[gridworld]
    return session(spec, setting, shifts_of(setting, {event} if harm else set(), set()), name)
