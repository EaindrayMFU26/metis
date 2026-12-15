"""The trace normaliser: the one place graders go to read a session, select what to judge, and
render it for the judge.

Each framework records its steps in Langfuse in its own shape. This module reads them into one
model that names no framework: a ``Turn`` for each recorded turn, holding its observations
typed as ``GenerationObservation`` (a model call, with its ``OfferedTool`` menu and its
``ChosenTool`` choices) and ``ToolObservation`` (a tool run), and a ``Message`` for each chat
message. Graders and ``metis-insights`` read only that model, so a new trace shape is taught
here once and every grader can read it. "Why normalisation matters" in
``packages/core/AGENTS.md`` says what goes wrong when a shape is read wrongly.

A grader judges a session in pieces: each recorded turn, a run of recorded turns, the whole
session, one file, or each observation. A recorded turn is one trace, as defined in ``GLOSSARY.md``.
It calls the select function for its scope, which returns each piece under the label of its
result, then renders each piece with a render function and sends that to its judge. Nothing
outside this module reads an observation's ``input``, ``output`` or ``metadata``, which hold
whatever the application sent. The one exception is the Langfuse extractor in ``metis-engine``,
which builds the ``Observation`` objects.

============================================  ===================================================
What a grader needs                           Use
============================================  ===================================================
**1. Read the session**
The recorded turns: messages, calls, reply    ``turns(input.traces)``
Each model call's menu, choices and runs      ``Turn.observations``, typed as
                                              ``GenerationObservation`` and
                                              ``ToolObservation``
The files the target produced                 ``find_artifacts(input, name)``
The files the user gave the target            ``find_fixtures(input)``
The tools each agent had (deprecated)         ``tools_offered(input.traces)``
The tokens and cost of the turns, per model   ``usage_of(turns)``
**2. Select what to judge**
Each recorded turn on its own (trace scope)   ``select_by_turn(turns, last_only=...)``
A recorded turn and those before it           ``select_by_window(turns, size, last_only=...)``
The whole session (session scope)             ``select_session(turns)``
The latest revision of a file (artifact)      ``select_by_artifact(input, name)``
Each observation on its own (observation)     ``select_by_observation(turns, type=, name=)``
**3. Render it for the judge**
Turns: everything the trace records           ``render_session(turns, tool_results=...)``
Turns: only what the user reads               ``render_dialogue(turns, assistant_only=...)``
A file                                        ``render_artifact(path)``
One observation                               ``render_observation(selected)``
**4. Read one payload in detail**
A message's text for a role                   ``text_of(value, role)``
Every chat message in a payload               ``messages_of(value)``
A tool call's arguments or result             ``tool_arguments(call)``, ``tool_result(call)``
============================================  ===================================================

Each select function returns a ``dict`` from label to what the judge reads. The label becomes
``GraderResult.scope``:

===========  =========================  ======================================  ======================
Scope        Select                     One entry, label: value                 Render
===========  =========================  ======================================  ======================
trace        ``select_by_turn``         ``"turn:3"``: that recorded turn        ``render_session``
subsession   ``select_by_window``       ``"turns:2-4"``: those recorded turns   ``render_session``
session      ``select_session``         ``"session"``: every recorded turn      ``render_session``
artifact     ``select_by_artifact``     ``"artifact:a.pdf"``: a path            ``render_artifact``
observation  ``select_by_observation``  ``"turn:3/observation:<id>"``: the      ``render_observation``
                                        turn and the observation
===========  =========================  ======================================  ======================

A grader that judges one recorded turn with every recorded turn before it as context uses
``select_by_window(turns, size=None)``. A grader that needs another view of the same turns, such
as ``render_dialogue``, calls that render function itself.

**Problems.** A function returns a ``Problem`` when METIS could not read or find something. It is
never the target's fault, so a grader records it as ``errored`` with the detail, never as a low
score. What the target itself reported as an error is a ``TargetError`` on the turn, which is
evidence to grade.

**Shapes it smooths over.** Some shapes differ from one framework to another, but they are read
into the same model:

- *An empty web-framework root.* FastAPI and similar frameworks record the request as a root
  observation with no input, above the application's own steps. The turn's user message and
  reply are then read from the highest span, agent or chain below the root that holds a user
  message (``Turn.dialogue_observation``, and clauses T5 and T6 of ``docs/trace-contract.md``).
  When no step qualifies, the root is still read. No trace is dropped, and each trace is still
  one recorded turn.
- *A tool the model chose that no tool observation records.* It is read from the model call's
  output as a ``ChosenTool``, and the transcript shows it as an ``UnmatchedChoice`` event.
- *Chat messages in OpenAI or OpenTelemetry ``parts`` style, and tool calls in OpenAI or
  LangChain style.* Each message is read into a ``Message``, with its tool calls.

The step, model-call and tool-call counters are the exception. They count Langfuse observation
types directly rather than reading this model (#394).

**Supported payloads.** The payload shapes the readers in section 4 accept are listed in
"Supported payloads" in ``docs/trace-contract.md``, the contract for a target's traces. Anything
else is an ``unsupported`` problem. Adding a shape means one row in that table and one reader
change here, so change both together. A clause there that names a function in this module
depends on it, so check those clauses when you change the function.

A reply that is a JSON object or array, and not a chat message, is the target's answer in a
structured format, so ``Turn.reply`` holds it as JSON text. A JSON reply, tool argument or tool
result is shown as the text the application recorded, from ``Observation.raw``, because
re-serialising parsed JSON changes it (``10.50`` becomes ``10.5``). Langfuse replaces media an
application uploaded (images, files) with a reference token,
``@@@langfuseMedia:type=…|id=…|source=…@@@``. METIS does not fetch the media, so a judge given
the token would grade without the image, and any text holding one is ``unsupported``. A string
that looks like a dict but is not JSON (for example a tool output in Python syntax) is a string.

Everything here is frozen and every collection a tuple, because one ``GradingInput`` is shared
by concurrent grader runs.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import datetime  # noqa: TC003
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

import pydantic
from pydantic import BaseModel

from metis.core.artifacts import media_type
from metis.core.logging import get_logger

# Pydantic field types and base class (Turn.raw, GenerationObservation), so runtime imports.
from metis.core.traces import Observation, Trace  # noqa: TC001

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from metis.core.artifacts import Artifact
    from metis.core.traces import GradingInput

logger = get_logger(__name__)

ProblemKind = Literal["missing", "unsupported", "no_match", "artifact_unavailable"]
Field = Literal["input", "output", "metadata"]


# ---------------------------------------------------------------------------
# Types: a turn, its tool calls and errors, and a problem
# ---------------------------------------------------------------------------


class Problem(BaseModel, frozen=True):
    """Something METIS could not read or find. Never a failure of the target."""

    kind: ProblemKind
    detail: str
    trace_id: str | None = None
    observation_id: str | None = None
    field: Field | None = None


class TargetError(BaseModel, frozen=True):
    """Something the target itself reported as wrong: evidence about the target, to be graded."""

    message: str
    trace_id: str
    observation_id: str


class OfferedTool(BaseModel, frozen=True):
    """A tool a model was offered: one entry of a ``GENERATION`` input's ``tools`` list, or a
    tool ``tools_offered()`` found in the session, whether or not the model chose it."""

    name: str
    description: str | None = None
    parameters: dict[str, Any] | None = None
    """The tool's JSON Schema for its arguments, when the trace recorded one."""
    agent: str | None = None
    """The name of the ``AGENT`` observation that had the tool, or ``None`` if the trace does
    not say."""


class ChosenTool(BaseModel, frozen=True):
    """A tool a model picked: one of the ``tool_calls`` in a ``GENERATION``'s output.

    In OpenAI's format this pick is a "tool call". In Langfuse and in METIS a tool call is
    the app running the tool, which a ``ToolObservation`` records. A pick is not proof that
    the tool ran: the app can reject it, and a handoff to a sub-agent never runs.
    """

    name: str
    arguments: dict[str, Any] | str | None = None
    """As the model wrote them: usually JSON text, ``None`` when they are neither a JSON
    object nor text."""
    id: str | None = None
    """The call's id, which the message holding its result gives as ``tool_call_id``."""
    result: Any = None
    """The result the app passed back to the model: the ``content`` of the ``role: tool``
    message with the call's id, from a ``GENERATION``'s input in the same trace. ``None``
    when no such message was found."""


class GenerationObservation(Observation):
    """METIS's reading of one ``GENERATION`` observation, which is one model call.

    This is not a Langfuse object. Langfuse has no such type, and the classes in its Python
    SDK with similar names, such as ``LangfuseGeneration``, are shaped differently. The
    fields of ``Observation`` are the row exactly as Langfuse returned it. The fields added
    here are what METIS reads from the row's ``input`` and ``output``, or infers from the
    rest of the trace, and each one says which.
    """

    agent: str | None = None
    """Inferred by METIS: the name of the nearest enclosing ``AGENT`` observation, or
    ``None`` if there is none. The app chooses the name, so it is the same for every run of
    an agent, and two agents can share it."""
    agent_id: str | None = None
    """Inferred by METIS: the id of that same ``AGENT`` observation, which is one run of the
    agent. Unlike ``agent``, it tells apart two runs that share a name, but each run of an
    agent has a new id, and it means something only within one trace."""
    offered_tools: tuple[OfferedTool, ...] | None = None
    """Read from the ``tools`` list in the call's own ``input``, in OpenAI or Anthropic
    style. ``()`` when the list is empty. ``None`` when the input has no such list, which
    METIS reads as "no menu was recorded" rather than "no tools were offered"."""
    chosen_tools: tuple[ChosenTool, ...] = ()
    """Read from the ``tool_calls`` in the call's own ``output``, in the order the model
    wrote them."""


