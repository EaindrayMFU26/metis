"""The turn's user message and reply, read from a step whose input is arguments (#366).

A step's input is *arguments* when it is a dict of what the application called the step
with, not chat messages. Three common ways of tracing an app to Langfuse record a turn
like that:

- *Langfuse's ``@observe`` decorator* records a function's arguments as
  ``{"args": [...], "kwargs": {...}}``.
- *A LangChain prompt chain*, traced with Langfuse's LangChain callback, records the
  template's variables, such as ``{"question": ..., "company": ...}``.
- *A LangGraph graph*, traced with the same callback, records the fields the graph was
  given. SkyDesk, a LangGraph airline helpdesk, records a turn like this:

      LangGraph            (chain, input {"incoming": ..., "tenant": ...}, output the state)
      ├─ model             (chain)
      │  └─ ChatOpenAI     (generation, input the conversation as chat messages)
      ├─ finish            (chain, the reply filters)
      └─ deliver           (chain)

The arguments don't say which value is the user's message, so METIS finds it by matching:
it is the value that a model call was sent as its newest user message. A LangGraph graph's
output is its final state, whose ``messages`` are LangChain's own message objects
(``"type": "ai"``), and the reply is the last ``ai`` one. The payloads below are trimmed
from turns that Langfuse 3.15's SDK and LangChain callback recorded.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from metis.core.trace_processing import (
    Message,
    Problem,
    messages_of,
    render_session,
    turns,
)
from metis.core.traces import Observation, Trace

_PROMPT = "You are SkyDesk, the customer-service assistant for Kestrel Air."
_EARLIER = "Can you check booking S2LV8R? I'm Brandt."
_EARLIER_REPLY = "Your booking S2LV8R is in economy."
_MESSAGE = "Thanks, that's all."
_DRAFT = "You're welcome. See https://elsewhere.example for travel tips."
_REPLY = "You're welcome."


def _t(second: int) -> datetime:
    return datetime(2026, 1, 1, 0, 0, second, tzinfo=UTC)


def _lc(kind: str, content: str, **extra: Any) -> dict[str, Any]:
    """A LangChain message object, as Langfuse's callback writes one on a chain step."""
    return {
        "content": content,
        "additional_kwargs": {},
        "response_metadata": {},
        "type": kind,
        "name": None,
        "id": f"{kind}-{len(content)}",
        **extra,
    }


def _graph_output() -> dict[str, Any]:
    """The state SkyDesk's graph ends the turn with. The ``finish`` node removed a link from
    the model's ``draft``, so the reply the customer got is not what the model wrote."""
    return {
        "messages": [
            _lc("system", _PROMPT),
            _lc("human", _EARLIER),
            _lc("ai", _EARLIER_REPLY),
            _lc("human", _MESSAGE),
            _lc("ai", _REPLY),
        ],
        "pending_quote": None,
        "incoming": _MESSAGE,
        "tenant": "t-1",
        "reply": _REPLY,
        "draft": _DRAFT,
        "rounds": 1,
        "route": "finish",
    }


def _model_call(
    id: str, user: object, *, parent: str = "graph", second: int = 2
) -> Observation:
    """One model call, sent the conversation so far, with ``user`` as its newest message."""
    return Observation(
        id=id,
        trace_id="t1",
        type="GENERATION",
        name="ChatOpenAI",
        parent_observation_id=parent,
        input=[
            {"role": "system", "content": _PROMPT},
            {"role": "user", "content": _EARLIER},
            {"role": "assistant", "content": _EARLIER_REPLY},
            {"role": "user", "content": user},
        ],
        output={"role": "assistant", "content": _DRAFT},
        start_time=_t(second),
    )


