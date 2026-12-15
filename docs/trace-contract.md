# The Trace Contract

**Status:** normative. RFC 2119 keywords (MUST, MUST NOT, SHOULD, MAY) carry
their usual force. This document is a peer of [architecture.md](architecture.md)
and [runner-contract.md](runner-contract.md). The how-to for instrumenting an
application is
[Set up observability](../website/docs-site/docs/set-up-observability.md),
which is explanatory and cites the clauses below rather than restating them.

**Applies to:** every target application whose Langfuse traces METIS grades.

## 1. What this contract is for

METIS does not grade a target from the simulation. It grades the traces the
target sends to Langfuse, read back through Observations API v2. This document
states what those traces must hold for the graders to read them correctly, at
three levels: the session (one trial), the trace (one turn) and the observation
(one step inside a turn).

Langfuse is a core assumption of this contract. METIS reads traces only from
Langfuse, and most terms below are Langfuse's own: the session, the observation
and its types, `isRootObservation`, `usageDetails`, and the media reference
token. Other observability tools, such as Arize Phoenix, also take
OpenTelemetry traces, but they store them under a different data model, and
METIS has not been tested with any of them.

```
  SESSION  one trial                                     section 3.1
  │  the same sessionId on every trace, returned by the app to the runner
  │
  ├── TRACE  turn 1                                      section 3.2
  │   └── root observation  (type agent or span)
  │       │  input  = the user message
  │       │  output = the final answer
  │       │
  │       ├── generation  "plan"                         section 3.3
  │       │     input  = role-labelled messages
  │       │     output = the assistant message
  │       │     model, usageDetails, totalCost
  │       │
  │       ├── tool  "search"
  │       │     input = arguments, output = result
  │       │
  │       └── generation  "answer"
  │
  ├── TRACE  turn 2   (same shape, same sessionId)
  └── TRACE  turn 3   ...
```

The observation names are examples. What the contract fixes is the nesting, the
fields on each observation, and the payload shapes inside `input` and `output`.

Every grader reads a trace through `metis.core.trace_processing`, so each clause
names the function there, or in the session fetch, that depends on it. Graders
change often, and the reader functions change rarely.

## 2. Scope and definitions

| Term | Meaning |
| --- | --- |
| **session** | Every trace that carries one `sessionId`. One trial is one session. |
| **trace** | Every observation that carries one `traceId`. One trace is one **recorded turn** ([GLOSSARY.md](../GLOSSARY.md)). |
| **observation** | Langfuse's name for one step in a trace. Langfuse describes it as its own representation of an OpenTelemetry span. Every observation arrives as an OpenTelemetry span, and its type says what kind of step it is. |
| **root observation** | The observation Langfuse marks with `isRootObservation`. |
| **dialogue observation** | The observation METIS reads the turn's user message and reply from. It is the root observation, unless the root's `input` is empty. Then it is a `span`, `agent` or `chain` observation on the highest level below the root that has one that could hold the turn. On that level, one whose `input` holds a user message METIS can read (section 4) comes first. Next comes one whose `input` is **arguments** holding the user's message (the T5 note on arguments), then one whose `input` is other arguments. One with arguments counts only when it records an `output`. When no observation qualifies, it is the root. It is a role METIS gives one observation, not a Langfuse observation type. |
| **arguments** | A dialogue observation's `input` when it is a dict that holds no chat messages: the values the application called the step with, such as a function's arguments under Langfuse's `@observe` or the fields a LangGraph graph is given. |
| **generation**, **tool**, **agent**, **span** | The Langfuse observation types, as sent with `as_type`. In this contract, `span` means only Langfuse's generic type, the default for a step with no other type. It does not mean every OpenTelemetry span. |

This contract covers what the target emits. It does not cover:

- *`SessionTraces`* in `metis.core.traces`, which is METIS's own copy of the
  rows it fetched, saved under `outputs/traces/`.