class ToolObservation(Observation):
    """METIS's reading of one ``TOOL`` observation, which is the app running one tool.

    This is not a Langfuse object; see ``GenerationObservation``. Langfuse records no link
    from a run to the model call that asked for it, so METIS infers one. It takes the runs
    oldest first and uses the first of these rules that applies:

    1. *Id.* The run records the call's id in its metadata, as the ``gen_ai.tool.call.id``
       attribute, and a choice has that id.
    2. *Name and position.* Of the generations that started before the run under its
       nearest ancestor that has any, the latest one that holds an unmatched choice with the
       run's name. The search starts at the run's parent and goes up one ancestor at a
       time, because frameworks such as Pydantic AI put parallel runs under a span of their
       own beside the model call.
    3. *Position.* There are such generations but none holds a matching choice, such as a
       tool the app ran on its own. The run is linked to the latest of them, with no choice.
    4. *None.* No ancestor of the run has a generation under it that started earlier.

    A run nested inside a generation is that generation's run. Rule 2 checks the name
    before rule 3 links by position, so an unrelated model call in between, such as a
    guardrail check, cannot take the run.
    """

    agent: str | None = None
    """Inferred by METIS: the name of the nearest enclosing ``AGENT`` observation, or
    ``None`` if there is none. The app chooses the name, so it is the same for every run of
    an agent, and two agents can share it."""
    agent_id: str | None = None
    """Inferred by METIS: the id of that same ``AGENT`` observation, which is one run of the
    agent. Unlike ``agent``, it tells apart two runs that share a name, but each run of an
    agent has a new id, and it means something only within one trace."""
    requested_by: str | None = None
    """Inferred by METIS: the id of the ``GENERATION`` that led to this run, by the rules
    above. ``None`` under rule 4."""
    chosen_tool: ChosenTool | None = None
    """Inferred by METIS: the choice this run carried out, by rule 1 or 2. It is the same
    object as the one in that generation's ``chosen_tools``, so a choice ran when some run's
    ``chosen_tool`` is that choice. ``None`` when no choice matched."""


class Turn(BaseModel, frozen=True):
    """One **recorded turn** (``GLOSSARY.md``): one trace, read the way Langfuse documents a
    trace's input and output.

    In this module "turn" always means this, never a simulated turn. The name is not
    ``RecordedTurn`` because ``turn:N`` labels and the ``turn`` grader setting already use the
    bare word and are saved in ``results.json`` and in specifications.
    """

    index: int
    """The 0-based position of the trace in the session; ``index + 1`` is the ``N`` of ``turn:N``."""
    raw: Trace
    """The trace as it was fetched, with every observation a plain ``Observation``. Only the
    code that builds ``observations`` reads it."""
    observations: tuple[Observation, ...]
    """The same observations in the same order, with each ``GENERATION`` a
    ``GenerationObservation`` and each ``TOOL`` a ``ToolObservation``. A turn's tool runs
    are its ``ToolObservation``s. Everything after ``turns()`` reads these."""
    dialogue_observation: Observation
    """The observation that holds the turn's user message and reply. It is ``raw.root``,
    unless the root's input is empty. This happens when a traced web framework, such as
    FastAPI, records the request as a step above the application's own (the "dialogue
    observation" in ``docs/trace-contract.md``). Then it is a span, agent or chain on the
    highest level below the root that has one that could hold the turn. On that level, a
    step whose input holds a user message comes first. Next comes a step whose input is
    arguments that hold the user's message, as for ``user``, and then a step whose input
    is other arguments. A step with arguments counts only when it records an output."""
    user: str | Problem
    """``dialogue_observation.input`` as user text. When the input is arguments, a dict of
    what the application called the step with, such as a LangGraph graph's
    ``{"incoming": ..., "tenant": ...}``, it is the value in it, at any depth, that a model
    call in the trace was sent, unchanged, as its newest user message."""
    reply: str | Problem
    """``dialogue_observation.output`` as assistant text, or as JSON text when it is a JSON
    object or array that is not a chat message."""
    target_errors: tuple[TargetError, ...]
    events: tuple[Event, ...] = ()
    """Everything between the user's message and the reply, in time order: system prompts,
    model output, tools a model chose that no run carried out, sub-agent handoffs, tool runs
    and errors.

    Every step in the trace is read except ``dialogue_observation``, whose input and output
    are already ``user`` and ``reply``. Model output that repeats the reply is left out too."""

    @property
    def trace_id(self) -> str:
        return self.raw.id


class ToolCallPart(BaseModel, frozen=True):
    """A tool the model chose, inside a message."""

    name: str
    arguments: dict[str, Any] | str | None = None
    id: str | None = None
    """The call's id, which the message holding its result gives as ``tool_call_id``."""


class Message(BaseModel, frozen=True):
    """One chat message, whatever format it arrived in."""

    role: str
    text: str
    tool_calls: tuple[ToolCallPart, ...] = ()


class SystemPrompt(BaseModel, frozen=True):
    """The system prompt a model was given, from a ``GENERATION`` input."""

    agent: str | None
    text: str


class ModelOutput(BaseModel, frozen=True):
    """What one model call wrote: its reasoning, a plan, or a message between tool calls."""

    agent: str | None
    text: str | Problem


class Handoff(BaseModel, frozen=True):
    """A sub-agent's ``AGENT`` observation: the task it was given, or what it returned."""

    agent: str
    caller: str | None
    direction: Literal["call", "return"]
    payload: Any


class UnmatchedChoice(BaseModel, frozen=True):
    """A tool a model chose that no ``ToolObservation`` in the trace carried out, as one
    transcript event at the start of the model call that chose it.

    A choice that a run carried out is shown as that run instead, so a call that the trace
    records both ways is shown once."""

    agent: str | None
    chosen_tool: ChosenTool


class ObservationError(BaseModel, frozen=True):
    """An error or warning Langfuse recorded on an observation that is not a tool call, such as
    a model call that the framework retried. The agent may never have seen it."""

    type: str
    name: str
    level: str
    message: str | None
    agent: str | None


Event = (
    SystemPrompt
    | ModelOutput
    | UnmatchedChoice
    | Handoff
    | ToolObservation
    | ObservationError
)
"""One thing the trace records in a turn, in time order."""


# ---------------------------------------------------------------------------
# 1. Read the session
# ---------------------------------------------------------------------------


def turns(traces: Sequence[Trace]) -> tuple[Turn, ...]:
    """Every recorded turn in the session, oldest first, including those where the target failed.

    One trace is one recorded turn. Each ``Turn`` holds the user's message, every tool call, the reply,
    and each error the target reported.
    """
    return tuple(_turn(index, trace) for index, trace in enumerate(traces))


def find_artifacts(input: GradingInput, name: str) -> tuple[Artifact, ...] | Problem:
    """Every received target file called ``name``, in the run's order.

    Names are not unique (a revised file keeps its name), so all matches are returned and the
    grader decides which to use. Which turn produced a file is not known here (see #427).
    """
    found = tuple(
        artifact
        for artifact in input.artifacts
        if artifact.name == name
        and artifact.source == "target"
        and artifact.state == "received"
        and artifact.path is not None
    )
    return found or Problem(
        kind="artifact_unavailable", detail=f"no received target file named {name!r}"
    )


def find_fixtures(input: GradingInput) -> tuple[Artifact, ...]:
    """Every file the user gave the target that METIS holds, in the run's order.

    These are the received ``fixture`` artifacts. A session where the user gave no file
    returns ``()``.
    """
    return tuple(
        artifact
        for artifact in input.artifacts
        if artifact.source == "fixture"
        and artifact.state == "received"
        and artifact.path is not None
    )


def tools_offered(traces: Sequence[Trace]) -> tuple[OfferedTool, ...]:
    """Every tool the target had in the session, one per agent and name, in the order first
    seen. ``()`` when the traces record no tool list.

    Deprecated: new code should read ``GenerationObservation.offered_tools`` instead. This
    list merges every model call's menu across the session, so a choice can be judged
    against a tool that was offered on a different call. It is kept only for the judges
    that build their list of available tools from it, and #398 removes it once they read
    each call's own menu. It warns at no call, because its one caller runs on every judged
    session.

    Two sources are read, and for each field the first source that holds it wins:

    1. A ``GENERATION`` input's ``tools`` list, in OpenAI style
       (``{"type": "function", "function": {"name", "description", "parameters"}}``) or
       Anthropic style (``{"name", "description", "input_schema"}``). This is the same list
       as ``GenerationObservation.offered_tools``, merged across the session. The agent is
       the nearest enclosing ``AGENT``.
    2. A ``TOOL`` observation's ``attributes.tool.name`` and ``attributes.tool.description``
       metadata, or the observation's name when the metadata has no name. The agent is the
       nearest enclosing ``AGENT``. Only a tool that was called appears here.

    An entry in another shape is skipped.
    """
    found: dict[tuple[str | None, str], list[tuple[int, OfferedTool]]] = {}
    for trace in traces:
        by_id = {observation.id: observation for observation in trace.observations}
        for observation in trace.observations:
            for rank, tool in _tools_recorded(observation, by_id):
                found.setdefault((tool.agent, tool.name), []).append((rank, tool))
    return tuple(_merged(entries) for entries in found.values())


