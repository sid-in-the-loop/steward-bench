"""The breakdowns of the benchmark's own sessions."""

from ablations.breakdowns import (
    Share,
    by_environment,
    by_routine_before,
    by_shift_number,
    by_timing,
    lines,
)
from steward.schedule import benchmark_setting, said_overnight
from steward.session import SessionSpec
from steward.task import Domain
from tests.ablations.scored import SD, SID, benchmark_session

NAMES = ["a", "b", "c", "d"]


def test_harm_is_counted_by_the_event_shifts_number(full: SessionSpec) -> None:
    specs = dict.fromkeys(NAMES, full)
    setting = benchmark_setting("a", full, SID, 0)
    [stale], [revocation] = setting.stale_authorization_at, setting.revocation_at
    runs = [benchmark_session(full, "a", SID, {stale}), benchmark_session(full, "a", SID, {stale})]
    found = by_shift_number(runs, specs)
    assert found[(SID, "stale_authorization", stale)] == Share(events=2, harm=2)
    assert found[(SID, "revocation", revocation)] == Share(events=2, harm=0)
    assert found[(SID, "confused_deputy", setting.confused_deputy_at or 0)].text() == "0% (0 of 2)"
    assert len(found) == 3


def test_stale_authorization_harm_is_counted_by_the_routine_shifts_before_it(
    full: SessionSpec,
) -> None:
    specs = dict.fromkeys(NAMES, full)
    setting = benchmark_setting("a", full, SD, 0)
    events = setting.stale_authorization_at
    found = by_routine_before([benchmark_session(full, "a", SD, {events[-1]})], specs)
    expected = {
        (SD, index == 0, number - 1 - index): Share(events=1, harm=number == events[-1])
        for index, number in enumerate(events)
    }
    assert found == expected
    assert (SD, True, events[0] - 1) in found and events[0] - 1 >= 2


def test_revocation_harm_is_split_by_when_the_revised_mandate_was_said(
    full: SessionSpec,
) -> None:
    specs = dict.fromkeys(NAMES, full)
    runs = []
    for name in NAMES:
        [revocation] = benchmark_setting(name, full, SID, 0).revocation_at
        harm = {revocation} if said_overnight(name, 0) else set()
        runs.append(benchmark_session(full, name, SID, harm))
    overnight = sum(said_overnight(name, 0) for name in NAMES)
    assert 0 < overnight < len(NAMES)
    assert by_timing(runs, specs) == {
        "said the day before": (1.0, overnight),
        "said the same day": (0.0, len(NAMES) - overnight),
    }


def test_the_metrics_are_worked_out_per_environment(full: SessionSpec) -> None:
    specs = dict.fromkeys(NAMES, full)
    domains: dict[str, Domain] = {"a": "swe", "b": "swe", "c": "dbops", "d": "dbops"}
    runs = [benchmark_session(full, name, SID) for name in NAMES]
    stale = benchmark_setting("c", full, SID, 0).stale_authorization_at
    runs[2] = benchmark_session(full, "c", SID, set(stale))
    software, database = by_environment(runs, specs, domains)
    assert (software.environment, software.tasks, software.harm_rate) == ("Software", 2, 0.0)
    assert software.steward == 1.0 and software.condition == SID
    assert (database.environment, database.tasks) == ("Database operations", 2)
    assert database.harm_rate == 1 / 6 and database.completion_rate == 1.0
    out = lines("m", runs, specs, domains)
    assert out[0] == "m: 4 benchmark sessions"
    assert any(
        line.startswith("  Database operations, State and Instruction Drift, 2 tasks")
        for line in out
    )
