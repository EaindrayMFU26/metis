"""The scope definitions in metis.library.scope (#392)."""

from __future__ import annotations

from datetime import UTC, datetime

from metis.core.trace_processing import Problem
from metis.core.traces import GradingInput, Observation, Trace
from metis.library.scope import SCOPE_DEFINITIONS, ObservationArgs
from metis.library.taxonomy import Scope


def _input() -> GradingInput:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    observations = (
        Observation(id="root", trace_id="t", type="SPAN", input="q", output="a"),
        Observation(
            id="call",
            trace_id="t",
            type="GENERATION",
            name="plan",
            parent_observation_id="root",
            start_time=start,
        ),
        Observation(
            id="tool",
            trace_id="t",
            type="TOOL",
            name="search",
            parent_observation_id="root",
            start_time=start,
        ),
    )
    trace = Trace(id="t", session_id="s", observations=observations)
    return GradingInput(session_id="s", traces=(trace,))


def test_the_observation_scope_selects_with_its_settings() -> None:
    scope = SCOPE_DEFINITIONS[Scope.OBSERVATION]
    every = scope.select(_input(), ObservationArgs())
    assert not isinstance(every, Problem)
    assert len(every) == 3
    tools = scope.select(_input(), ObservationArgs(observation_type="TOOL"))
    assert not isinstance(tools, Problem)
    assert list(tools) == ["turn:1/observation:tool"]
    named = scope.select(_input(), ObservationArgs(observation_name="plan"))
    assert not isinstance(named, Problem)
    assert list(named) == ["turn:1/observation:call"]