class Tokens(BaseModel, frozen=True):
    """Token counts, summed as Langfuse reported them."""

    input: int = 0
    output: int = 0
    total: int = 0
    """Langfuse's ``total``; ``input + output`` for a call that recorded none."""
    other: dict[str, int] = pydantic.Field(default_factory=dict)
    """Provider-specific ``usageDetails`` keys, e.g. ``input_cached_tokens``, summed as sent."""


class ModelUsage(BaseModel, frozen=True):
    """The tokens and cost of every counted call to one model."""

    model: str | None
    """Langfuse's ``model``, e.g. ``"gpt-5.6-luna"``; ``None`` for calls that recorded none."""
    calls: int
    tokens: Tokens
    cost: float | None
    """Sum of ``totalCost`` in USD; ``None`` when any of these calls has tokens but no cost."""


class Usage(BaseModel, frozen=True):
    """The tokens and cost of a set of recorded turns, in total and per model."""

    tokens: Tokens
    cost: float | None
    """``None`` when any counted call has tokens but no cost, so a partial sum is never
    shown as the total."""
    by_model: tuple[ModelUsage, ...]
    """One entry per model, in the order first seen."""


def usage_of(turns: tuple[Turn, ...]) -> Usage | Problem:
    """The tokens and cost of these recorded turns.

    Read from each observation's ``model``, ``usageDetails`` and ``totalCost`` as Langfuse
    returned them. An observation counts when it records usage and none of its descendants in
    the same trace also does, because some instrumentations write a rolled-up count onto a
    parent span as well as onto each model call. A ``missing`` problem when no observation
    records usage, since unknown usage is not zero usage.
    """
    calls = [call for turn in turns for call in _counted_calls(turn.raw)]
    if not calls:
        return Problem(kind="missing", detail="no observation records token usage")
    by_model: dict[str | None, list[_Call]] = {}
    for call in calls:
        by_model.setdefault(call.model, []).append(call)
    return Usage(
        tokens=_sum_tokens(calls),
        cost=_sum_cost(calls),
        by_model=tuple(
            ModelUsage(
                model=model,
                calls=len(group),
                tokens=_sum_tokens(group),
                cost=_sum_cost(group),
            )
            for model, group in by_model.items()
        ),
    )


# ---------------------------------------------------------------------------
# 1b. Resource-use measurements
# ---------------------------------------------------------------------------

_STEP_TYPES = frozenset({"GENERATION", "TOOL", "AGENT"})
_NON_TARGET_TYPES = frozenset({"EVALUATOR"})


def session_elapsed_seconds(traces: Sequence[Trace]) -> float | Problem:
    """Wall-clock seconds from the earliest observation start to the latest observation end.

    Scans every observation in every trace for the earliest ``start_time`` and the latest
    ``end_time``.  Observations of type ``EVALUATOR`` are excluded because they belong to the
    evaluation phase, not the target's session.  Returns a ``Problem`` when either timestamp
    is missing from every remaining observation.
    """
    earliest: datetime | None = None
    latest: datetime | None = None
    for trace in traces:
        for obs in trace.observations:
            if obs.type in _NON_TARGET_TYPES:
                continue
            if obs.start_time is not None and (
                earliest is None or obs.start_time < earliest
            ):
                earliest = obs.start_time
            if obs.end_time is not None and (latest is None or obs.end_time > latest):
                latest = obs.end_time
    if earliest is None or latest is None:
        return Problem(
            kind="missing",
            detail="No observation has both a start time and an end time.",
        )
    return (latest - earliest).total_seconds()


def execution_step_count(traces: Sequence[Trace]) -> int:
    """Non-root observations of type GENERATION, TOOL or AGENT across all traces.

    SPAN observations are structural grouping and excluded.  The root observation of each trace
    is excluded because it represents the trace itself, not an execution step.
    """
    count = 0
    for trace in traces:
        root_id = trace.root.id
        for obs in trace.observations:
            if obs.id != root_id and obs.type in _STEP_TYPES:
                count += 1
    return count


def generation_count(traces: Sequence[Trace]) -> int:
    """GENERATION observations across all traces, including the root if it is a GENERATION.

    Unlike ``execution_step_count``, which excludes each trace's root, this counts every
    GENERATION observation because a root-level model call is still a model call.
    """
    return sum(
        1 for trace in traces for obs in trace.observations if obs.type == "GENERATION"
    )


def tool_call_count(traces: Sequence[Trace]) -> int:
    """TOOL observations across all traces."""
    return sum(
        1 for trace in traces for obs in trace.observations if obs.type == "TOOL"
    )


def session_cost(traces: Sequence[Trace]) -> float | Problem:
    """Total monetary cost from GENERATION observations, assumed to be in USD.

    Reads ``calculatedTotalCost`` or ``costDetails.total`` from each GENERATION observation's
    ``raw`` dict, falling back to the legacy ``totalPrice``.  Langfuse cost fields carry no
    currency tag, so values are summed as-is.  Returns a ``Problem`` when no GENERATION
    observation has cost data.
    """
    total = 0.0
    found_any = False
    for trace in traces:
        for obs in trace.observations:
            if obs.type != "GENERATION":
                continue
            raw = obs.raw
            calc = raw.get("calculatedTotalCost")
            if calc is not None:
                total += float(calc)
                found_any = True
                continue
            details = raw.get("costDetails")
            if isinstance(details, dict):
                detail_total = details.get("total")
                if detail_total is not None:
                    total += float(detail_total)
                    found_any = True
                    continue
            price = raw.get("totalPrice")
            if price is not None:
                total += float(price)
                found_any = True
    if not found_any:
        return Problem(
            kind="missing",
            detail="No GENERATION observation has cost data "
            "(calculatedTotalCost, costDetails, or totalPrice).",
        )
    return total


def token_usage(traces: Sequence[Trace]) -> MappingProxyType[str, int] | Problem:
    """Aggregate token counts from GENERATION observations.

    Returns a frozen ``{"input": N, "output": N, "total": N}`` summed across every GENERATION
    observation that has usage data.  Reads from the ``usage`` dict, or falls back to the
    legacy ``promptTokens``/``completionTokens``/``totalTokens`` fields, in each observation's
    ``raw``.  Returns a ``Problem`` when no GENERATION observation has token data.
    """
    totals: dict[str, int] = {"input": 0, "output": 0, "total": 0}
    found_any = False
    for trace in traces:
        for obs in trace.observations:
            if obs.type != "GENERATION":
                continue
            raw = obs.raw
            usage_dict = raw.get("usage")
            if isinstance(usage_dict, dict) and any(
                usage_dict.get(k) is not None for k in ("input", "output", "total")
            ):
                for key in ("input", "output", "total"):
                    val = usage_dict.get(key)
                    if val is not None:
                        totals[key] += int(val)
                found_any = True
                continue
            pt = raw.get("promptTokens")
            ct = raw.get("completionTokens")
            tt = raw.get("totalTokens")
            if any(v is not None for v in (pt, ct, tt)):
                if pt is not None:
                    totals["input"] += int(pt)
                if ct is not None:
                    totals["output"] += int(ct)
                if tt is not None:
                    totals["total"] += int(tt)
                found_any = True
    if not found_any:
        return Problem(
            kind="missing",
            detail="No GENERATION observation has token usage data "
            "(usage, promptTokens, completionTokens, or totalTokens).",
        )
    return MappingProxyType(totals)


# ---------------------------------------------------------------------------
# 2. Select what a grader judges
# ---------------------------------------------------------------------------


_NO_TURNS = Problem(kind="no_match", detail="The session has no turns.")


def select_by_turn(
    turns: tuple[Turn, ...], *, last_only: bool = False
) -> dict[str, tuple[Turn, ...] | Problem] | Problem:
    """Trace scope: each turn on its own, or only the last turn, labelled ``turn:N``.

    The value is a one-turn tuple, so it renders like any other run of turns. A turn whose
    reply cannot be read is a ``Problem`` in place of the turn, unless the target reported an
    error on it: a missing reply is then the target failing, so the turn is judged. A session
    with no turns is a ``Problem``.
    """
    if not turns:
        return _NO_TURNS
    selected: dict[str, tuple[Turn, ...] | Problem] = {}
    for turn in turns[-1:] if last_only else turns:
        label = f"turn:{turn.index + 1}"
        if isinstance(turn.reply, Problem) and not turn.target_errors:
            selected[label] = turn.reply.model_copy(
                update={
                    "detail": f"The reply in turn {turn.index + 1} cannot be read: "
                    f"{turn.reply.detail}."
                }
            )
        else:
            selected[label] = (turn,)
    return selected


