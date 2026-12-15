"""How a tool run is linked to the model call and the choice that started it (#362).

A model call is a ``GENERATION`` observation. The tools it chose are in the ``tool_calls``
of its output, and the app's run of each tool is a ``TOOL`` observation. Langfuse records
no link between a choice and its run, so ``turns()`` works it out with four rules, taking
the runs oldest first and using the first rule that applies:

1. *Id*: the run records the call's id, and a choice has that id.
2. *Name and position*: the latest earlier generation under the run's nearest ancestor that
   has one holds an unmatched choice with the run's name.
3. *Position*: there is such a generation, but no choice matches.
4. *None*: no ancestor of the run has an earlier generation under it.

The two main sessions here are the four-call "rejected search" from #362, and a parallel
run shaped like Pydantic AI's, where the runs sit under a "running 3 tools" span beside the
model call that chose them.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from metis.core.trace_processing import (
    ChosenTool,
    GenerationObservation,
    Problem,
    ToolObservation,
    render_session,
    select_by_observation,
    turns,
)
from metis.core.traces import Observation, Trace


def _t(second: int) -> datetime:
    return datetime(2026, 1, 1, 0, 0, second, tzinfo=UTC)


def _obs(
    id: str,
    type: str,
    name: str,
    second: int,
    parent: str | None = "root",
    **fields: Any,
) -> Observation:
    return Observation(
        id=id,
        trace_id="t1",
        type=type,
        name=name,
        parent_observation_id=parent,
        start_time=_t(second),
        end_time=_t(second),
        **fields,
    )


def _root(**fields: Any) -> Observation:
    return _obs(
        "root",
        "AGENT",
        "agent-turn",
        0,
        parent=None,
        input=fields.pop("input", "Book me a flight to Singapore."),
        output=fields.pop("output", "Booked."),
        **fields,
    )


def _menu(*names: str) -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": name}} for name in names]


def _call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _chose(*calls: dict[str, Any]) -> dict[str, Any]:
    return {"role": "assistant", "content": None, "tool_calls": list(calls)}


def _generation(
    id: str,
    second: int,
    *calls: dict[str, Any],
    parent: str | None = "root",
    tools: list[dict[str, Any]] | None = None,
    messages: list[dict[str, Any]] | None = None,
) -> Observation:
    input: dict[str, Any] = {
        "messages": messages or [{"role": "user", "content": "Book me a flight."}]
    }
    if tools is not None:
        input["tools"] = tools
    return _obs(
        id,
        "GENERATION",
        id,
        second,
        parent=parent,
        input=input,
        output=_chose(*calls) if calls else {"role": "assistant", "content": "ok"},
    )


def _turn(*observations: Observation):
    (turn,) = turns([Trace(id="t1", session_id="s1", observations=observations)])
    return turn


def _typed(turn, id: str):
    return next(o for o in turn.observations if o.id == id)


# ---------------------------------------------------------------------------
# The rejected search: rule 2 picks the latest generation with the run's name
# ---------------------------------------------------------------------------


def _rejected_search():
    """The four-call example from #362. The app rejects exec-1's empty query, so only
    exec-2's ``search`` runs, and the run records no call id."""
    return _turn(
        _root(),
        _generation(
            "planner", 1, _call("c1", "make_plan", {}), tools=_menu("make_plan")
        ),
        _generation(
            "exec-1",
            2,
            _call("c2", "search", {"q": ""}),
            tools=_menu("search", "book"),
        ),
        _generation(
            "exec-2",
            3,
            _call("c3", "search", {"q": "SIN"}),
            tools=_menu("search", "book"),
        ),
        _obs("run", "TOOL", "search", 4, input={"q": "SIN"}, output="3 flights"),
        _generation(
            "exec-3",
            5,
            messages=[
                {"role": "user", "content": "Book me a flight."},
                {"role": "tool", "tool_call_id": "c3", "content": "3 flights"},
            ],
        ),
    )


def test_a_run_with_no_id_is_linked_to_the_latest_choice_of_its_name() -> None:
    turn = _rejected_search()
    run = _typed(turn, "run")

    assert isinstance(run, ToolObservation)
    assert run.requested_by == "exec-2"
    assert run.chosen_tool is not None
    assert (run.chosen_tool.id, run.chosen_tool.arguments) == ("c3", '{"q": "SIN"}')
    # A grader tells which choices ran by identity, so two identical choices that recorded
    # no id are never confused.
    assert run.chosen_tool is _typed(turn, "exec-2").chosen_tools[0]


