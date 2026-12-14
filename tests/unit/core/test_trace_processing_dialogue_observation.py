"""The turn's user message and reply, read from below an empty top step (#59).

FastAPI traces its own requests once Langfuse installs an OpenTelemetry tracer provider. The
request becomes the trace's top step, and it records no input or output. The application's
own step for the turn sits below it, so a FastAPI app traced to Langfuse has this shape:

    POST /chat                (span, input and output empty)
    ├─ fastapi.dependencies
    ├─ fastapi.endpoint
    │  └─ grantflow-turn      (span, input the user's message, output the reply)
    │     ├─ model call
    │     └─ search_docs      (tool)
    └─ fastapi.serialization

METIS reads the user's message and the reply from the dialogue observation, which is
``grantflow-turn`` here. It still reads the rest of the turn from every step in the trace.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import structlog

from metis.core.trace_processing import Problem, render_session, turns
from metis.core.traces import Observation, Trace

_QUESTION = "I need to upload a bank statement from the last 90 days. How do I send it?"
_REPLY = (
    "You can upload the bank statement online by logging into your applicant account."
)


def _t(second: int) -> datetime:
    return datetime(2026, 1, 1, 0, 0, second, tzinfo=UTC)


def _app_steps(
    parent: str | None,
    *,
    reply: str | None = _REPLY,
    turn_id: str = "turn",
    start: datetime | None = None,
) -> tuple[Observation, ...]:
    """The application's own steps: its turn span, one model call and one tool call."""
    return (
        Observation(
            id=turn_id,
            trace_id="t1",
            type="SPAN",
            name="grantflow-turn",
            parent_observation_id=parent,
            input=_QUESTION,
            output=reply,
            start_time=start or _t(3),
        ),
        Observation(
            id=f"{turn_id}-model",
            trace_id="t1",
            type="GENERATION",
            name="model",
            parent_observation_id=turn_id,
            input=[
                {"role": "system", "content": "You are GrantFlow."},
                {"role": "user", "content": _QUESTION},
            ],
            output=None if reply is None else {"role": "assistant", "content": reply},
            start_time=_t(4),
        ),
        Observation(
            id=f"{turn_id}-search",
            trace_id="t1",
            type="TOOL",
            name="search_docs",
            parent_observation_id=turn_id,
            input={"query": "bank statement"},
            output="Upload it under Documents.",
            start_time=_t(5),
        ),
    )


def _fastapi_trace(
    app_steps: tuple[Observation, ...],
    *,
    root_input: object = None,
    root_output: object = None,
    root_level: str | None = None,
    endpoint_input: object = None,
    dependency_steps: tuple[Observation, ...] = (),
) -> Trace:
    """``app_steps`` under FastAPI's request span, as #59 records it."""
    fastapi = {"scope.name": "fastapi", "scope.version": "0.162.0"}
    observations = (
        Observation(
            id="root",
            trace_id="t1",
            type="SPAN",
            name="POST /chat",
            input=root_input,
            output=root_output,
            level=root_level,
            status_message="Internal Server Error" if root_level else None,
            metadata={**fastapi, "attributes.http.route": "/chat"},
            start_time=_t(0),
        ),
        Observation(
            id="deps",
            trace_id="t1",
            type="SPAN",
            name="fastapi.dependencies",
            parent_observation_id="root",
            metadata=fastapi,
            start_time=_t(1),
        ),
        Observation(
            id="endpoint",
            trace_id="t1",
            type="SPAN",
            name="fastapi.endpoint",
            parent_observation_id="root",
            input=endpoint_input,
            metadata=fastapi,
            start_time=_t(2),
        ),
        Observation(
            id="serialize",
            trace_id="t1",
            type="SPAN",
            name="fastapi.serialization",
            parent_observation_id="root",
            metadata=fastapi,
            start_time=_t(9),
        ),
        *dependency_steps,
        *app_steps,
    )
    return Trace.from_observations("t1", "s1", observations)


def _plain_trace() -> Trace:
    """The same turn with no FastAPI steps, so ``grantflow-turn`` is the top step."""
    return Trace.from_observations("t1", "s1", _app_steps(None))


def test_fastapi_turn_is_read_from_the_app_step() -> None:
    turn = turns([_fastapi_trace(_app_steps("endpoint"))])[0]

    assert turn.dialogue_observation.id == "turn"
    assert turn.user == _QUESTION
    assert turn.reply == _REPLY
    assert turn.target_errors == ()


def test_top_step_with_an_input_is_used_as_today() -> None:
    turn = turns([_plain_trace()])[0]

    assert turn.dialogue_observation.id == "turn"
    assert turn.user == _QUESTION


@pytest.mark.parametrize("empty", [None, "", {}, []])
def test_empty_top_step_input_values(empty: object) -> None:
    turn = turns([_fastapi_trace(_app_steps("endpoint"), root_input=empty)])[0]

    assert turn.dialogue_observation.id == "turn"


def test_root_with_output_but_no_input_reads_the_child() -> None:
    trace = _fastapi_trace(_app_steps("endpoint"), root_output="<html>ok</html>")
    turn = turns([trace])[0]

    assert turn.dialogue_observation.id == "turn"
    assert turn.reply == _REPLY


def test_crashed_turn_shows_the_message_and_reports_no_reply() -> None:
    turn = turns([_fastapi_trace(_app_steps("endpoint", reply=None))])[0]

    assert turn.user == _QUESTION
    assert [(e.message, e.observation_id) for e in turn.target_errors] == [
        ("the target returned no reply", "turn")
    ]


