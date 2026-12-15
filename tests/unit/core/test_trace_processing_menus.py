"""Each model call's menu in the transcript, next to the choices it made from it (#398).

A model call is a ``GENERATION`` observation, and its menu is the ``tools`` list in its
input, read into ``GenerationObservation.offered_tools``. ``render_session`` shows a call's
menu as a ``Tools offered to <agent>:`` line when it differs from the last menu shown for
that agent, the way a system prompt is shown only the first time.

The main session is the agentic-eval-toyapp's three turns from #398, in
``tests.fixtures.traces.toyapp_menus``.
"""

from __future__ import annotations

from typing import Any

from metis.core.trace_processing import (
    GenerationObservation,
    OfferedTool,
    render_session,
    turns,
)
from metis.core.traces import Observation, Trace
from tests.fixtures.traces.toyapp_menus import (
    BASE_MENU,
    at,
    chose,
    coordinator_turn,
    menu,
    toyapp_session,
)


def _block(transcript: str, turn: int) -> str:
    """The lines of one ``## Turn N`` block of a rendered transcript."""
    return next(
        b for b in transcript.split("\n\n") if b.startswith(f"## Turn {turn}\n")
    )


def _rendered(traces: tuple[Trace, ...]) -> str:
    transcript = render_session(turns(traces))
    assert isinstance(transcript, str)
    return transcript


def _menu_lines(transcript: str) -> list[str]:
    return [
        line for line in transcript.splitlines() if line.startswith("Tools offered")
    ]


def _answered(turn: int, tools: list[dict[str, Any]] | None) -> Trace:
    """A turn where the coordinator answers, offered ``tools``."""
    return coordinator_turn(
        turn,
        f"Question {turn}",
        f"Reply {turn}",
        tools=tools,
        choice=chose("answer", {"markdown": f"Reply {turn}"}),
    )


def test_turn_3_shows_its_own_menu_without_route_analysis():
    turn_3 = _block(_rendered(toyapp_session()), 3)

    assert "Tools offered to agent-turn: answer, clarify, route_rag" in turn_3
    assert "route_analysis" not in turn_3


def test_each_turn_shows_the_menu_because_it_changes_each_time():
    assert _menu_lines(_rendered(toyapp_session())) == [
        "Tools offered to agent-turn: answer, clarify, route_rag",
        "Tools offered to agent-turn: answer, clarify, route_rag, route_analysis",
        "Tools offered to agent-turn: answer, clarify, route_rag",
    ]


def test_a_menu_is_not_repeated_while_it_stays_the_same():
    session = (_answered(1, menu(*BASE_MENU)), _answered(2, menu(*BASE_MENU)))

    transcript = _rendered(session)

    assert _menu_lines(transcript) == [
        "Tools offered to agent-turn: answer, clarify, route_rag"
    ]
    assert "Tools offered" not in _block(transcript, 2)


def test_an_empty_menu_reads_none():
    assert _menu_lines(_rendered((_answered(1, []),))) == [
        "Tools offered to agent-turn: none"
    ]


def test_an_unrecorded_menu_reads_not_recorded_once_per_agent():
    session = (_answered(1, None), _answered(2, None))

    assert _menu_lines(_rendered(session)) == [
        "Tools offered to agent-turn: not recorded"
    ]


def test_each_agent_has_its_ownmenu():
    trace = _answered(1, menu("search"))
    root = trace.observations[0]
    writer = Observation(
        id="t1-writer",
        trace_id="t1",
        type="AGENT",
        name="writer",
        parent_observation_id=root.id,
        start_time=at(1, 1),
        end_time=at(1, 1),
    )
    draft = Observation(
        id="t1-draft",
        trace_id="t1",
        type="GENERATION",
        name="draft",
        parent_observation_id=writer.id,
        start_time=at(1, 1),
        end_time=at(1, 1),
        input={"messages": [{"role": "user", "content": "Draft it."}], "tools": []},
        output={"role": "assistant", "content": "A draft."},
    )
    session = (
        trace.model_copy(update={"observations": (*trace.observations, writer, draft)}),
    )

    assert _menu_lines(_rendered(session)) == [
        "Tools offered to agent-turn: search",
        "Tools offered to writer: none",
    ]


def test_a_tools_description_is_shown_the_first_time_it_is_offered():
    described = [
        {"type": "function", "function": {"name": "answer", "description": "Reply."}},
        {"type": "function", "function": {"name": "clarify"}},
    ]
    session = (_answered(1, described), _answered(2, [*described, *menu("route_rag")]))

    transcript = _rendered(session)

    assert (
        "Tools offered to agent-turn: answer, clarify\n- answer: Reply." in transcript
    )
    assert transcript.count("- answer: Reply.") == 1


def test_a_window_starts_with_the_menu_in_force():
    session = turns((_answered(1, menu(*BASE_MENU)), _answered(2, menu(*BASE_MENU))))

    window = render_session(session[1:])

    assert isinstance(window, str)
    assert _menu_lines(window) == [
        "Tools offered to agent-turn: answer, clarify, route_rag"
    ]


# ---------------------------------------------------------------------------
# Reading a menu: the ``tools`` list in a model call's input
# ---------------------------------------------------------------------------

SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}}


def _offered(tools: list[Any]) -> tuple[OfferedTool, ...] | None:
    (turn,) = turns((_answered(1, tools),))
    [call] = [o for o in turn.observations if isinstance(o, GenerationObservation)]
    return call.offered_tools


def test_an_openai_style_menu_gives_each_tools_description_and_schema():
    entry = {
        "type": "function",
        "function": {
            "name": "search",
            "description": "Searches.",
            "parameters": SCHEMA,
        },
    }
    assert _offered([entry]) == (
        OfferedTool(
            name="search",
            description="Searches.",
            parameters=SCHEMA,
            agent="agent-turn",
        ),
    )


def test_an_anthropic_style_menu_gives_each_tools_description_and_schema():
    entry = {"name": "search", "description": "Searches.", "input_schema": SCHEMA}
    assert _offered([entry]) == (
        OfferedTool(
            name="search",
            description="Searches.",
            parameters=SCHEMA,
            agent="agent-turn",
        ),
    )


def test_menu_entries_in_another_shape_are_skipped():
    assert _offered(["search", {"type": "function"}, {"name": ""}]) == ()
