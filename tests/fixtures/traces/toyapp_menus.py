"""The agentic-eval-toyapp's three-turn session from #398, where each model call records
its own menu.

The coordinator, a ``coordinator-action`` model call under the ``agent-turn`` root, is
offered ``route_analysis`` only on turn 2, when the user attaches a report. On turn 3 the
user asks about the report without attaching it again, and the coordinator rightly asks
for it with ``clarify``. A judge given one merged menu for the session would see
``route_analysis`` on turn 3 and could fault that choice.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from metis.core.traces import Observation, Trace

BASE_MENU = ("answer", "clarify", "route_rag")


def at(turn: int, second: int) -> datetime:
    return datetime(2026, 1, 1, 0, turn, second, tzinfo=UTC)


def menu(*names: str) -> list[dict[str, Any]]:
    """A ``tools`` list in OpenAI's format, with names only."""
    return [{"type": "function", "function": {"name": name}} for name in names]


def chose(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """A model call's output that chooses one tool."""
    call = {
        "id": f"call-{name}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }
    return {"role": "assistant", "content": None, "tool_calls": [call]}


def coordinator_turn(
    turn: int,
    user: str,
    reply: str,
    *,
    tools: list[dict[str, Any]] | None,
    choice: dict[str, Any],
) -> Trace:
    """One recorded turn: the ``agent-turn`` root and its one ``coordinator-action`` call,
    offered ``tools``. ``None`` records no ``tools`` list at all."""
    trace_id = f"t{turn}"
    root = Observation(
        id=f"{trace_id}-root",
        trace_id=trace_id,
        type="AGENT",
        name="agent-turn",
        start_time=at(turn, 0),
        end_time=at(turn, 2),
        input=user,
        output=reply,
    )
    input: dict[str, Any] = {"messages": [{"role": "user", "content": user}]}
    if tools is not None:
        input["tools"] = tools
    generation = Observation(
        id=f"{trace_id}-coordinator",
        trace_id=trace_id,
        type="GENERATION",
        name="coordinator-action",
        parent_observation_id=root.id,
        start_time=at(turn, 1),
        end_time=at(turn, 1),
        input=input,
        output=choice,
    )
    return Trace(id=trace_id, session_id="s1", observations=(root, generation))


def toyapp_session() -> tuple[Trace, ...]:
    return (
        coordinator_turn(
            1,
            "What is the leave policy?",
            "Staff get 18 days.",
            tools=menu(*BASE_MENU),
            choice=chose("route_rag", {"question": "leave policy"}),
        ),
        coordinator_turn(
            2,
            "Analyse the attached report.",
            "Revenue grew 4%.",
            tools=menu(*BASE_MENU, "route_analysis"),
            choice=chose("route_analysis", {"task": "summarise"}),
        ),
        coordinator_turn(
            3,
            "Can you analyse the report I sent?",
            "Please attach the report again.",
            tools=menu(*BASE_MENU),
            choice=chose("clarify", {"question": "Please attach the report."}),
        ),
    )