- *The Langfuse server and SDK versions.* Those are setup items in the
  observability checklist (#287), because they are not about the shape of a
  trace.

Section 3 states the clauses as tables, one for each level, with these columns:

- *ID* is the clause's name. The observability checklist (#287) cites it. An
  ID is never reused or renumbered, so a clause added later can sit out of
  order in its table.
- *Kind* is MUST or MUST NOT for a requirement, which METIS needs to grade
  correctly. It is SHOULD or MAY for a recommendation, which Langfuse advises
  or which improves what a judge sees.
- *Reader* is the function that depends on the clause, or "none yet" when
  METIS does not read it.
- *If broken* is what METIS does with a trace that breaks the clause.
- *Silent* says whether that break goes unreported. A silent break produces no
  `Problem` and no `errored` result: METIS reads the trace and grades less than
  the target recorded. Recommendations have no entry, because METIS needs none
  of them to grade.

Notes under a table add detail that does not fit in a cell.

## 3. Clauses

### 3.1 Session

| ID | Kind | Rule | Reader | If broken | Silent |
| --- | --- | --- | --- | --- | --- |
| T1 | MUST | The root observation of every trace in a trial carries the trial's `sessionId`, even in a trial of one turn. | `_session_trace_ids()` in `metis.engine.extractor.langfuse`, called by `fetch_session()` | A trace without it is not fetched, so the session has fewer recorded turns than the trial had. When no trace is found, the session fails with "no traces in Langfuse" and is not graded. | No |
| T2 | MUST | The `sessionId` is the ID the application returns to its caller, which the runner copies under the runner contract's principle [P1](runner-contract.md#1-what-a-runner-is-for). No other trial shares it. | `fetch_session()` | With a different ID, METIS finds nothing for the trial. With a shared ID, the turns of both trials are graded as one conversation. | Yes, for a shared ID |

- *T1:* a trial of one turn needs the ID as well, because METIS finds a
  trial's traces only through its session ID.
- *T1:* the other observations of a trace SHOULD carry the same ID, as
  Langfuse's `propagate_attributes()` does. METIS does not need them to,
  because it fetches each trace it found in full, by `traceId`. A child step
  that a framework stamped with another session ID is still graded.

### 3.2 Trace

| ID | Kind | Rule | Reader | If broken | Silent |
| --- | --- | --- | --- | --- | --- |
| T3 | MUST | Each message the simulated user sends produces exactly one trace in the session, and the session holds no other trace. | `turns()`, which numbers the recorded turns `turn:1`, `turn:2` and so on, after `fetch_session()` sorts them | The recorded turns stop matching the simulated turns. A background job that stamps the session ID adds a turn the user never had, and a message handled with no trace leaves a gap. | Yes |
| T4 | MUST | Each trace has exactly one root observation. Every other observation of the turn is in the same trace and nests under the root, directly or through other observations. | `Trace.root` in `metis.core.traces`, and the parent links that `turns()` follows | A step that ran outside the root, for example in a thread that lost the tracing context, becomes a trace of its own, which breaks T3. When a trace has several roots, METIS picks the earliest. | Yes, apart from a warning in the log |
| T5 | MUST | The dialogue observation's `input` holds the message the user sent, as a plain string or as role-labelled messages that include a `user` message (section 4). | `text_of()`, through `turns()`, into `Turn.user` | The judge sees `[unreadable: unsupported: …]` in place of the user's message, and grades the turn without it. | No, the judge sees a marker |
| T6 | MUST | The dialogue observation's `output` holds the answer the application gave the user, whenever it gave one: a plain string, an `assistant` message, or a JSON object or array that is itself the answer (section 4). | `turns()`, into `Turn.reply` and `Turn.target_errors` | An empty `output` is evidence against the target: METIS records "the target returned no reply" and grades the turn as a target failure. An output METIS cannot read makes the turn's trace-scope graders return `errored`. | No |
| T7 | SHOULD | The root observation is of type `agent` or `span`. | None yet. With an `agent` root, the transcript names that agent on each step beneath it. | | |

- *T3:* what keeps the traces in step with the turns:
  - *Order.* METIS orders the traces by the start time of their root
    observations, so the root's start time MUST reflect when the turn began, as
    the Langfuse SDK records it.
  - *Sampling.* A `sample_rate` below 1, set in code or with
    `LANGFUSE_SAMPLE_RATE`, makes the SDK send only that share of the traces and
    drop the rest. Keep it at 1 for any session that METIS grades.
  - *Unsent traces.* The SDK sends traces in batches, and sends the rest when
    the process exits normally. A process that is killed, crashes, or is frozen
    between requests, as on a serverless platform, loses the traces it has not
    sent yet. Such an application calls `flush()` before each request ends.
    Traces that arrive late are fine, because METIS grades a session only once
    Langfuse has stored nothing new for it for a quiet period.
- *T5:* when the input holds several messages, METIS reads the last `user`
  message.
- *T5 and arguments:* three common ways of tracing an application record
  arguments as the turn's input, not chat messages:
  - *Langfuse's `@observe` decorator* on the function that handles the turn
    records its arguments, such as `{"args": ["Move my booking", "u-42"],
    "kwargs": {}}`.
  - *A LangChain prompt chain* traced with Langfuse's LangChain callback
    records the template's variables, such as `{"question": "…", "company":
    "…"}`.
  - *A LangGraph graph* traced with the same callback, passed to the graph
    call, records the fields the graph was given, such as `{"incoming": "…",
    "tenant": "…"}`.

  The user's message is then the text in the arguments, at any depth, that a
  model call in the same trace was sent, unchanged, as its newest `user`
  message. Only an exact match counts, so a model call sent the user's words
  inside the application's own wording doesn't match. When no model call
  matches, the judge sees `[unreadable: unsupported: the step's input is
  arguments …]`. This happens when the application changes the user's words
  before every model call, when no model call in the turn is traced, or when
  the message holds no text, such as an image on its own. An application that
  records the user's message as a plain string or as chat messages does not
  depend on this rule. One that builds a wrapped prompt before the turn starts
  and passes it in beside the user's words can have that prompt read as the
  user's message.
- *T5 and T6 under a traced web framework:* FastAPI, and other web frameworks
  with OpenTelemetry tracing turned on, record each request as a step above the
  application's own. That step becomes the root, and it records no input or
  output. METIS then reads the turn from the application's step below it, which
  is the dialogue observation, so the application does not need to change. The
  highest level with such a step decides, so a LangGraph graph's step is read,
  not the nodes below it, whose inputs hold the graph's messages. On one level,
  a step that holds chat messages or a plain string comes before one whose
  input is arguments, so a dependency traced beside the application's step,
  such as an authentication check, is not read in its place. A step whose input
  is arguments counts only when it records an output, so a step the framework
  adds that records only the request body does not hide the application's own
  step below it. An
  application that records no step of its own for the turn, only model calls,
  still breaks T5 and T6. METIS never reads the turn from a model call, because
  the call's output is that one call's answer, which may be a tool request
  rather than the reply. It never reads it from a tool, guardrail or other
  single action either, because a guardrail given the user's message would have
  its verdict read as the reply.

### 3.3 Observation

| ID | Kind | Rule | Reader | If broken | Silent |
| --- | --- | --- | --- | --- | --- |
| T8 | MUST | Each call to a model is its own `generation` observation. A model call is not recorded as a `span`, and a whole agent loop is not wrapped in one generation that records only its final output. | `generation_count()`; `execution_step_count()`; and `turns()`, which reads system prompts and model output only from generations | The judge does not see the call's system prompt or what it wrote, the model-call count and the step count are wrong, and Langfuse cannot infer the call's cost (T12). | Yes |
| T9 | MUST | A generation's `input` holds the messages sent to the model as role-labelled messages in a supported shape (section 4). A system prompt is a message with the role `system` inside that list. | `messages_of()`, through `turns()`, which `render_session()` shows as `System prompt (agent):` lines | The judge sees no system prompt for that call. | Yes |
| T10 | MUST | Every generation records `usageDetails` with the `input` and `output` token counts that the model's provider returned for the call. | `usage_of()` | When no observation records usage, the resource-use graders return `errored`. When only some do, `usage_of()` sums those, so the total is too low. That case is the worse one, because nothing flags it. | Yes, when only some record it, or when the counts were estimated |
| T11 | MUST | Every generation records the `model` it called. | `usage_of()`, which groups usage by model, and Langfuse's cost inference (T12) | That call's usage is grouped under no model, and Langfuse cannot infer its cost, which breaks T12. | Yes, for the grouping |
| T12 | MUST | Every generation that records usage also has a cost, which METIS reads from `totalCost`. The application sends it, or Langfuse infers it. | `usage_of()`, into `Usage.cost` | When any counted call has tokens but no cost, the session's cost is unknown rather than a partial sum, and the monetary-cost grader returns `errored`. When a model definition prices only some of the usage keys sent, Langfuse prices those alone, so the cost is too low. | Yes, for partial pricing |
| T13 | MUST | Each tool call is a `tool` observation. Its `input` is the call's arguments as a JSON object, and its `output` is the result. | `turns()`, into a `ToolObservation` in `Turn.observations`; `tool_arguments()`; `tool_result()`; `tool_call_count()`; and `execution_step_count()` | The tool call is not counted. When no generation records the model choosing a tool either, graders that need tool activity, such as robustness to tool failures, skip the session as though the target made none. Whether the judge sees the call depends on what else the trace records, as the note below explains. Arguments that are not a JSON object are shown as `[unreadable: …]`. | Yes, for a tool call recorded as a span |
| T14 | SHOULD | A tool call nests under the `agent` or `span` observation that ran it, as a sibling of the generation that asked for it, and a generation nests under the agent that made it. | `turns()`, which names each step after its nearest enclosing `agent` observation, and links each tool call to the generation that asked for it | The transcript does not say which agent made a call, and a tool call can be linked to the wrong generation, as the note below explains. | |
| T24 | SHOULD | A tool call records the id of the model's call that it carries out, as the `gen_ai.tool.call.id` attribute. An application traced with the Langfuse SDK passes it in the observation's `metadata`, because the SDK drops attributes set directly on its spans. | `turns()`, which links the tool call to the generation whose `tool_calls` hold that id | METIS links the tool call by its name and position instead, which can pick the wrong choice, as the note under T14 explains. | Yes |
| T15 | SHOULD | Each sub-agent run is an `agent` observation nested under its caller, with the task it was given as `input` and what it returned as `output`. | `turns()`, which shows the run as `Handoff to …` and `… returned` lines; and `execution_step_count()` | The judge sees the sub-agent's steps but not the handoff, and the step count leaves out the run itself, though it still counts the steps inside it. | |
| T16 | SHOULD | A generation records the tools the model was offered, as a `tools` list in its `input`, in OpenAI or Anthropic request format. | `turns()`, into each `GenerationObservation`'s `offered_tools`, which `render_session()` shows before what the call did as a `Tools offered to …` line, and which the tool-choice judges grade each choice against | The judge sees `Tools offered to …: not recorded`. The tool-choice judges then work out the agent's options from its system prompts and actions, and can misjudge a choice when those do not name every option. | |
| T17 | SHOULD | A step that failed is recorded with `level` set to `ERROR`, or `WARNING` for a problem the step recovered from, and with the error text as `statusMessage`. A step that did not fail SHOULD NOT have the level `ERROR`. | `turns()`, into `Turn.target_errors` and the transcript's `[error on …]` lines | The judge does not see the failure. METIS treats a recorded error as evidence about the target, so a false one counts against it. | |
| T22 | MUST | Every observation records when it started and when it ended. The Langfuse SDK records the end time when a step ends, for example when its `with` block exits. | `session_elapsed_seconds()`, which measures from the earliest start time to the latest end time | A step with no end time is left out of the measurement, so when the last step never ended, the elapsed time is too short. | No, a console warning names each step that never ended |

- *T9:* a system prompt held anywhere else is not read. Examples are a
  top-level `system` key beside `messages`, as in Anthropic's request format,
  and a single string that holds the prompt and the user's text together.
- *T10:* how METIS reads the counts:
  - *Where they come from.* The application sends the counts the provider
    returned, for example with `usage_details`. When it sends none, any counts
    in the trace are an estimate, for example from an older Langfuse server or
    a library that counts the tokens in the generation's recorded `input` and
    `output`. An estimate does not meet T10, because it counts what the
    application recorded rather than what it sent: a generation that records a
    summary of its prompt gets the summary's count. The trace looks the same
    either way, so METIS cannot tell an estimate from a sent count. Cost is
    different. T12 accepts a cost that Langfuse infers, because it multiplies
    the sent counts by the prices of a model definition.
  - *The total is optional.* A generation that sends `input` 100 and `output`
    20 with no `total` counts as 120.
  - *Other keys are kept apart.* A key such as `input_cached_tokens` is summed
    across generations and reported on its own, not added to the input or the
    total.
  - *A parent span's count does not replace its generations' counts.* When an
    observation records usage and so does something beneath it, METIS counts
    only the one beneath, so a rolled-up count is never added twice. If a span
    records 120 tokens for two generations and only one of them records its own
    60, METIS counts 60.
- *T12:* the cost can come from either of two places:
  - *Sent by the application,* as `cost_details`. A cost that is sent takes
    priority over an inferred one.
  - *Inferred by Langfuse,* from the usage and the `model`, when a model
    definition in Langfuse matches the model name. The definition has to price
    each usage key sent.

  Langfuse infers cost only when it stores the generation, so a model
  definition added later does not price generations already stored. Unlike the
  other clauses, the inferred cost depends on the Langfuse project's settings
  rather than on the application's code. Set up observability explains how to
  check it and add a model definition, in "Model prices in your Langfuse
  project".
- *T13:* when the tool that ran is not recorded as a `tool` observation, what
  the judge sees depends on the rest of the trace:
  - *The tool chosen by the model is recorded,* in the `tool_calls` of the
    generation that chose it. The judge sees the tool and its arguments as a
    `Model … called …` line. It sees the result only when the app passed the
    result back to the model in a later generation.
  - *Nothing else is recorded,* for example when the tool that ran is a
    `span`. The judge does not see the call at all.
- *T14:* Langfuse records no link from a tool call to the model's choice that
  started it, so METIS works one out. It takes the tool calls oldest first and
  uses the first of these rules that applies:
  1. *The id.* The tool call records the call's id (T24), and a generation
     chose a tool with that id.
  2. *The name and the position.* METIS looks for generations that started
     before the tool call, first beside it under its parent, then under each
     ancestor in turn, and stops at the first that has any. Of those, it takes
     the latest one that chose a tool with the call's name and has no tool
     call linked to that choice yet. A tool call nested inside a generation
     belongs to that generation.
  3. *The position alone.* There are such generations, but none chose the
     tool, as when the app ran a tool on its own. The tool call is linked to
     the latest of them, with no choice.
  4. *Nothing.* No generation started before the tool call above it, so it
     is linked to none.

  A choice that a tool call carried out is shown to the judge once, as a
  `Tool …` line. A choice that no tool call carried out, such as one the app
  rejected, is shown as a `Model … called …` line. Rule 2 can pick the wrong
  choice when a model chose the same tool more than once without a tool call
  for each, because nothing else tells those choices apart. The judge then
  sees the arguments of the wrong attempt. T24 avoids this.
- *T16:* METIS does not read `tool_choice`, so the judge is not told when a
  call forced the model to use one tool. Langfuse's OpenAI drop-in does not
  record `tool_choice` for Chat Completions, only for the Responses API.

### 3.4 Recommendations

| ID | Kind | Rule | Reader | If broken |
| --- | --- | --- | --- | --- |
| T18 | SHOULD | Follow [Langfuse's best practices](https://langfuse.com/docs/observability/best-practices). Where they and this contract differ, this contract wins, and section 5 lists each known difference. | | |
| T19 | SHOULD | Each trace carries a `userId`, set with `propagate_attributes()`. | None yet. The session fetch filters only on `sessionId`. | |
| T20 | SHOULD | Each trace carries `tags`, set with `propagate_attributes()`. | None yet. | |
| T21 | MAY | A target filters out HTTP, database and framework-internal spans, as Langfuse suggests. | None for plain spans. The transcript shows no `span` unless it recorded an error, and the step count leaves spans out. | |
| T23 | SHOULD | A `mask` function given to the Langfuse SDK leaves alone the text METIS reads: the dialogue observation's `input` and `output`, the messages in a generation's `input` and `output`, and a tool call's `input` and `output`. | `turns()`, which shows the judge that text as the SDK sent it | The judge grades the masked text, such as `***`, in place of what was said, and nothing reports it. |

- *T21:* a filter MUST NOT break T4, T8 or T13, so it keeps the root
  observation, every generation, tool and agent observation, and any span with
  one of those beneath it. A filtered parent leaves the steps beneath it
  attached to an observation that does not exist, which breaks T4. The
  checks for T4, T8 and T13 therefore catch a filter that drops too much, and
  T21 needs no check of its own.
- *T23:* a mask can be needed for privacy, which is why this is not a MUST.
  Mask as narrowly as the policy allows, for example an ID number rather than
  the whole message. A grader that judges masked text grades what the mask
  left, not what the user or the target said.

## 4. Supported payloads

The readers accept the shapes below. Anything else is reported as
`unsupported`. Adding a shape means one row here and one reader change in
`metis.core.trace_processing`, so change both together.

| Shape | Accepted in |
| --- | --- |
| A plain string | the dialogue observation's `input` (T5) and `output` (T6); a generation's `output`; a tool's `output` |
| `{"role", "content"}`, a list of these, or `{"messages": [...]}` of these, in OpenAI style. `content` is a string or a list of blocks, and blocks of type `text` are joined. A message with `tool_calls` whose blocks hold no text, as a Claude model's tool call does, has empty text | the dialogue observation's `input` and `output`; a generation's `input` (T9) and `output` |
| `{"role", "parts": [...]}` or a list of these, in the OpenTelemetry GenAI style of `gen_ai.*.messages` | the same as the row above |
| LangChain's message objects, `{"type", "content", …}` with a `type` of `human`, `ai`, `system` or `tool`, read as the roles `user`, `assistant`, `system` and `tool`. Langfuse's LangChain callback records these on a chain step, such as the `messages` in a LangGraph graph's state, and converts a model call's messages to the `role` style above | the dialogue observation's `input` and `output`; a generation's `input` and `output` |
| A dict that holds no chat messages, read as **arguments**: the user's message is the text in it that a model call was sent as its newest `user` message (the T5 note on arguments) | the dialogue observation's `input` (T5) |
| An assistant message's `tool_calls`, each in OpenAI style (`id`, `function.name`, `function.arguments`) or LangChain style (`id`, `name`, `args`), with each result as a `role: tool` message that has the call's `id` as `tool_call_id` | a generation's `output` for the calls, and a later generation's `input` in the same trace for the results (T13) |
| A JSON object | the dialogue observation's `output`, as a structured answer; a generation's `output`, as a structured action; a tool's `input` (T13) and `output` |
| A JSON array that is not chat messages, such as a list of search hits | the dialogue observation's `output`; a tool's `output` |

A payload sent as a string is parsed as JSON when it starts with `{` or `[`
and parses to an object or array. METIS still shows a JSON payload to the judge
as the text the application sent, because parsing and writing it again changes
it (`10.50` becomes `10.5`). A string that looks like a dict but is not JSON,
such as a tool output in Python syntax, stays a string.

## 5. Differences from Langfuse's advice

| Langfuse says | This contract says |
| --- | --- |
| A single-request app "probably doesn't need sessions" | A session ID is always required, even for a one-turn trial (T1), because METIS finds a trial's traces only through it |
| Put user-provided images in the user message, as a content part or a Langfuse media reference | Not supported yet; see section 6 |
| Cost details are optional, because Langfuse prices from the model name | The same, but every generation must end up with a cost (T12), so a model name without a matching model definition needs a custom definition or a sent cost |

## 6. Limitations and conformance

These are limits of METIS today, not rules for a target to follow:

- *Media.* Langfuse replaces uploaded images and files with a reference token,
  `@@@langfuseMedia:type=…|id=…|source=…@@@`. METIS does not fetch the media, so
  it reports any text holding a token as `unsupported`. In the dialogue
  observation's output, the turn's trace-scope graders return `errored`. In
  the user's message or a tool result, the judge sees an `[unreadable: …]`
  marker in its place. A
  message whose `content` holds only image or file blocks is also unsupported.
  Support is #316.
- *Observation types.* The judge is shown only `generation`, `tool` and
  `agent` observations. It is not shown `retriever`, `guardrail`, `chain`,
  `embedding`, `event` or `span` observations, except as an error line when
  their level is `ERROR` or `WARNING`. Langfuse's LangChain integration records
  each retrieval step as a `retriever`, so the documents it found never reach the
  judge. Graders that check a reply against what the agent retrieved then grade
  it as unsupported, and no `Problem` is reported. Support is #321.
- *Tracing that records generations only*, with no root observation per turn,
  fails T4 to T6 by design. Support is #289.
- *Framework payloads.* Which payloads that agent frameworks record METIS can
  read is researched in #288.

A break marked silent in the tables produces no `Problem`, so a check must look
for it directly rather than wait for one. Every other break shows up as a
failed fetch, a `Problem` from a reader, or an `errored` grader result. The
silent breaks are:

- *T2*, a session ID shared by two trials.
- *T3*, an extra or missing trace, for example one dropped by sampling.
- *T4*, a trace with several roots, which only logs a warning.
- *T8*, a model call recorded as a span or folded into one generation.
- *T9*, a system prompt that is not a role-labelled message.
- *T10*, usage recorded on only some generations, or counts that were
  estimated because the application sent none.
- *T11*, a generation with no model name, whose usage is grouped under no model.
- *T12*, a model definition that prices only some of the usage keys sent.
- *T13*, a tool call recorded as a span.

The limitation on observation types above is silent too.

The
observability checklist (#287) checks a target against each requirement, and
cites the clause IDs above.
