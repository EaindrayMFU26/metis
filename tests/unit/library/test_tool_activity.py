"""The helpers graders use to ask about a session's tool activity (#362).

Some apps record the model's tool choices but no ``TOOL`` observation of the tool running,
as the coordinator of agentic-eval-toyapp does. Others trace their runs but not the model's
``tool_calls``. Either is tool activity.
"""

from __future__ import annotations

import json

from metis.core.trace_processing import turns
from metis.core.traces import Observation, Trace
from metis.library.tool_activity import has_tool_activity, tool_runs


def _trace(*observations: Observation) -> Trace:
    root = Observation(id="root", trace_id="t1", input="q", output="a")
    return Trace(id="t1", session_id="s", observations=(root, *observations))


def _choice() -> Observation:
    call = {
        "id": "c1",
        "type": "function",
        "function": {"name": "route_rag", "arguments": "{}"},
    }
    return Observation(
        id="choose",
        trace_id="t1",
        type="GENERATION",
        parent_observation_id="root",
        output={"role": "assistant", "content": None, "tool_calls": [call]},
    )


def _run() -> Observation:
    return Observation(
        id="run",
        trace_id="t1",
        type="TOOL",
        name="search",
        parent_observation_id="root",
    )


def test_a_choice_with_no_run_is_tool_activity() -> None:
    assert has_tool_activity(turns([_trace(_choice())]))


def test_a_run_with_no_recorded_choice_is_tool_activity() -> None:
    assert has_tool_activity(turns([_trace(_run())]))


def test_a_turn_with_neither_has_no_tool_activity() -> None:
    reply = Observation(
        id="g",
        trace_id="t1",
        type="GENERATION",
        parent_observation_id="root",
        output=json.dumps({"role": "assistant", "content": "a"}),
    )
    assert not has_tool_activity(turns([_trace(reply)]))


def test_a_turns_runs_are_its_tool_observations() -> None:
    (turn,) = turns([_trace(_choice(), _run())])
    assert [run.id for run in tool_runs(turn)] == ["run"]