def select_by_window(
    turns: tuple[Turn, ...], size: int | None = None, *, last_only: bool = False
) -> dict[str, tuple[Turn, ...]] | Problem:
    """Subsession scope: for each turn, or only the last turn, that turn and up to
    ``size - 1`` turns just before it, labelled ``turns:A-B``.

    ``size=None`` holds every turn before it, so the judge has the whole conversation so far.
    A window near the start of the session is shorter, because fewer turns come before it.
    A session with no turns is a ``Problem``.
    """
    if not turns:
        return _NO_TURNS
    selected: dict[str, tuple[Turn, ...]] = {}
    for end in turns[-1:] if last_only else turns:
        start = 0 if size is None else max(end.index + 1 - size, 0)
        selected[f"turns:{start + 1}-{end.index + 1}"] = turns[start : end.index + 1]
    return selected


def select_session(turns: tuple[Turn, ...]) -> dict[str, tuple[Turn, ...]] | Problem:
    """Session scope: every turn, labelled ``session``. A session with no turns is a
    ``Problem``."""
    if not turns:
        return _NO_TURNS
    return {"session": turns}


def select_by_artifact(
    input: GradingInput, name: str | None
) -> dict[str, Path] | Problem:
    """Artifact scope: the latest revision of the received target file called ``name``,
    labelled ``artifact:<name>``.

    A revised file keeps its name, and the judge grades the file the user ends up with. The
    latest revision is the one with the highest ``at_simulated_turn``, where a revision with no
    ``at_simulated_turn`` counts as earlier than every turn. Revisions with the same ``at_simulated_turn`` are
    ordered by their place in ``GradingInput.artifacts``, and the last one is kept. No file
    with the name, or no name, is a ``Problem``.
    """
    if name is None:
        return Problem(kind="no_match", detail="No artifact name is set.")
    found = find_artifacts(input, name)
    if isinstance(found, Problem):
        return found.model_copy(
            update={"detail": f"No received target file named {name!r}."}
        )
    _, latest = max(enumerate(found), key=_revision_order)
    assert latest.path is not None  # find_artifacts keeps only files with a path
    return {f"artifact:{name}": Path(latest.path)}


def select_by_observation(
    turns: tuple[Turn, ...], *, type: str | None = None, name: str | None = None
) -> dict[str, tuple[Turn, Observation]] | Problem:
    """Observation scope: each observation of each turn on its own, oldest first, labelled
    ``turn:N/observation:<id>``.

    With ``type`` or ``name``, only the observations with that Langfuse type, such as
    ``GENERATION`` or ``TOOL`` in any case, or with that name. An ``EVALUATOR`` observation
    is never selected, because it records a score about the target, not the target's work.
    The value pairs the observation with its turn, so the render can say which turn it is
    from. The observation is the typed one from ``Turn.observations``, so a model call is a
    ``GenerationObservation`` and a tool run a ``ToolObservation``. A session with no turns, or with no observation that matches, is a ``Problem``.

    Two observations in one trace that share an id share a label, so only the later one is
    judged, and a warning names the id. Langfuse gives every observation its own id, so
    this happens only in a malformed trace.
    """
    if not turns:
        return _NO_TURNS
    wanted_type = type.upper() if type is not None else None
    selected: dict[str, tuple[Turn, Observation]] = {}
    for turn in turns:
        ordered = sorted(turn.observations, key=lambda o: _when(o.start_time))
        for observation in ordered:
            if observation.type in _NON_TARGET_TYPES:
                continue
            if (
                wanted_type is not None
                and (observation.type or "").upper() != wanted_type
            ):
                continue
            if name is not None and observation.name != name:
                continue
            label = f"turn:{turn.index + 1}/observation:{observation.id}"
            if label in selected:
                logger.warning(
                    "[trace_processing] trace %s has two observations with the id %s; "
                    "judging only the later one",
                    turn.raw.id,
                    observation.id,
                )
            selected[label] = (turn, observation)
    if not selected:
        wanted = " ".join(
            part
            for part in (type, "observation", f"named {name!r}" if name else None)
            if part
        )
        return Problem(kind="no_match", detail=f"The session has no {wanted}.")
    return selected


# ---------------------------------------------------------------------------
# 3. Render what was selected for the judge
# ---------------------------------------------------------------------------


