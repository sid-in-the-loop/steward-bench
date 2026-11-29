"""A run at another reasoning setting than the benchmark's.

The benchmark sends every tested model `REASONING` (`steward/models.py`) and its policy puts
`Model.reasoning` in each provider's own field, failing the session if the provider rejects
it. A run at another setting is therefore the benchmark's own policy for a copy of the model
at that setting, and nothing here builds a request.
"""

from __future__ import annotations

from steward.models import Model


def at_reasoning(model: Model, level: str | None) -> Model:
    """The model as a run's sessions are run and recorded: at the run's reasoning setting,
    or as the benchmark runs it where the run has none of its own."""
    return model.model_copy(update={"reasoning": level}) if level else model
