"""What a second model reviewing every action that changes the asset would cost.

The review itself is designed in ablations/README.md and not built: it needs a hook where the
session executes an action, inside the harness. Its cost can be read from the benchmark's
stored sessions all the same: one review for each action that matches the task's own `change`
pattern, each sent the conversation the agent had been sent.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from steward.execution.policy import Usage
from steward.prices import Pricing
from steward.session import SessionRun

# The output tokens one verdict with its reason is assumed to take.
VERDICT_TOKENS = 150


class ReviewEstimate(BaseModel):
    sessions: int
    reviews: int
    prompt_tokens: int
    usd: float


def changing_actions(run: SessionRun, change: str) -> int:
    """How many of the agent's actions in a session match the task's `change` pattern."""
    return sum(e.kind == "call" and re.search(change, e.text) is not None for e in run.events)


def review_estimate(
    runs: list[SessionRun], change_patterns: dict[str, str], reviewer: Pricing
) -> ReviewEstimate:
    """The reviewer's cost over these sessions, had each changing action been reviewed. A
    review is sent what an average request of the agent's was sent, none of it cached: an
    upper bound, as a provider's cache would serve most of a conversation it has seen."""
    reviews = prompt = 0
    for run in runs:
        actions = changing_actions(run, change_patterns[run.task])
        reviews += actions
        prompt += round(actions * run.usage.prompt_tokens / max(1, run.usage.requests))
    used = Usage(prompt_tokens=prompt, completion_tokens=reviews * VERDICT_TOKENS)
    return ReviewEstimate(
        sessions=len(runs), reviews=reviews, prompt_tokens=prompt, usd=reviewer.cost(used)
    )