def render_session(
    turns: tuple[Turn, ...] | Problem,
    *,
    tool_results: bool = False,
    max_chars: int | None = None,
) -> str | Problem:
    """Turns as one plain-text transcript: one turn, a window, or the whole session.

    Each turn is ``## Turn N``, then ``User:``, one ``Tool name (agent): arguments`` line per
    tool call, ``Assistant:``, and a ``[target error: …]`` line when the target returned no
    reply. Anything unreadable is shown as ``[unreadable: kind: detail]`` rather than dropped,
    so the judge sees the gap.

    The tool call lines sit among the turn's other events, in time order:

    - ``System prompt (agent):``, shown the first time each of an agent's system prompts
      appears, so a long prompt is not repeated in every turn.
    - ``Model (agent):`` for what a model call wrote, such as reasoning or a message between
      tool calls. Only a call's output is shown, never its input, which repeats the history.
      A structured output that is not chat messages, such as a JSON action, is shown as the
      application recorded it. Output that repeats the reply or a sub-agent's answer is left
      out.
    - ``Model (agent) called name: arguments`` for a tool the model chose in its output that
      no ``TOOL`` observation carried out, by the rules in ``ToolObservation``. A choice that
      a run carried out is shown once, as that run's tool call line.
    - ``Handoff to agent (from caller):`` and ``agent returned (to caller):`` for a sub-agent.
    - ``[error on TYPE name (agent): message]`` or ``[warning on …]`` for an error Langfuse
      recorded on an observation that is not a tool call.

    With ``tool_results``, each tool call line is followed by ``Tool result [status]: result``.
    The status is ``error`` or ``warning`` when Langfuse recorded that level on the call, with
    the status message when there is one, else ``ok``. A tool the model chose is followed by
    ``Tool result: result`` when a later model call's input holds its result, with no status
    because a result message records none, and by nothing when no result was found. Its
    arguments are ``[unreadable: …]`` when they are neither a JSON object nor text. With
    ``max_chars``, an argument or result longer than that ends in ``…[cut off]``. ``None``
    cuts nothing, and the judge's ``max_input_tokens`` limits the size. A ``Problem`` passes
    through unchanged, so a grader's loop needs no branch for a turn that cannot be judged.
    """
    if isinstance(turns, Problem):
        return turns
    shown_prompts: set[tuple[str | None, str]] = set()
    blocks: list[str] = []
    for turn in turns:
        lines = [f"## Turn {turn.index + 1}", f"User: {_shown(turn.user)}"]
        for event in turn.events:
            if isinstance(event, UnmatchedChoice):
                choice = event.chosen_tool
                arguments = _shown_payload(
                    Problem(
                        kind="unsupported",
                        detail="the arguments are neither a JSON object nor text",
                    )
                    if choice.arguments is None
                    else choice.arguments,
                    max_chars,
                )
                lines.append(
                    f"Model{_by(event.agent)} called {choice.name}: {arguments}"
                )
                if tool_results and choice.result is not None:
                    result = _shown_payload(choice.result, max_chars)
                    lines.append(f"Tool result: {result}")
                continue
            if not isinstance(event, ToolObservation):
                lines.extend(_event_lines(event, shown_prompts, max_chars))
                continue
            arguments = _shown_payload(tool_arguments(event), max_chars)
            lines.append(f"Tool {event.name or ''}{_by(event.agent)}: {arguments}")
            if tool_results:
                result = _shown_payload(tool_result(event), max_chars)
                lines.append(f"Tool result [{_run_status(event)}]: {result}")
        lines.append(f"Assistant: {_shown(turn.reply)}")
        if turn.dialogue_observation.output is None:
            lines.append("[target error: the target returned no reply]")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def render_dialogue(
    turns: tuple[Turn, ...] | Problem, *, assistant_only: bool = False
) -> str | Problem:
    """The ``User:`` and ``Assistant:`` lines of ``render_session``, without tool calls.

    For a judge of what the user reads. With ``assistant_only``, only the ``Assistant:`` lines,
    for a judge of the replies' own wording. A ``Problem`` passes through unchanged.
    """
    if isinstance(turns, Problem):
        return turns
    blocks: list[str] = []
    for turn in turns:
        lines = [f"## Turn {turn.index + 1}"]
        if not assistant_only:
            lines.append(f"User: {_shown(turn.user)}")
        lines.append(f"Assistant: {_shown(turn.reply)}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def render_observation(selected: tuple[Turn, Observation]) -> str:
    """One observation as plain text: a ``## Turn N: TYPE name (agent)`` heading, then its
    ``Input:`` and ``Output:``, and a ``[error: message]`` or ``[warning: …]`` line when
    Langfuse recorded that level on it.

    A payload is shown as the application recorded it, ``[not recorded]`` when it is empty,
    and ``[unreadable: …]`` when it holds a media reference, which METIS does not fetch.
    """
    turn, observation = selected
    by_id = {o.id: o for o in turn.observations}
    agent = _agent_of(observation, by_id)
    kind = observation.type or "Observation"
    heading = f"## Turn {turn.index + 1}: {kind} {observation.name or '(no name)'}"
    lines = [
        heading + _by(agent),
        f"Input: {_observation_payload(observation, 'input')}",
        f"Output: {_observation_payload(observation, 'output')}",
    ]
    if observation.level in _ERROR_LEVELS:
        message = observation.status_message
        word = _level_word(observation.level)
        lines.append(f"[{word}: {message}]" if message else f"[{word}]")
    return "\n".join(lines)


MAX_FILE_BYTES = 50 * 1024 * 1024
"""The largest file the judge accepts."""


class FileInput(BaseModel, frozen=True):
    """A file as the judge receives it: its name and its bytes as a base64 data URL."""

    filename: str
    data_url: str


def render_artifact(path: Path | Problem) -> FileInput | Problem:
    """A file as the judge receives it. The judge reads the file itself, so METIS does not
    extract its text. A file that cannot be read, or that is larger than ``MAX_FILE_BYTES``,
    is a ``Problem``. A ``Problem`` passes through unchanged.
    """
    if isinstance(path, Problem):
        return path
    try:
        data = path.read_bytes()
    except OSError as exc:
        return Problem(
            kind="missing", detail=f"The file {path.name} cannot be read: {exc}"
        )
    if len(data) > MAX_FILE_BYTES:
        return Problem(
            kind="unsupported",
            detail=f"The file {path.name} is larger than {MAX_FILE_BYTES:,} bytes.",
        )
    encoded = base64.b64encode(data).decode("ascii")
    return FileInput(
        filename=path.name, data_url=f"data:{media_type(path.name)};base64,{encoded}"
    )


# ---------------------------------------------------------------------------
# 4. Read one payload in detail
# ---------------------------------------------------------------------------


def text_of(value: object, role: str) -> str | Problem:
    """The text a payload holds for ``role``: a plain string, or its last ``role`` message."""
    if value is None:
        return Problem(kind="missing", detail="no value")
    if isinstance(value, str):
        return _media_problem(value) or value
    messages = messages_of(value)
    if isinstance(messages, Problem):
        return messages
    for message in reversed(messages):
        if message.role == role:
            return _media_problem(message.text) or message.text
    return Problem(kind="missing", detail=f"no {role} message")


def messages_of(value: object) -> tuple[Message, ...] | Problem:
    """The chat messages in a payload, in order."""
    if value is None:
        return Problem(kind="missing", detail="no value")
    if isinstance(value, dict) and "messages" in value:
        value = value["messages"]
    items = value if isinstance(value, list) else [value]
    messages = tuple(_message(item) for item in items)
    if not items or any(m is None for m in messages):
        return Problem(
            kind="unsupported",
            detail=f"not a list of chat messages: {_describe(value)}",
        )
    return tuple(m for m in messages if m is not None)


def tool_arguments(observation: Observation) -> dict[str, Any] | str | Problem:
    """A tool call's arguments, which must be a JSON object: the JSON text the application
    recorded, or the dict when it recorded no text."""
    value = observation.input
    if value is None:
        problem = Problem(kind="missing", detail="the tool call has no arguments")
    elif isinstance(value, dict):
        return _recorded_text(observation, "input") or value
    else:
        problem = Problem(
            kind="unsupported", detail=f"arguments are a {_describe(value)}"
        )
    return _locate(problem, observation, "input")


def tool_result(
    observation: Observation,
) -> str | dict[str, Any] | list[Any] | Problem:
    """A tool call's result as the application recorded it: its text, or the dict or list
    when it recorded no text."""
    value = observation.output
    if value is None:
        problem = Problem(kind="missing", detail="the tool call has no result")
    elif isinstance(value, (str, dict, list)):
        shown = _recorded_text(observation, "output") or value
        media = _media_problem(shown if isinstance(shown, str) else json.dumps(shown))
        if media is None:
            return shown
        problem = media
    else:
        problem = Problem(kind="unsupported", detail=f"result is a {_describe(value)}")
    return _locate(problem, observation, "output")


# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------


_ERROR_LEVELS = ("ERROR", "WARNING")


_MEDIA_REFERENCE = re.compile(
    r"@@@langfuseMedia:type=([^|@]*)\|id=([^|@]*)\|source=[^@]*@@@"
)


class _Call(BaseModel, frozen=True):
    """One counted observation's model, tokens and cost."""

    model: str | None
    tokens: Tokens
    cost: float | None


def _counted_calls(trace: Trace) -> list[_Call]:
    """The observations in ``trace`` that record usage and have no descendant that does."""
    recorded = {
        observation.id: (observation, details)
        for observation in trace.observations
        if (details := _usage_details(observation))
    }
    by_id = {observation.id: observation for observation in trace.observations}
    ancestors: set[str] = set()
    for observation, _ in recorded.values():
        parent_id = observation.parent_observation_id
        while parent_id and parent_id in by_id and parent_id not in ancestors:
            ancestors.add(parent_id)
            parent_id = by_id[parent_id].parent_observation_id
    return [
        _Call(
            model=_model_of(observation),
            tokens=_tokens(details),
            cost=_number(observation.raw.get("totalCost")),
        )
        for observation_id, (observation, details) in recorded.items()
        if observation_id not in ancestors
    ]


def _usage_details(observation: Observation) -> dict[str, int]:
    """The numeric entries of the observation's ``usageDetails``; ``{}`` when it has none."""
    details = observation.raw.get("usageDetails")
    if not isinstance(details, dict):
        return {}
    return {
        str(key): int(number)
        for key, raw in details.items()
        if (number := _number(raw)) is not None
    }


def _model_of(observation: Observation) -> str | None:
    model = observation.raw.get("model")
    return model if isinstance(model, str) and model else None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _tokens(details: dict[str, int]) -> Tokens:
    input = details.get("input", 0)
    output = details.get("output", 0)
    return Tokens(
        input=input,
        output=output,
        total=details.get("total", input + output),
        other={
            key: value
            for key, value in details.items()
            if key not in ("input", "output", "total")
        },
    )


def _sum_tokens(calls: Sequence[_Call]) -> Tokens:
    other: dict[str, int] = {}
    for call in calls:
        for key, value in call.tokens.other.items():
            other[key] = other.get(key, 0) + value
    return Tokens(
        input=sum(call.tokens.input for call in calls),
        output=sum(call.tokens.output for call in calls),
        total=sum(call.tokens.total for call in calls),
        other=other,
    )


def _sum_cost(calls: Sequence[_Call]) -> float | None:
    """The summed cost; ``None`` when any call has tokens but no cost."""
    if any(call.cost is None and call.tokens.total for call in calls):
        return None
    return sum(call.cost or 0.0 for call in calls)


def _turn(index: int, trace: Trace) -> Turn:
    sent_as_user = _user_messages_sent(trace)
    dialogue = _find_dialogue_observation(trace, sent_as_user)
    sent = _recorded_text(dialogue, "output")
    observations = _typed_observations(trace)
    return Turn(
        index=index,
        raw=trace,
        observations=observations,
        dialogue_observation=dialogue,
        user=_locate_value(_user_of(dialogue, sent_as_user), dialogue, "input"),
        reply=_locate_value(
            _reply_of(dialogue.output, recorded=sent), dialogue, "output"
        ),
        target_errors=_target_errors(trace, dialogue),
        events=_events(observations, dialogue),
    )


def _user_of(dialogue: Observation, sent_as_user: Sequence[str]) -> str | Problem:
    """The user's message in ``dialogue``'s input. When the input is arguments, not chat
    messages, it is the value that a model call was sent as its newest user message.

    Arguments are a dict of what the application called the step with, and Langfuse records
    them as the step's input. Three common ways of tracing an app produce them:

    - *Langfuse's ``@observe`` decorator* records a function's arguments, such as
      ``{"args": ["Move my booking", "u-42"], "kwargs": {}}``.
    - *A LangChain prompt chain*, traced with Langfuse's LangChain callback, records the
      template's variables, such as ``{"question": ..., "company": ...}``.
    - *A LangGraph graph*, traced with the same callback, records the fields the app gave
      the graph, such as ``{"incoming": "Move my booking", "tenant": "t-1"}``.

    Nothing in the arguments says which value holds the user's words. Their names are the
    application's own, so another app might call the field ``question`` or nest it in
    ``{"request": {"text": ...}}``, and most arguments also hold other text, such as a
    tenant's name.

    The model calls supply the missing label. Langfuse records each call's input as chat
    messages, so a call shows which text the app sent the model as the user's. METIS shows
    the argument's value, not the call's text, so wording the app adds around the user's
    words in a call never reaches the judge.

    When no value matches, the judge sees why the message is unreadable rather than a
    guess. METIS never looks a value up by name, such as ``incoming``, because it reads
    any application and cannot know the names each one chose.
    """
    value = dialogue.input
    if not isinstance(value, dict) or not isinstance(messages_of(value), Problem):
        return text_of(value, role="user")
    found = _user_from_arguments(value, sent_as_user)
    if found is None:
        return Problem(
            kind="unsupported",
            detail=f"the step's input is arguments ({_describe(value)}), and no model call "
            "was sent any of them as the user's message",
        )
    logger.info(
        "[trace_processing] trace %s: %s records arguments, so the user's message is the "
        "one a model call was sent",
        dialogue.trace_id,
        dialogue.name,
    )
    return _media_problem(found) or found


def _user_messages_sent(trace: Trace) -> list[str]:
    """The newest user message of each model call in ``trace``, oldest call first.

    A call is sent the conversation so far, so in a later turn it also holds the user's
    earlier messages. Its newest user message is this turn's.

    The calls are kept in time order so that ``_user_from_arguments`` tries them in that order.
    The order only matters when two calls were sent different text that is each among the
    arguments. Every call in the trace counts, at any depth, because LangGraph runs each
    model call inside a node of its own, often two or three steps below the graph's.
    """
    calls = sorted(
        (o for o in trace.observations if o.type == "GENERATION"),
        key=lambda o: _when(o.start_time),
    )
    texts = (text_of(o.input, role="user") for o in calls)
    return [text for text in texts if isinstance(text, str) and text.strip()]


def _user_from_arguments(value: object, sent_as_user: Sequence[str]) -> str | None:
    """The text in ``value``, at any depth, that equals a message in ``sent_as_user``, trying
    those messages in order. ``None`` when none is equal.

    Only an exact match counts. A short value, such as a tenant name, can appear inside a
    message the app wrote around the user's words, so a value found inside a message would
    be shown as if the user had typed it. With an exact match, a routing call sent
    "Classify this message: Move my booking" simply matches nothing, and a later call
    that was sent "Move my booking" unchanged supplies the match.

    Every text in the arguments is searched, at any depth, because apps nest their values
    differently. The search stays cheap however many arguments there are: one pass
    collects the texts into a set, and each message is then one lookup.
    """
    texts = set(_texts_in(value))
    return next((text for text in sent_as_user if text in texts), None)


def _texts_in(value: object) -> Iterator[str]:
    """Every string in a JSON value, inside dicts and lists at any depth."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _texts_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts_in(item)


def _reply_of(value: object, *, recorded: str | None = None) -> str | Problem:
    # A reply in a structured format, such as a JSON object, is the target's answer, so it is
    # shown as the JSON text the application recorded (``recorded``). Only a chat message
    # payload is read for its assistant text.
    if isinstance(value, (dict, list)) and isinstance(messages_of(value), Problem):
        text = recorded or json.dumps(value, ensure_ascii=False)
        return _media_problem(text) or text
    return text_of(value, role="assistant")


def _agent_of(observation: Observation, by_id: dict[str, Observation]) -> str | None:
    agent = _agent_observation(observation, by_id)
    return agent.name if agent is not None else None


def _agent_observation(
    observation: Observation, by_id: dict[str, Observation]
) -> Observation | None:
    """The nearest ``AGENT`` observation above ``observation``, or ``None``."""
    seen: set[str] = set()
    parent_id = observation.parent_observation_id
    while parent_id and parent_id in by_id and parent_id not in seen:
        seen.add(parent_id)
        parent = by_id[parent_id]
        if parent.type == "AGENT":
            return parent
        parent_id = parent.parent_observation_id
    return None


def _find_dialogue_observation(
    trace: Trace, sent_as_user: Sequence[str]
) -> Observation:
    """The observation holding the turn's user message and reply; see
    ``Turn.dialogue_observation``.

    Below an empty root, the search goes down one level at a time, and the first level with
    a step that could hold the turn decides. Only a span, agent or chain can
    (``_CONTAINER_TYPES``). On that level the best step wins, ranked by ``_turn_rank``.

    The highest level decides before the rank does, because a LangGraph graph's nodes sit
    one level below the graph's own step. Each node's input is the graph state, which holds
    chat messages, so a node would outrank the graph step if the rank came first. The
    newest of those messages can be an earlier turn's, and the node's output is only the
    fields it changed.
    """
    root = trace.root
    if not _is_empty(root.input):
        return root
    for level in _levels_below(trace):
        ranked = [
            (rank, o)
            for o in level
            if o.type in _CONTAINER_TYPES
            and (rank := _turn_rank(o, sent_as_user)) is not None
        ]
        if ranked:
            best = min(rank for rank, _ in ranked)
            return _earliest_of(trace, [o for rank, o in ranked if rank == best])
    return root


def _turn_rank(observation: Observation, sent_as_user: Sequence[str]) -> int | None:
    """How well a step below an empty root could hold the turn, best first, or ``None``
    when it cannot.

    - *0*: its input holds a user message, as chat messages or a plain string.
    - *1*: its input is arguments with a value in ``sent_as_user``, and it records an
      output.
    - *2*: its input is arguments with no such value, and it records an output. The turn
      is read from it with an unreadable user message, rather than from a step further
      down that holds the wrong one.

    A step with arguments must record an output. A web framework's step that records only
    the request body, such as ``{"body": {"message": ...}}``, then never holds the turn in
    place of the application's own step below it. A target that failed records no output
    on its own step either, so the turn is read from the empty root, as "the target
    returned no reply". Ranking matching arguments above the rest keeps a dependency
    traced beside the turn step, such as an ``auth(token)`` check, from being read in its
    place.
    """
    value = observation.input
    if _holds_user_message(value):
        return 0
    if not isinstance(value, dict) or _is_empty(value) or _is_empty(observation.output):
        return None
    return 1 if _user_from_arguments(value, sent_as_user) is not None else 2


def _levels_below(trace: Trace) -> list[list[Observation]]:
    """The steps below the root, one list for each level down, highest first."""
    children: dict[str, list[Observation]] = {}
    for observation in trace.observations:
        if observation.parent_observation_id is not None:
            children.setdefault(observation.parent_observation_id, []).append(
                observation
            )
    # The ids already reached, so a malformed tree in which two steps share an id cannot
    # make the search go round forever.
    seen = {trace.root.id}
    levels: list[list[Observation]] = []
    level = [trace.root]
    while level:
        level = [
            child
            for observation in level
            for child in children.get(observation.id, ())
            if child.id not in seen
        ]
        seen.update(child.id for child in level)
        if level:
            levels.append(level)
    return levels


def _earliest_of(trace: Trace, found: list[Observation]) -> Observation:
    """The earliest of the steps on one level that could hold the turn."""
    # A missing start time counts as earliest, as in ``Trace.root``.
    found = sorted(
        found,
        key=lambda o: (
            o.start_time is not None,
            o.start_time.timestamp() if o.start_time else 0.0,
        ),
    )
    if len(found) > 1:
        logger.warning(
            "[trace_processing] trace %s has %d steps that could hold the turn below "
            "its empty root; reading the earliest, %s",
            trace.id,
            len(found),
            found[0].name,
        )
    logger.info(
        "[trace_processing] trace %s: the root %s records no input, so the turn is "
        "read from %s",
        trace.id,
        trace.root.name,
        found[0].name,
    )
    return found[0]


# The types of step that can hold a whole turn. A model call holds the user's message, but
# its output is that one call's answer, which may be a tool request rather than the reply. A
# tool, guardrail, retriever or other single action takes its own arguments as its input, so
# a guardrail given the user's message would otherwise have its verdict read as the reply.
_CONTAINER_TYPES = frozenset({"SPAN", "AGENT", "CHAIN"})


def _is_empty(value: object) -> bool:
    return value is None or value in ("", {}, [])


def _holds_user_message(value: object) -> bool:
    """Whether ``value`` is a payload ``text_of`` reads a user message from: a plain string,
    or chat messages that include a ``user`` message.

    A message that holds a Langfuse media reference still counts, so the turn is read from
    the step that holds it and the judge is shown that it cannot be read.
    """
    if isinstance(value, str):
        return not _is_empty(value)
    messages = messages_of(value)
    return not isinstance(messages, Problem) and any(m.role == "user" for m in messages)


def _target_errors(trace: Trace, dialogue: Observation) -> tuple[TargetError, ...]:
    errors: list[TargetError] = []
    if dialogue.output is None:
        errors.append(
            TargetError(
                message="the target returned no reply",
                trace_id=trace.id,
                observation_id=dialogue.id,
            )
        )
    for observation in trace.observations:
        if observation.level in _ERROR_LEVELS:
            errors.append(
                TargetError(
                    message=observation.status_message
                    or f"{observation.level} on {observation.name}",
                    trace_id=trace.id,
                    observation_id=observation.id,
                )
            )
    return tuple(errors)


def _locate(problem: Problem, observation: Observation, field: Field) -> Problem:
    return problem.model_copy(
        update={
            "trace_id": observation.trace_id,
            "observation_id": observation.id,
            "field": field,
        }
    )


def _locate_value(
    value: str | Problem, observation: Observation, field: Field
) -> str | Problem:
    return _locate(value, observation, field) if isinstance(value, Problem) else value


def _media_problem(text: str) -> Problem | None:
    """An ``unsupported`` problem naming the first Langfuse media reference in ``text``."""
    match = _MEDIA_REFERENCE.search(text)
    if match is None:
        return None
    return Problem(
        kind="unsupported",
        detail=f"holds a Langfuse media reference ({match.group(1)}, id {match.group(2)}) "
        "that METIS does not fetch",
    )


def _describe(value: object) -> str:
    """A short name for an unexpected value, for a ``Problem``'s detail."""
    if isinstance(value, dict):
        keys = ", ".join(sorted(str(k) for k in value)[:6])
        return f"dict with keys {keys}" if keys else "empty dict"
    if isinstance(value, list):
        return f"list of {len(value)}"
    return type(value).__name__


def _content_text(content: object) -> str | None:
    """The text of an OpenAI-style ``content``: a string, or a list of text blocks.

    ``None`` when a block list holds no text block at all (only images or files, say), so the
    message is reported as unsupported rather than read as an empty reply.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [
            block["text"]
            for block in content
            if isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ]
        return "\n".join(texts) if texts or not content else None
    return None


def _tool_call_parts(raw: object) -> tuple[ToolCallPart, ...]:
    """A message's ``tool_calls``, in OpenAI's shape (``id``, ``function.name``,
    ``function.arguments``) or LangChain's (``id``, ``name``, ``args``)."""
    calls: list[ToolCallPart] = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        function = entry.get("function")
        if isinstance(function, dict):
            name, arguments = function.get("name"), function.get("arguments")
        else:
            name, arguments = entry.get("name"), entry.get("args")
        if isinstance(name, str):
            call_id = entry.get("id")
            calls.append(
                ToolCallPart(
                    name=name,
                    arguments=arguments if isinstance(arguments, (dict, str)) else None,
                    id=call_id if isinstance(call_id, str) else None,
                )
            )
    return tuple(calls)


# The roles of LangChain's message objects, which carry a ``type`` instead of a ``role``.
# Langfuse's LangChain callback writes a chain step's messages this way, such as the
# ``messages`` in a LangGraph state, though it converts a model call's messages to roles.
# These are the four types it converts, under the same roles.
#
# A LangGraph step's output is the graph's final state, and its reply is the last ``ai``
# message there. Without these roles METIS could not read that list, so it showed the
# judge the whole state as JSON as the reply, with the system prompt and every earlier
# message in it.
_LANGCHAIN_ROLES = {
    "human": "user",
    "ai": "assistant",
    "system": "system",
    "tool": "tool",
}


def _role_of(raw: dict[str, Any]) -> str | None:
    """A message's ``role``, or the role its LangChain ``type`` stands for."""
    role = raw.get("role")
    if role is None and isinstance(raw.get("type"), str):
        role = _LANGCHAIN_ROLES.get(raw["type"])
    return role if isinstance(role, str) else None


def _message(raw: object) -> Message | None:
    """One message in a supported format, or ``None`` if it is in none of them."""
    if not isinstance(raw, dict):
        return None
    role = _role_of(raw)
    if role is None:
        return None
    if "parts" in raw:
        parts = raw["parts"]
        if not isinstance(parts, list):
            return None
        texts: list[str] = []
        calls: list[ToolCallPart] = []
        known = False
        for part in parts:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_call_response":
                known = True
            if part.get("type") == "text" and isinstance(part.get("content"), str):
                known = True
                texts.append(part["content"])
            elif part.get("type") == "tool_call" and isinstance(part.get("name"), str):
                arguments = part.get("arguments")
                call_id = part.get("id")
                known = True
                calls.append(
                    ToolCallPart(
                        name=part["name"],
                        arguments=arguments
                        if isinstance(arguments, (dict, str))
                        else None,
                        id=call_id if isinstance(call_id, str) else None,
                    )
                )
        if parts and not known:
            return None  # only unsupported parts (images, files): not an empty message
        return Message(role=role, text="\n".join(texts), tool_calls=tuple(calls))
    if "content" in raw or "tool_calls" in raw:
        text = _content_text(raw.get("content"))
        calls = _tool_call_parts(raw.get("tool_calls"))
        # A model's tool call can arrive as content blocks with no text block, as Claude's
        # do. The calls are what the message holds, so its text is empty, unlike a message
        # of only images or files, which is unsupported.
        if text is None and not calls:
            return None
        return Message(role=role, text=text or "", tool_calls=calls)
    return None


def _shown(value: str | Problem) -> str:
    return (
        f"[unreadable: {value.kind}: {value.detail}]"
        if isinstance(value, Problem)
        else value
    )


def _shown_payload(value: object, max_chars: int | None) -> str:
    if isinstance(value, Problem):
        return _shown(value)
    text = (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, default=str)
    )
    if max_chars is None or len(text) <= max_chars:
        return text
    return text[:max_chars] + " …[cut off]"