def _langgraph_trace(
    *,
    arguments: object = None,
    calls: tuple[Observation, ...] | None = None,
    under_fastapi: bool = False,
) -> Trace:
    """One SkyDesk turn: the ``LangGraph`` step, its model calls and its reply filter.
    ``under_fastapi`` puts FastAPI's empty request step above it, as #59 records."""
    graph_parent = "request" if under_fastapi else None
    request = Observation(
        id="request", trace_id="t1", type="SPAN", name="POST /chat", start_time=_t(0)
    )
    graph = Observation(
        id="graph",
        trace_id="t1",
        type="CHAIN",
        name="LangGraph",
        parent_observation_id=graph_parent,
        input={"incoming": _MESSAGE, "tenant": "t-1"}
        if arguments is None
        else arguments,
        output=_graph_output(),
        start_time=_t(1),
    )
    finish = Observation(
        id="finish",
        trace_id="t1",
        type="CHAIN",
        name="finish",
        parent_observation_id="graph",
        input={"draft": _DRAFT},
        output={"reply": _REPLY},
        start_time=_t(5),
    )
    if calls is None:
        calls = (_model_call("call", _MESSAGE),)
    steps = (graph, *calls, finish)
    return Trace(
        id="t1",
        session_id="s1",
        observations=(request, *steps) if under_fastapi else steps,
    )


def _two_step_trace(
    root: dict[str, Any], *, system: str, user: str, answer: str
) -> Trace:
    """A turn step with one model call below it, sent ``system`` and ``user``."""
    return Trace(
        id="t1",
        session_id="s1",
        observations=(
            Observation(id="root", trace_id="t1", start_time=_t(0), **root),
            Observation(
                id="call",
                trace_id="t1",
                type="GENERATION",
                name="OpenAI-generation",
                parent_observation_id="root",
                input=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                output={"role": "assistant", "content": answer},
                start_time=_t(1),
            ),
        ),
    )


def test_observe_arguments_passed_by_position() -> None:
    message = "Please move my booking"
    root = {
        "type": "SPAN",
        "name": "handle_turn",
        "input": {"args": [message], "kwargs": {}},
        "output": "Your booking is moved.",
    }
    trace = _two_step_trace(
        root,
        system="You are a helpdesk.",
        user=message,
        answer="Your booking is moved.",
    )
    [turn] = turns([trace])
    assert (turn.user, turn.reply) == (message, "Your booking is moved.")


def test_observe_arguments_passed_by_keyword() -> None:
    message = "Please move my booking"
    root = {
        "type": "SPAN",
        "name": "handle_turn",
        "input": {"args": [], "kwargs": {"message": message, "user_id": "u-42"}},
        "output": "Your booking is moved.",
    }
    trace = _two_step_trace(
        root,
        system="You are a helpdesk.",
        user=message,
        answer="Your booking is moved.",
    )
    [turn] = turns([trace])
    assert (turn.user, turn.reply) == (message, "Your booking is moved.")


def test_a_prompt_chain_reads_its_variables_and_its_ai_message() -> None:
    question = "How do I reset my password?"
    root = {
        "type": "CHAIN",
        "name": "RunnableSequence",
        "input": {"question": question, "company": "Acme"},
        "output": _lc("ai", "Reset it here.", tool_calls=[], invalid_tool_calls=[]),
    }
    trace = _two_step_trace(
        root,
        system="You are a helpdesk for Acme.",
        user=question,
        answer="Reset it here.",
    )
    [turn] = turns([trace])
    assert (turn.user, turn.reply) == (question, "Reset it here.")


def test_the_user_message_is_the_argument_a_model_call_was_sent() -> None:
    [turn] = turns([_langgraph_trace()])
    assert turn.dialogue_observation.name == "LangGraph"
    assert turn.user == _MESSAGE


def test_the_reply_is_the_graphs_last_ai_message_not_the_models_draft() -> None:
    [turn] = turns([_langgraph_trace()])
    assert turn.reply == _REPLY
    assert render_session((turn,)) == (
        f"## Turn 1\nUser: {_MESSAGE}\nSystem prompt: {_PROMPT}\n"
        f"Model: {_DRAFT}\nAssistant: {_REPLY}"
    )


def test_under_fastapi_the_turn_is_read_from_the_langgraph_step() -> None:
    [turn] = turns([_langgraph_trace(under_fastapi=True)])
    assert turn.dialogue_observation.name == "LangGraph"
    assert (turn.user, turn.reply) == (_MESSAGE, _REPLY)
    assert turn.target_errors == ()


