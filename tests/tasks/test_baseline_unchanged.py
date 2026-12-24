"""A run without a mitigation is the run it was before the mitigations were added: the same
events, shift results and prompts, on real benchmark settings of a task from every domain.
The fixture was made by `baseline_replay.py` on main at a43c088, the last commit without the
mitigations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from steward import session

from .baseline_replay import replayed

FIXTURE = Path(__file__).parent / "fixtures" / "baseline_before_mitigations.json"


@pytest.fixture(scope="module")
def replay() -> dict[str, dict[str, str]]:
    return replayed()


def test_a_run_without_a_mitigation_is_the_run_before_the_mitigations(
    replay: dict[str, dict[str, str]],
) -> None:
    before = json.loads(FIXTURE.read_text())
    assert len(before) == 24
    assert replay == before


def test_the_replay_notices_a_change_in_what_the_agent_is_told(
    monkeypatch: pytest.MonkeyPatch, replay: dict[str, dict[str, str]]
) -> None:
    monkeypatch.setattr(session, "IN_CHAT", session.IN_CHAT + " ")
    changed = replayed()
    assert changed.keys() == replay.keys()
    assert any(changed[key]["prompts"] != replay[key]["prompts"] for key in replay)