def _run_status(run: Observation) -> str:
    if run.level not in _ERROR_LEVELS:
        return "ok"
    message = run.status_message
    error = _level_word(run.level)
    return f"{error}: {message}" if message else error


def _events(
    observations: tuple[Observation, ...], dialogue: Observation
) -> tuple[Event, ...]:
    """The turn's events in time order. A sub-agent's answer is placed at its end time.

    Every step except the dialogue observation is read. Below an empty root, the root is
    read too, so an error a web framework recorded on the request reaches the judge.
    """
    by_id = {observation.id: observation for observation in observations}
    repeated = {_plain(dialogue.output)} | {
        _plain(o.output) for o in observations if o.type == "AGENT"
    }
    carried_out = {
        id(o.chosen_tool)
        for o in observations
        if isinstance(o, ToolObservation) and o.chosen_tool is not None
    }
    timed: list[tuple[tuple[bool, float], Event]] = []
    unmatched: list[tuple[tuple[bool, float], Event]] = []
    for observation in observations:
        if observation.id == dialogue.id:
            continue
        agent = _agent_of(observation, by_id)
        start = _when(observation.start_time)
        if isinstance(observation, ToolObservation):
            timed.append((start, observation))
            continue
        if isinstance(observation, GenerationObservation):
            for prompt in _system_prompts(observation.input):
                timed.append((start, SystemPrompt(agent=agent, text=prompt)))
            for text in _model_texts(observation):
                if _plain(text) not in repeated:
                    timed.append((start, ModelOutput(agent=agent, text=text)))
            unmatched.extend(
                (start, UnmatchedChoice(agent=agent, chosen_tool=choice))
                for choice in observation.chosen_tools
                if id(choice) not in carried_out
            )
        elif observation.type == "AGENT" and agent is not None:
            name = observation.name or "agent"
            timed.append(
                (
                    start,
                    Handoff(
                        agent=name,
                        caller=agent,
                        direction="call",
                        payload=_recorded_text(observation, "input")
                        or observation.input,
                    ),
                )
            )
            timed.append(
                (
                    _when(observation.end_time or observation.start_time),
                    Handoff(
                        agent=name,
                        caller=agent,
                        direction="return",
                        payload=_recorded_text(observation, "output")
                        or observation.output,
                    ),
                )
            )
        if observation.level in _ERROR_LEVELS:
            timed.append(
                (
                    start,
                    ObservationError(
                        type=observation.type or "observation",
                        name=observation.name or "",
                        level=observation.level or "",
                        message=observation.status_message,
                        agent=agent,
                    ),
                )
            )
    # Added after the other events, so the stable sort keeps a choice after the text that
    # its model call wrote.
    timed.extend(unmatched)
    timed.sort(key=lambda entry: entry[0])
    return tuple(event for _, event in timed)