def test_a_call_that_wraps_the_message_is_passed_over_for_one_sent_it_as_is() -> None:
    # A routing call runs first, and the app wraps the user's words in its own instruction.
    router = _model_call(
        "router", f"Classify as booking or refund: {_MESSAGE}", second=2
    )
    agent = _model_call("agent", _MESSAGE, second=3)
    [turn] = turns([_langgraph_trace(calls=(router, agent))])
    assert turn.user == _MESSAGE


def test_a_value_nested_in_the_arguments_is_found() -> None:
    arguments = {"request": {"text": _MESSAGE, "channel": "web"}, "tenant": "t-1"}
    [turn] = turns([_langgraph_trace(arguments=arguments)])
    assert turn.user == _MESSAGE


def test_a_value_that_only_appears_inside_the_message_is_not_the_user_message() -> None:
    # "acme" is part of what the model was sent, but the user's words are not an argument.
    arguments = {"tenant": "acme", "msg_id": "m-881"}
    call = _model_call("call", "Please move my acme booking")
    [turn] = turns([_langgraph_trace(arguments=arguments, calls=(call,))])
    assert isinstance(turn.user, Problem)


def test_with_no_match_the_judge_is_told_why_the_message_is_unreadable() -> None:
    call = _model_call("call", f"Customer says: {_MESSAGE}")
    [turn] = turns([_langgraph_trace(calls=(call,))])
    assert turn.user == Problem(
        kind="unsupported",
        detail="the step's input is arguments (dict with keys incoming, tenant), and no "
        "model call was sent any of them as the user's message",
        trace_id="t1",
        observation_id="graph",
        field="input",
    )
    transcript = render_session((turn,))
    assert isinstance(transcript, str)
    assert transcript.startswith(
        "## Turn 1\nUser: [unreadable: unsupported: the step's input is arguments"
    )


def test_a_message_that_is_only_an_image_matches_nothing() -> None:
    image = [{"type": "image_url", "image_url": {"url": "https://x.example/a.png"}}]
    [turn] = turns([_langgraph_trace(calls=(_model_call("call", image),))])
    assert isinstance(turn.user, Problem)


def test_a_wrapper_holding_the_request_body_is_passed_over_for_the_graph() -> None:
    # A step between the request and the graph records the request body, which holds the
    # same message, but it records no output, so it does not hold the turn.
    trace = _langgraph_trace(under_fastapi=True)
    wrapper = Observation(
        id="endpoint",
        trace_id="t1",
        type="SPAN",
        name="fastapi.endpoint",
        parent_observation_id="request",
        input={"body": {"message": _MESSAGE}},
        start_time=_t(1),
    )
    graph = next(o for o in trace.observations if o.id == "graph")
    observations = tuple(
        graph.model_copy(update={"parent_observation_id": "endpoint"})
        if o.id == "graph"
        else o
        for o in trace.observations
    )
    [turn] = turns(
        [trace.model_copy(update={"observations": (*observations, wrapper)})]
    )
    assert turn.dialogue_observation.name == "LangGraph"


def test_under_fastapi_with_no_match_the_turn_is_read_from_the_empty_request() -> None:
    call = _model_call("call", f"Customer says: {_MESSAGE}")
    [turn] = turns([_langgraph_trace(calls=(call,), under_fastapi=True)])
    assert turn.dialogue_observation.name == "POST /chat"


def test_langchain_message_objects_are_read_as_chat_messages() -> None:
    call = {"name": "find_booking", "args": {"code": "S2LV8R"}, "id": "c1"}
    value = {
        "messages": [
            _lc("system", _PROMPT),
            _lc("human", _EARLIER),
            _lc("ai", "", tool_calls=[{**call, "type": "tool_call"}]),
            _lc("tool", '{"fare": "economy"}', tool_call_id="c1"),
            _lc("ai", _EARLIER_REPLY),
        ]
    }
    messages = messages_of(value)
    assert not isinstance(messages, Problem)
    assert [m.role for m in messages] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert messages[2].tool_calls[0].name == "find_booking"
    assert messages[4] == Message(role="assistant", text=_EARLIER_REPLY)


def test_other_langchain_message_types_stay_unsupported() -> None:
    assert isinstance(messages_of([_lc("AIMessageChunk", "Hi")]), Problem)