def test_wrapper_with_a_request_body_is_skipped() -> None:
    trace = _fastapi_trace(
        _app_steps("endpoint"),
        endpoint_input={"body": {"message": _QUESTION}, "headers": {}},
    )

    assert turns([trace])[0].dialogue_observation.id == "turn"


def test_model_calls_only_fall_back_to_the_top_step() -> None:
    model_call = Observation(
        id="model",
        trace_id="t1",
        type="GENERATION",
        name="model",
        parent_observation_id="endpoint",
        input=[{"role": "user", "content": _QUESTION}],
        output={"role": "assistant", "content": "look up the upload rules"},
        start_time=_t(3),
    )
    turn = turns([_fastapi_trace((model_call,))])[0]

    assert turn.dialogue_observation.id == "root"
    assert isinstance(turn.user, Problem)
    assert turn.user.kind == "missing"


def test_message_with_a_media_reference_qualifies() -> None:
    steps = _app_steps("endpoint")
    with_media = steps[0].model_copy(
        update={"input": "see @@@langfuseMedia:type=image/png|id=m1|source=bytes@@@"}
    )
    turn = turns([_fastapi_trace((with_media, *steps[1:]))])[0]

    assert turn.dialogue_observation.id == "turn"
    assert isinstance(turn.user, Problem)
    assert turn.user.kind == "unsupported"


def test_tie_goes_to_the_earliest_and_warns() -> None:
    # The first sibling has no start time, which counts as earliest, as in ``Trace.root``.
    untimed = _app_steps("endpoint", turn_id="untimed")
    untimed = (untimed[0].model_copy(update={"start_time": None}), *untimed[1:])
    timed = _app_steps("endpoint", turn_id="timed", start=_t(3))

    with structlog.testing.capture_logs() as logs:
        turn = turns([_fastapi_trace((*timed, *untimed))])[0]

    assert turn.dialogue_observation.id == "untimed"
    assert any(entry["log_level"] == "warning" for entry in logs)


def test_using_a_lower_step_logs_info() -> None:
    with structlog.testing.capture_logs() as logs:
        turns([_fastapi_trace(_app_steps("endpoint"))])

    assert any(
        entry["log_level"] == "info" and "grantflow-turn" in str(entry)
        for entry in logs
    )


def test_top_step_used_as_today_logs_nothing() -> None:
    with structlog.testing.capture_logs() as logs:
        turns([_plain_trace()])

    assert logs == []


def test_walk_ends_on_a_parent_cycle() -> None:
    # Two steps whose parents point at each other are never reached from the top step.
    looped = tuple(
        Observation(
            id=own,
            trace_id="t1",
            type="SPAN",
            name=own,
            parent_observation_id=other,
            input=_QUESTION,
            start_time=_t(3),
        )
        for own, other in (("a", "b"), ("b", "a"))
    )

    assert turns([_fastapi_trace(looped)])[0].dialogue_observation.id == "root"


def _moderation_call(parent: str) -> Observation:
    """A content filter the application runs in a FastAPI dependency, outside its turn span."""
    return Observation(
        id="moderation",
        trace_id="t1",
        type="GENERATION",
        name="moderation-check",
        parent_observation_id=parent,
        input=[{"role": "user", "content": _QUESTION}],
        output="safe",
        start_time=_t(1),
    )


def test_fastapi_transcript_matches_the_plain_one() -> None:
    wrapped = render_session(
        turns([_fastapi_trace(_app_steps("endpoint"))]), tool_results=True
    )
    plain = render_session(turns([_plain_trace()]), tool_results=True)

    assert wrapped == plain
    assert isinstance(wrapped, str)
    assert "[target error" not in wrapped
    assert wrapped.count(_REPLY) == 1


def test_steps_outside_the_app_step_still_reach_the_transcript() -> None:
    trace = _fastapi_trace(
        _app_steps("endpoint"),
        root_level="ERROR",
        dependency_steps=(_moderation_call("deps"),),
    )
    turn = turns([trace])[0]
    text = render_session((turn,))

    assert isinstance(text, str)
    assert "[error on SPAN POST /chat: Internal Server Error]" in text
    assert "Model: safe" in text
    assert any(e.observation_id == "root" for e in turn.target_errors)


def test_crashed_turn_transcript_says_no_reply() -> None:
    text = render_session(turns([_fastapi_trace(_app_steps("endpoint", reply=None))]))

    assert isinstance(text, str)
    assert f"User: {_QUESTION}" in text
    assert text.count("[target error: the target returned no reply]") == 1


@pytest.mark.parametrize("kind", ["GUARDRAIL", "TOOL", "RETRIEVER", "EVENT"])
def test_a_single_action_step_beside_the_turn_never_qualifies(kind: str) -> None:
    # The step sits under ``fastapi.dependencies``, at the same depth as the application's
    # turn span, starts earlier, and takes the user's message as its input.
    check = Observation(
        id="check",
        trace_id="t1",
        type=kind,
        name="content-check",
        parent_observation_id="deps",
        input=_QUESTION,
        output="safe",
        start_time=_t(1),
    )
    turn = turns([_fastapi_trace(_app_steps("endpoint"), dependency_steps=(check,))])[0]

    assert turn.dialogue_observation.id == "turn"
    assert turn.reply == _REPLY


def test_tie_with_mixed_time_zones_does_not_fail() -> None:
    naive = _app_steps("endpoint", turn_id="naive")
    naive = (
        naive[0].model_copy(update={"start_time": datetime(2026, 1, 1, 0, 0, 4)}),
        *naive[1:],
    )
    aware = _app_steps("endpoint", turn_id="aware", start=_t(3))

    turn = turns([_fastapi_trace((*aware, *naive))])[0]

    assert turn.dialogue_observation.id in {"naive", "aware"}
