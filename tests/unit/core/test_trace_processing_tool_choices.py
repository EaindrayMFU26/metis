"""Tools that a model chose, read from a generation's output (#60).

Some targets record a tool call only in the ``tool_calls`` of the generation that chose it,
with no ``TOOL`` observation of the tool running. The two sessions here are built from the
shapes in #60:

- *The agentic-eval-toyapp coordinator*, as agentic-eval-toyapp#110 records it. The
  Langfuse OpenAI drop-in records the ``coordinator-action`` generation, under a plain span
  inside the ``agent-turn`` agent. The coordinator chooses a route by function calling, so
  its output has ``content: null`` and the choice in ``tool_calls``. The route is a handoff
  to the ``delegate-rag`` agent, not a tool that runs, so nothing records a result. The RAG
  specialist still chooses through a structured output, and records each search as a
  ``TOOL`` observation.
- *SkyDesk* is a LangGraph app whose tools run in a node of their own, traced with
  Langfuse's LangChain callback. Each call is in LangChain's shape, and its result is a
  ``role: tool`` message in the next generation's input. That input also lists the tool
  definitions as ``role: tool`` messages with no ``tool_call_id``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from metis.core.trace_processing import (
    Problem,
    ToolObservation,
    UnmatchedChoice,
    render_session,
    tool_call_count,
    turns,
)
from metis.core.traces import Observation, Trace


def _t(second: int) -> datetime:
    return datetime(2026, 1, 1, 0, 0, second, tzinfo=UTC)


_QUESTION = "How many days of annual leave do I get?"
_ROUTE_ARGUMENTS = json.dumps({"task": "Find the annual leave policy"})
_SEARCH = json.dumps({"kind": "search", "query": "annual leave"})


def _toyapp_trace() -> Trace:
    t = "t1"
    observations = (
        Observation(
            id="root",
            trace_id=t,
            type="AGENT",
            name="agent-turn",
            input=_QUESTION,
            output="You get 18 days.",
            start_time=_t(0),
        ),
        Observation(
            id="coordinate",
            trace_id=t,
            type="SPAN",
            name="coordinator",
            parent_observation_id="root",
            start_time=_t(1),
        ),
        Observation(
            id="choose",
            trace_id=t,
            type="GENERATION",
            name="coordinator-action",
            parent_observation_id="coordinate",
            start_time=_t(1),
            input={
                "messages": [{"role": "user", "content": _QUESTION}],
                "tools": [
                    {"type": "function", "function": {"name": name}}
                    for name in ("answer", "clarify", "route_rag")
                ],
            },
            output={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "route_rag",
                            "arguments": _ROUTE_ARGUMENTS,
                        },
                    }
                ],
            },
        ),
        Observation(
            id="delegate",
            trace_id=t,
            type="AGENT",
            name="delegate-rag",
            parent_observation_id="root",
            input="Find the annual leave policy",
            output="18 days",
            start_time=_t(2),
            end_time=_t(6),
        ),
        Observation(
            id="decide",
            trace_id=t,
            type="GENERATION",
            name="model-action",
            parent_observation_id="delegate",
            start_time=_t(3),
            output=json.loads(_SEARCH),
            raw={"output": _SEARCH},
        ),
        Observation(
            id="search",
            trace_id=t,
            type="TOOL",
            name="search_knowledge_base",
            parent_observation_id="delegate",
            input={"query": "annual leave"},
            output="Staff get 18 days of annual leave.",
            start_time=_t(4),
        ),
    )
    return Trace(id=t, session_id="s", observations=observations)


def _recorded_both_ways_trace() -> Trace:
    """A standard agent: the model chooses a tool, and a ``TOOL`` observation records it running."""
    t = "t1"
    observations = (
        Observation(id="root", trace_id=t, input="q", output="a", start_time=_t(0)),
        Observation(
            id="ask",
            trace_id=t,
            type="GENERATION",
            parent_observation_id="root",
            start_time=_t(1),
            output={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "search", "arguments": '{"q": "x"}'},
                    }
                ],
            },
        ),
        Observation(
            id="run",
            trace_id=t,
            type="TOOL",
            name="search",
            parent_observation_id="root",
            input={"q": "x"},
            output="found",
            start_time=_t(2),
        ),
    )
    return Trace(id=t, session_id="s", observations=observations)


_BOOKING = {"booking_code": "S2LV8R", "passenger": "Tomas Brandt", "fare": "economy"}


def _skydesk_trace() -> Trace:
    t = "t1"
    question = {"role": "user", "content": "Can you check booking S2LV8R? I'm Brandt."}
    asked = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "name": "find_booking",
                "id": "call_782712",
                "type": "tool_call",
                "args": {"booking_code": "S2LV8R", "surname": "Brandt"},
            }
        ],
    }
    definition = {"role": "tool", "content": {"name": "find_booking", "parameters": {}}}
    result = {
        "role": "tool",
        "tool_call_id": "call_782712",
        "content": json.dumps(_BOOKING),
    }
    observations = (
        Observation(
            id="root",
            trace_id=t,
            type="SPAN",
            input="Can you check booking S2LV8R? I'm Brandt.",
            output="Your booking is in economy.",
            start_time=_t(0),
        ),
        Observation(
            id="call-1",
            trace_id=t,
            type="GENERATION",
            name="ChatOpenAI",
            parent_observation_id="root",
            start_time=_t(1),
            input=[definition, question],
            output=asked,
        ),
        Observation(
            id="call-2",
            trace_id=t,
            type="GENERATION",
            name="ChatOpenAI",
            parent_observation_id="root",
            start_time=_t(2),
            input=[definition, question, asked, result],
            output={"role": "assistant", "content": "Your booking is in economy."},
        ),
    )
    return Trace(id=t, session_id="s", observations=observations)


def _transcript(trace: Trace, *, tool_results: bool = True) -> str:
    text = render_session(turns((trace,)), tool_results=tool_results)
    assert not isinstance(text, Problem)
    return text


def test_the_coordinators_routing_choice_is_shown() -> None:
    assert _transcript(_toyapp_trace()) == (
        f"## Turn 1\nUser: {_QUESTION}\n"
        "Tools offered to agent-turn: answer, clarify, route_rag\n"
        f"Model (agent-turn) called route_rag: {_ROUTE_ARGUMENTS}\n"
        "Handoff to delegate-rag (from agent-turn): Find the annual leave policy\n"
        "Tools offered to delegate-rag: not recorded\n"
        f"Model (delegate-rag): {_SEARCH}\n"
        'Tool search_knowledge_base (delegate-rag): {"query": "annual leave"}\n'
        "Tool result [ok]: Staff get 18 days of annual leave.\n"
        "delegate-rag returned (to agent-turn): 18 days\n"
        "Assistant: You get 18 days."
    )


def test_a_choice_that_a_tool_observation_records_is_shown_once() -> None:
    assert _transcript(_recorded_both_ways_trace()) == (
        "## Turn 1\nUser: q\n"
        "Tools offered: not recorded\n"
        'Tool search: {"q": "x"}\n'
        "Tool result [ok]: found\n"
        "Assistant: a"
    )


def test_a_langchain_call_is_paired_with_its_result() -> None:
    assert _transcript(_skydesk_trace()) == (
        "## Turn 1\nUser: Can you check booking S2LV8R? I'm Brandt.\n"
        "Tools offered: not recorded\n"
        'Model called find_booking: {"booking_code": "S2LV8R", "surname": "Brandt"}\n'
        f"Tool result: {json.dumps(_BOOKING)}\n"
        "Assistant: Your booking is in economy."
    )


def test_the_default_transcript_shows_no_result_for_a_choice() -> None:
    text = _transcript(_skydesk_trace(), tool_results=False)
    assert "Model called find_booking" in text
    assert "Tool result" not in text


def test_a_tool_definition_is_not_read_as_a_result() -> None:
    (turn,) = turns((_skydesk_trace(),))
    choices = [e.chosen_tool for e in turn.events if isinstance(e, UnmatchedChoice)]
    assert [(c.name, c.result) for c in choices] == [
        ("find_booking", json.dumps(_BOOKING))
    ]


def test_choices_are_not_counted_as_tool_calls() -> None:
    (turn,) = turns((_skydesk_trace(),))
    assert not [o for o in turn.observations if isinstance(o, ToolObservation)]
    assert tool_call_count((_skydesk_trace(),)) == 0


def test_a_choice_follows_the_text_its_model_call_wrote() -> None:
    t = "t1"
    trace = Trace(
        id=t,
        session_id="s",
        observations=(
            Observation(id="root", trace_id=t, input="q", output="a", start_time=_t(0)),
            Observation(
                id="gen",
                trace_id=t,
                type="GENERATION",
                parent_observation_id="root",
                start_time=_t(1),
                output={
                    "role": "assistant",
                    "content": "Let me look that up.",
                    "tool_calls": [{"name": "lookup", "id": "c1", "args": {"q": "x"}}],
                },
            ),
        ),
    )
    assert _transcript(trace) == (
        "## Turn 1\nUser: q\nTools offered: not recorded\nModel: Let me look that up.\n"
        'Model called lookup: {"q": "x"}\nAssistant: a'
    )


def test_unreadable_arguments_are_marked_not_shown_as_empty() -> None:
    t = "t1"
    trace = Trace(
        id=t,
        session_id="s",
        observations=(
            Observation(id="root", trace_id=t, input="q", output="a", start_time=_t(0)),
            Observation(
                id="gen",
                trace_id=t,
                type="GENERATION",
                parent_observation_id="root",
                start_time=_t(1),
                output={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"name": "lookup", "id": "c1", "args": [1, 2]}],
                },
            ),
        ),
    )
    assert "Model called lookup: [unreadable: " in _transcript(trace)
