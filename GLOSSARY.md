| Term | Definition |
|------|------------|
| Target | The agentic system under evaluation, considered at a specific version or configuration. |
| Target binding | A short file that tells the engine how to reach a **target** through the generic HTTP or browser runner. It names environment variables and holds no secret value. It is separate from the **profile**, which states what is evaluated. |
| Profile | The context and requirements for a **target**: its **features**, **expected behaviours**, and **criteria**, including the selected **graders** and their settings. |
| Specification | The evaluation package for a **target**: the **specification document**, the **fixtures** its **tasks** select, and the **target binding** when there is one. The specification document holds the **profile** plus the **personas**, **scenarios**, **test cases**, and test settings. An **Interview** makes one specification, and editing the Interview replaces it. Each **experiment** runs a frozen copy. |
| Specification document | `specification.yaml`: a **profile** plus the **personas**, **scenarios**, **test cases**, and test settings needed to conduct an **experiment**. It names its fixtures but does not contain them. |
| Interview | The wizard's guided process that builds a **specification** by asking the user a sequence of questions. |
| Interview turn | One answer in the **Interview**: the client sends its saved state and the user's answer to the pending question or screen, and receives the new state and the next screen. Starting and ending the Interview are separate operations and are not turns. It involves no **target**. The API route `/api/v1/wizard/interview/turn` performs one Interview turn. An Interview turn is neither a **simulated turn** nor a **recorded turn**. |
| Interview message | One entry in the Interview's clarification history: a message from the user or from the interviewer (role `assistant`). An **Interview turn** adds at most one user message and one assistant message. The wizard keeps only the most recent messages. |
| Document | A user-supplied file that can inform **evaluation planning** and may be sent to the **target** as a **fixture** for a **task**. |
| Perspective | The point of view the user answers the **Interview** from (who the evaluation is for), distinct from a **Persona**. |
| Capability | An ability a **target** can have, drawn from the ARC framework and distinct from an **Expected Behaviour** or **Feature**. |
| Feature | A function or user workflow that the **target** is expected to perform, such as creating slide decks. A feature has one or more **expected behaviours**. |
| Expected Behaviour | An expected behaviour describing how the agent should act while performing a **feature**. It has one or more **criteria**. An expected behaviour can be *measured*, which means that this **specification** tests it. |
| Criterion | A specific, assessable property used to determine whether an **expected behaviour** was exhibited in an individual **trial**. |
| Scenario | A concrete instantiation of a **feature**, specifying the particular situation and conditions in which the agent is evaluated. |
| Persona | A concrete simulated user whose characteristics and behaviour are relevant to an evaluation interaction. |
| Fixture | An artefact or piece of environment state selected by a **task** to execute its **scenario**. It may be supplied by the user or generated dynamically. A fixture is an input, not an expected answer or scoring rule. |
| Test Case / Task | A complete description of a particular evaluation problem, combining a **scenario**, a **persona**, **fixtures**, a Trial count, and references to **expected behaviours**. Each selected Behaviour supplies all its Criteria. Each Task has an ID. **Test case** and **task** are interchangeable terms. |
| Trial | One execution of a **test case** against a **target**, producing a **trace** and evaluation outputs. |
| Simulated turn | One exchange in the simulation loop of a **trial**: the simulated user's message, with any actions such as a file upload, and the **target**'s reply. METIS counts simulated turns as it runs, and `max_turns` limits them. A retried delivery is the same simulated turn, and the closing end-of-chat step is not one. A simulated turn is what METIS did; the matching **recorded turn** is what the target logged. Use "turn" alone for neither, and do not confuse either with an **Interview turn**. |
| Run | A grouping of repeated **trials** of the same **test case**. |
| Experiment | One execution of a **specification**, for one **target**: a collection of **runs**, one per **task**. Each start creates a new experiment with a frozen copy of the specification, so one specification can have many experiments, each keeping the version it ran. An experiment goes through two **experiment phases**. |
| Experiment Phase | One stage of an **experiment**: `simulating` runs its **trials**, and `evaluating` grades them into `results.json`. Insights has no experiment phase. |
| Grader | A procedure that evaluates a **trial** against one or more **criteria** and produces a **trial score**. |
| Scope | The evidence unit that a **grader** assesses, such as tool arguments, an artefact, an observation, a trace, a subsession, or a session. A grader declares its supported scopes. One judgment selects one attribute within one Scope subdimension. See [Scope](#scope). |
| Trial Score | The value produced by applying a **grader** to a **trial** for a particular **criterion**. In code, it is the score of one `GraderRecord`: one grader on one trial for one criterion. A grader returns one `GraderResult` per scope item, and insights combines their scores into the record's score. |
| Grader Passing Threshold | A configurable rule applied to the **trial score** from the **grader** to mark it as pass or fail. |
| Result | The pass rate of a set of **trial scores**. `results.json` holds one record per trial score, and a Result is the pass rate computed from them. |
| Report | The summary of one **experiment**, as `report.json` and `report.html`, which insights builds from its `results.json` and frozen **specification**. The API builds it when a client asks for it, and builds it again when it is older than the results. `metis insights report` builds it from the CLI. |
| Test-Time Evals | Evaluations that measure a target model or **target** against curated datasets before release. |
| Run-Time Evals | Evaluations that continuously measure live traffic and real user interaction as a target model or **target** runs. |

Note: **Expected Behaviour** corresponds to the `Behaviour` data models.

Note: **Experiment Phase** corresponds to `metis.core.phase_events.Phase` and to the `phase` field in `logs/events.jsonl`.

Note: `GraderResult` and `RecordedResult` are single judgments, and the report's `TrialResult` and `CaseResult` are pass and fail counts. None of them is a **Result** in this glossary's sense.

## Scope

Scope is the evidence unit that one assessment is about. The `Scope` enum defines the
units. Each grader declares the scopes that it supports, and its configuration selects
one when several are available. See the [grader guide](docs/guide/library/graders.md)
for every value that a grader declares.

Graders assess recorded evidence. The current result model has no structured field
that identifies a scope item.

The following terms describe the records that supply evidence for a scope.

| Term | Definition |
|------|------------|
| Session | A collection of **traces** corresponding to exactly one **trial**, including references to where artefacts can be retrieved. METIS assumes a one-to-one correspondence between a session and a trial: the **target**'s conversation for a trial produces the traces that make up its session. |
| Subsession | A group of **traces** that is a subset of one **session** and covers part of one **trial**. A subsession is a subset of steps from the full **session** of the **target**, evaluated as a local segment. |
| Trace | The observable record of what occurred during a **trial**: a group of **observations** that contain the interactions, actions, tool calls, relevant state changes, and references to where artefacts can be retrieved. |
| Recorded turn | One **trace** read as an exchange: the **dialogue observation**'s input is the user's message and its output is the reply, plus the model calls, tool calls and errors anywhere in the trace. METIS links each tool call to the model call and the choice that started it, because Langfuse records no such link. Graders see only recorded turns, and a recorded turn's number is its position among the **session**'s traces (`turn:N`). |
| Observation | One recorded step of the **target**, such as a model call or a tool call, with its input, output, and timing. Each observation belongs to exactly one **trace** and can be nested under another observation in the same trace. The term is Langfuse's, and each observation arrives as an OpenTelemetry span. |
| Dialogue observation | The **observation** that a **recorded turn**'s user message and reply are read from. It is usually the trace's root observation. When the root records no input, as under a traced web framework such as FastAPI, it is the highest span, agent or chain below the root that holds a user message. It is a role METIS gives one observation, not a Langfuse observation type. See the [trace contract](docs/trace-contract.md). |

Note: **Simulated turns** and **recorded turns** are counted from different evidence. METIS assumes they agree: each message the simulator sends produces exactly one trace in the **target**'s session, in the same order. If a target emits no trace, or several, for a message, the two counts differ. Simulation limits and progress use simulated turns; grading uses recorded turns. An **Interview turn** counts a third thing: the user's answers in the wizard's Interview, which involve no target.

Note: Artefact references in **traces** and **sessions** identify where the artefacts can be retrieved. They do not contain the artefacts themselves.

## Grader Types

A **grader** is one of two kinds:

- **Code-based grader** — a program checks the **trace** against the **criterion**. Best when the criterion is exact and measurable.
  - slide count equals the requested number
  - font size at least the minimum
  - response is valid JSON
- **Model-based grader** — a model judges the **trace** against the **criterion**. Best when the criterion needs judgement.
  - output tone
  - instruction following
  - summary faithful to the source

These two kinds group the **grader type** values. Each grader declares the values that it
supports (see `GraderType`, and the [grader guide](docs/guide/library/graders.md)):

| Kind | Grader type values |
|---|---|
| Code-based | `deterministic`, `statistical_metric` |
| Model-based | `llm`, `decision_model`, `learned_discriminative_model`, `embedding_similarity` |

A `hybrid` grader uses both kinds. `human` grading is out of scope in v1, because it needs a
live human-review workflow.

## Login

| Term | Definition |
|------|------------|
| User account | One person who can log in to a METIS server. It has a username and a password. |
| Login session | The time from a login to a logout, or to the end of its lifetime. The browser holds a cookie for it. Note: not to be mistaken for the **session** of a **trial** (see [Scope](#scope)). |