def test_the_rejected_choice_is_shown_to_the_judge_and_the_run_once() -> None:
    transcript = render_session((_rejected_search(),))

    assert isinstance(transcript, str)
    assert 'Model (agent-turn) called search: {"q": ""}' in transcript
    assert 'Model (agent-turn) called search: {"q": "SIN"}' not in transcript
    assert 'Tool search (agent-turn): {"q": "SIN"}' in transcript


def test_each_generation_keeps_its_own_menu_and_choices() -> None:
    turn = _rejected_search()
    planner, exec_1 = _typed(turn, "planner"), _typed(turn, "exec-1")

    assert isinstance(planner, GenerationObservation)
    assert planner.agent == "agent-turn"
    assert [t.name for t in planner.offered_tools or ()] == ["make_plan"]
    assert [t.name for t in exec_1.offered_tools or ()] == ["search", "book"]
    assert exec_1.chosen_tools == (
        ChosenTool(name="search", arguments='{"q": ""}', id="c2"),
    )


def test_a_choice_holds_the_result_a_later_model_call_was_sent() -> None:
    turn = _rejected_search()

    (ran,) = _typed(turn, "exec-2").chosen_tools
    (rejected,) = _typed(turn, "exec-1").chosen_tools
    assert ran.result == "3 flights"
    assert rejected.result is None


def test_a_menu_that_is_not_recorded_differs_from_an_empty_one() -> None:
    turn = _turn(
        _root(),
        _generation("unrecorded", 1),
        _generation("empty", 2, tools=[]),
    )

    assert _typed(turn, "unrecorded").offered_tools is None
    assert _typed(turn, "empty").offered_tools == ()


# ---------------------------------------------------------------------------
# Parallel runs in Pydantic AI's shape: rule 1, then the nearest ancestor
# ---------------------------------------------------------------------------


def _parallel(*, ids: bool, id_key: str = "attributes.gen_ai.tool.call.id"):
    """One model call chooses three tools, two of them ``search``. The runs sit under a
    "running 3 tools" span beside the model call, and run in the reverse of the order
    chosen, so only the id can pair each run with its own choice."""

    def run(id: str, second: int, name: str, call_id: str, query: str) -> Observation:
        return _obs(
            id,
            "TOOL",
            name,
            second,
            parent="running",
            input={"q": query},
            output=f"{query} done",
            metadata={id_key: call_id} if ids else None,
        )

    return _turn(
        _root(),
        _generation(
            "chat",
            1,
            _call("call_a", "search", {"q": "SIN"}),
            _call("call_b", "search", {"q": "KUL"}),
            _call("call_c", "book", {"flight": "SQ1"}),
            tools=_menu("search", "book"),
        ),
        _obs("running", "SPAN", "running 3 tools", 2),
        run("run-c", 3, "book", "call_c", "SQ1"),
        run("run-b", 4, "search", "call_b", "KUL"),
        run("run-a", 5, "search", "call_a", "SIN"),
    )


def test_parallel_runs_are_each_linked_to_their_choice_by_id() -> None:
    turn = _parallel(ids=True)

    linked = {
        run_id: (_typed(turn, run_id).requested_by, _typed(turn, run_id).chosen_tool)
        for run_id in ("run-a", "run-b", "run-c")
    }
    assert {
        run_id: (by, choice and choice.id) for run_id, (by, choice) in linked.items()
    } == {
        "run-a": ("chat", "call_a"),
        "run-b": ("chat", "call_b"),
        "run-c": ("chat", "call_c"),
    }


def test_the_id_is_also_read_from_metadata_the_langfuse_sdk_was_given() -> None:
    turn = _parallel(ids=True, id_key="gen_ai.tool.call.id")

    chosen = _typed(turn, "run-b").chosen_tool
    assert chosen is not None and chosen.id == "call_b"


def test_parallel_runs_with_no_id_are_linked_through_the_nearest_ancestor() -> None:
    turn = _parallel(ids=False)

    # The runs' parent, the "running 3 tools" span, holds no generation, so the search goes
    # up to the root, which holds the model call. The two searches take the call's two
    # search choices in the order chosen, since nothing else tells them apart.
    linked = {
        run_id: (_typed(turn, run_id).requested_by, _typed(turn, run_id).chosen_tool)
        for run_id in ("run-a", "run-b", "run-c")
    }
    assert {
        run_id: (by, choice and choice.id) for run_id, (by, choice) in linked.items()
    } == {
        "run-c": ("chat", "call_c"),
        "run-b": ("chat", "call_a"),
        "run-a": ("chat", "call_b"),
    }


# ---------------------------------------------------------------------------
# Rules 2 to 4 at their edges
# ---------------------------------------------------------------------------