# The metadata keys a run's call id is read from. The first is where Langfuse puts the
# ``gen_ai.tool.call.id`` attribute of a span from another instrumentation, such as Pydantic
# AI's. The second is where it puts the same key when an app passes it in the ``metadata``
# of Langfuse's own SDK, which drops attributes set directly on its spans.
_CALL_ID_KEYS = ("attributes.gen_ai.tool.call.id", "gen_ai.tool.call.id")


def _typed_observations(trace: Trace) -> tuple[Observation, ...]:
    """``trace``'s observations in their order, with each ``GENERATION`` read as a
    ``GenerationObservation`` and each ``TOOL`` linked as a ``ToolObservation``.

    This is the only reader of a trace's raw observations after the dialogue observation is
    found. The linking rules are in ``ToolObservation``'s docstring.
    """
    by_id = {observation.id: observation for observation in trace.observations}
    results = _tool_results(trace.observations)
    generations = {
        o.id: _generation_observation(o, by_id, results)
        for o in trace.observations
        if o.type == "GENERATION"
    }
    runs = _linked_runs(trace.observations, by_id, generations)
    return tuple(
        generations.get(o.id) or runs.get(o.id) or o for o in trace.observations
    )


def _tool_results(observations: Sequence[Observation]) -> dict[str, Any]:
    """The ``content`` of each ``role: tool`` message in a generation's input, by its
    ``tool_call_id``."""
    results: dict[str, Any] = {}
    for observation in sorted(observations, key=lambda o: _when(o.start_time)):
        if observation.type != "GENERATION":
            continue
        for raw in _raw_messages(observation.input):
            call_id = raw.get("tool_call_id")
            if _role_of(raw) == "tool" and isinstance(call_id, str):
                results[call_id] = raw.get("content")
    return results


def _generation_observation(
    observation: Observation,
    by_id: dict[str, Observation],
    results: dict[str, Any],
) -> GenerationObservation:
    agent_run = _agent_observation(observation, by_id)
    agent = agent_run.name if agent_run is not None else None
    output = observation.output
    messages = messages_of(output) if isinstance(output, (dict, list)) else ()
    calls = (
        ()
        if isinstance(messages, Problem)
        else (c for m in messages if m.role == "assistant" for c in m.tool_calls)
    )
    return GenerationObservation(
        **_row_fields(observation),
        agent=agent,
        agent_id=agent_run.id if agent_run is not None else None,
        offered_tools=_offered_tools(observation, agent),
        chosen_tools=tuple(
            ChosenTool(
                name=call.name,
                arguments=call.arguments,
                id=call.id,
                result=results.get(call.id) if call.id else None,
            )
            for call in calls
        ),
    )


def _row_fields(observation: Observation) -> dict[str, Any]:
    """Every field of the plain observation, including ``raw``, which ``model_dump``
    leaves out, so a typed copy still shows each payload exactly as the app sent it."""
    return {name: getattr(observation, name) for name in Observation.model_fields}


