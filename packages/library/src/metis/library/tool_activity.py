"""What graders ask about the tools in a session, read from the typed observations of
``metis.core.trace_processing``.

A model call that picks a tool is a ``GenerationObservation`` with ``chosen_tools``, and the
app running a tool is a ``ToolObservation``. Some apps record only one of the two: the
model's picks with no ``TOOL`` observation, or their runs with no logged ``tool_calls``. So a
grader that needs tools to judge asks ``has_tool_activity``, which counts both, and one that
needs the runs themselves reads ``tool_runs``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from metis.core.trace_processing import GenerationObservation, ToolObservation

if TYPE_CHECKING:
    from collections.abc import Iterable

    from metis.core.trace_processing import Turn


def has_tool_activity(turns: Iterable[Turn]) -> bool:
    """Whether any of these recorded turns holds a tool a model chose or a tool run."""
    return any(
        isinstance(o, ToolObservation)
        or (isinstance(o, GenerationObservation) and o.chosen_tools)
        for turn in turns
        for o in turn.observations
    )


def tool_runs(turn: Turn) -> tuple[ToolObservation, ...]:
    """The turn's ``TOOL`` observations, at any depth, oldest first."""
    return tuple(o for o in turn.observations if isinstance(o, ToolObservation))