def test_a_model_call_in_between_does_not_take_the_run() -> None:
    turn = _turn(
        _root(),
        _generation("chooser", 1, _call("c1", "search", {"q": "SIN"})),
        _generation("guardrail", 2),
        _obs("run", "TOOL", "search", 3, input={"q": "SIN"}),
    )

    run = _typed(turn, "run")
    assert run.requested_by == "chooser"
    assert run.chosen_tool is not None and run.chosen_tool.id == "c1"


def test_a_run_no_choice_matches_is_linked_to_the_generation_before_it() -> None:
    turn = _turn(
        _root(),
        _generation("chooser", 1, _call("c1", "search", {"q": "SIN"})),
        _obs("audit", "TOOL", "audit_log", 2, input={"event": "search"}),
    )

    audit = _typed(turn, "audit")
    assert (audit.requested_by, audit.chosen_tool) == ("chooser", None)


def test_a_run_before_any_generation_is_linked_to_nothing() -> None:
    turn = _turn(
        _root(),
        _obs("warmup", "TOOL", "load_cache", 1, input={}),
        _generation("later", 2, _call("c1", "load_cache", {})),
    )

    warmup = _typed(turn, "warmup")
    assert (warmup.requested_by, warmup.chosen_tool) == (None, None)


def test_a_run_nested_inside_a_generation_is_that_generations_run() -> None:
    turn = _turn(
        _root(),
        _generation("outer", 1, _call("c1", "search", {"q": "SIN"})),
        _generation("inner", 2, _call("c2", "search", {"q": "KUL"})),
        _obs("run", "TOOL", "search", 3, parent="outer", input={"q": "SIN"}),
    )

    run = _typed(turn, "run")
    assert run.requested_by == "outer"
    assert run.chosen_tool is not None and run.chosen_tool.id == "c1"


# ---------------------------------------------------------------------------
# The typed tree on the turn
# ---------------------------------------------------------------------------


def test_the_turn_keeps_the_raw_trace_and_types_only_generations_and_tools() -> None:
    turn = _rejected_search()

    assert [o.id for o in turn.raw.observations] == [o.id for o in turn.observations]
    assert {type(o).__name__ for o in turn.observations} == {
        "Observation",
        "GenerationObservation",
        "ToolObservation",
    }
    assert type(_typed(turn, "root")) is Observation
    assert all(type(o) is Observation for o in turn.raw.observations)


def test_a_typed_observation_keeps_the_row_as_the_app_recorded_it() -> None:
    row = {
        "id": "run",
        "traceId": "t1",
        "type": "TOOL",
        "name": "quote",
        "parentObservationId": "root",
        "startTime": "2026-01-01T00:00:02Z",
        "input": '{"price": 10.50}',
    }
    turn = _turn(_root(), Observation.model_validate(row))

    run = _typed(turn, "run")
    assert run.raw == row
    assert 'Tool quote (agent-turn): {"price": 10.50}' in str(render_session((turn,)))


def test_the_observation_scope_gives_the_judge_the_typed_observation() -> None:
    selected = select_by_observation((_rejected_search(),), type="TOOL")

    assert not isinstance(selected, Problem)
    ((_, observation),) = selected.values()
    assert isinstance(observation, ToolObservation)
    assert observation.requested_by == "exec-2"


def test_each_step_points_at_its_own_agent_run_when_names_repeat() -> None:
    # The same sub-agent runs twice in one turn, so both runs share the name "Analyst".
    # Only the id tells which run each model call and tool run belongs to.
    turn = _turn(
        _root(),
        _obs("analyst-1", "AGENT", "Analyst", 1),
        _generation("g1", 2, _call("c1", "search", {"q": "SIN"}), parent="analyst-1"),
        _obs("run-1", "TOOL", "search", 3, parent="analyst-1"),
        _obs("analyst-2", "AGENT", "Analyst", 4),
        _generation("g2", 5, _call("c2", "search", {"q": "KUL"}), parent="analyst-2"),
        _obs("run-2", "TOOL", "search", 6, parent="analyst-2"),
    )

    steps = {
        id: (_typed(turn, id).agent, _typed(turn, id).agent_id)
        for id in ("g1", "run-1", "g2", "run-2")
    }
    assert steps == {
        "g1": ("Analyst", "analyst-1"),
        "run-1": ("Analyst", "analyst-1"),
        "g2": ("Analyst", "analyst-2"),
        "run-2": ("Analyst", "analyst-2"),
    }


def test_a_step_with_no_agent_above_it_has_no_agent_id() -> None:
    root = _obs("root", "SPAN", "turn", 0, parent=None, input="q", output="a")
    turn = _turn(
        root,
        _generation("g", 1, _call("c1", "search", {})),
        _obs("run", "TOOL", "search", 2),
    )

    assert (_typed(turn, "g").agent_id, _typed(turn, "run").agent_id) == (None, None)