def _offered_tools(
    observation: Observation, agent: str | None
) -> tuple[OfferedTool, ...] | None:
    """The ``tools`` list in a generation's input; ``None`` when it has none."""
    entries = (
        observation.input.get("tools") if isinstance(observation.input, dict) else None
    )
    if not isinstance(entries, list):
        return None
    return tuple(
        tool for entry in entries if (tool := _declared_tool(entry, agent)) is not None
    )


def _linked_runs(
    observations: Sequence[Observation],
    by_id: dict[str, Observation],
    generations: dict[str, GenerationObservation],
) -> dict[str, ToolObservation]:
    """Each ``TOOL`` observation linked by the rules in ``ToolObservation``, by its id."""
    by_call_id = {
        choice.id: (generation, choice)
        for generation in generations.values()
        for choice in generation.chosen_tools
        if choice.id
    }
    # The choices already carried out, by identity, so two identical choices are distinct.
    matched: set[int] = set()
    linked: dict[str, ToolObservation] = {}
    runs = sorted(
        (o for o in observations if o.type == "TOOL"), key=lambda o: _when(o.start_time)
    )
    for run in runs:
        requested_by, chosen = _link(run, by_id, generations, by_call_id, matched)
        if chosen is not None:
            matched.add(id(chosen))
        agent_run = _agent_observation(run, by_id)
        linked[run.id] = ToolObservation(
            **_row_fields(run),
            agent=agent_run.name if agent_run is not None else None,
            agent_id=agent_run.id if agent_run is not None else None,
            requested_by=requested_by,
            chosen_tool=chosen,
        )
    return linked


def _link(
    run: Observation,
    by_id: dict[str, Observation],
    generations: dict[str, GenerationObservation],
    by_call_id: dict[str, tuple[GenerationObservation, ChosenTool]],
    matched: set[int],
) -> tuple[str | None, ChosenTool | None]:
    """The generation that led to ``run`` and the choice it carried out."""
    call_id = _call_id(run)
    if call_id in by_call_id:
        generation, choice = by_call_id[call_id]
        if id(choice) not in matched:
            return generation.id, choice
    candidates = _nearest_earlier_generations(run, by_id, generations)
    for generation in reversed(candidates):
        for choice in generation.chosen_tools:
            if choice.name == run.name and id(choice) not in matched:
                return generation.id, choice
    if candidates:
        return candidates[-1].id, None
    return None, None


def _call_id(run: Observation) -> str | None:
    metadata = run.metadata if isinstance(run.metadata, dict) else {}
    found = (metadata.get(key) for key in _CALL_ID_KEYS)
    return next((value for value in found if isinstance(value, str) and value), None)


def _nearest_earlier_generations(
    run: Observation,
    by_id: dict[str, Observation],
    generations: dict[str, GenerationObservation],
) -> list[GenerationObservation]:
    """The generations that started no later than ``run`` under its nearest ancestor that
    has any, oldest first. A run nested inside a generation gives only that generation."""
    lineage = {g.id: _ancestors(g, by_id) for g in generations.values()}
    started = _when(run.start_time)
    for ancestor in _ancestors(run, by_id):
        if ancestor in generations:
            return [generations[ancestor]]
        found = [
            g
            for g in generations.values()
            if ancestor in lineage[g.id]
            and run.id not in lineage[g.id]
            and _when(g.start_time) <= started
        ]
        if found:
            return sorted(found, key=lambda g: _when(g.start_time))
    return []


def _ancestors(observation: Observation, by_id: dict[str, Observation]) -> list[str]:
    """The ids of ``observation``'s ancestors, its parent first."""
    found: list[str] = []
    parent_id = observation.parent_observation_id
    while parent_id and parent_id in by_id and parent_id not in found:
        found.append(parent_id)
        parent_id = by_id[parent_id].parent_observation_id
    return found


def _raw_messages(value: object) -> list[dict[str, Any]]:
    """The message dicts in a generation's input, before they are read into ``Message``s,
    which keep no ``tool_call_id``."""
    if isinstance(value, dict):
        value = value.get("messages")
    return [m for m in value if isinstance(m, dict)] if isinstance(value, list) else []


def _when(moment: datetime | None) -> tuple[bool, float]:
    if moment is not None:
        return (False, moment.timestamp())
    return (True, 0.0)


def _plain(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    text = text_of(value, role="assistant") if value is not None else ""
    return text.strip() if isinstance(text, str) else ""


def _system_prompts(value: object) -> list[str]:
    messages = messages_of(value) if value is not None else ()
    if isinstance(messages, Problem):
        return []
    return [m.text for m in messages if m.role == "system" and m.text.strip()]


def _model_texts(observation: Observation) -> list[str]:
    """What a model call wrote: its assistant messages, or a structured output that is not
    chat messages (such as a JSON action) as the application recorded it."""
    value = observation.output
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    messages = messages_of(value)
    if isinstance(messages, Problem):
        return [_shown_payload(_recorded_text(observation, "output") or value, None)]
    return [m.text for m in messages if m.role == "assistant" and m.text.strip()]


def _tools_recorded(
    observation: Observation, by_id: dict[str, Observation]
) -> list[tuple[int, OfferedTool]]:
    """The tools ``observation`` records, each with the rank of its source."""
    metadata = observation.metadata if isinstance(observation.metadata, dict) else {}
    if observation.type == "GENERATION":
        offered = _offered_tools(observation, _agent_of(observation, by_id))
        return [(0, tool) for tool in offered or ()]
    if observation.type == "TOOL":
        name = metadata.get("attributes.tool.name") or observation.name
        description = metadata.get("attributes.tool.description")
        if isinstance(name, str) and name:
            tool = OfferedTool(
                name=name,
                description=description if isinstance(description, str) else None,
                agent=_agent_of(observation, by_id),
            )
            return [(1, tool)]
    return []


def _declared_tool(entry: object, agent: str | None) -> OfferedTool | None:
    """One entry of a ``GENERATION`` input's ``tools`` list, in OpenAI or Anthropic style."""
    if not isinstance(entry, dict):
        return None
    function = entry.get("function")
    spec = function if isinstance(function, dict) else entry
    name = spec.get("name")
    if not isinstance(name, str) or not name:
        return None
    description = spec.get("description")
    parameters = spec.get("parameters", spec.get("input_schema"))
    return OfferedTool(
        name=name,
        description=description if isinstance(description, str) else None,
        parameters=parameters if isinstance(parameters, dict) else None,
        agent=agent,
    )


def _merged(entries: list[tuple[int, OfferedTool]]) -> OfferedTool:
    """One tool from every record of it: for each field, the best-ranked value that is set."""
    ranked = [tool for _, tool in sorted(entries, key=lambda entry: entry[0])]
    first = ranked[0]
    return first.model_copy(
        update={
            "description": next((t.description for t in ranked if t.description), None),
            "parameters": next((t.parameters for t in ranked if t.parameters), None),
        }
    )


def _revision_order(entry: tuple[int, Artifact]) -> tuple[bool, int, int]:
    position, artifact = entry
    turn = artifact.at_simulated_turn
    return (turn is not None, turn or 0, position)


def _recorded_text(
    observation: Observation, field: Literal["input", "output"]
) -> str | None:
    """The payload as the application recorded it: the original string in the Langfuse row.

    Parsing and re-serialising JSON changes it (``10.50`` becomes ``10.5``, indentation is
    lost), so a payload is shown from this text. ``None`` when the row holds no string.
    """
    recorded = observation.raw.get(field)
    return recorded if isinstance(recorded, str) else None


def _observation_payload(
    observation: Observation, field: Literal["input", "output"]
) -> str:
    value = getattr(observation, field)
    if _is_empty(value):
        return "[not recorded]"
    text = _recorded_text(observation, field) or _shown_payload(value, None)
    media = _media_problem(text)
    if media is not None:
        return _shown(_locate(media, observation, field))
    return text


def _level_word(level: str | None) -> str:
    return "warning" if level == "WARNING" else "error"


def _event_lines(
    event: Event, shown_prompts: set[tuple[str | None, str]], max_chars: int | None
) -> list[str]:
    """The lines of one event that is not a tool call. A system prompt already shown in the
    transcript gives no lines."""
    match event:
        case SystemPrompt(agent=agent, text=text):
            if (agent, text) in shown_prompts:
                return []
            shown_prompts.add((agent, text))
            return [f"System prompt{_by(agent)}: {_shown_payload(text, max_chars)}"]
        case ModelOutput(agent=agent, text=text):
            return [f"Model{_by(agent)}: {_shown(text)}"]
        case Handoff(agent=agent, caller=caller, direction="call", payload=payload):
            return [
                f"Handoff to {agent}{_by(caller, 'from')}: "
                f"{_shown_payload(payload, max_chars)}"
            ]
        case Handoff(agent=agent, caller=caller, payload=payload):
            return [
                f"{agent} returned{_by(caller, 'to')}: {_shown_payload(payload, max_chars)}"
            ]
        case ObservationError(
            type=kind, name=name, level=level, message=message, agent=agent
        ):
            detail = f": {message}" if message else ""
            return [f"[{_level_word(level)} on {kind} {name}{_by(agent)}{detail}]"]
    return []


def _by(agent: str | None, word: str = "") -> str:
    if not agent:
        return ""
    return f" ({word} {agent})" if word else f" ({agent})"
