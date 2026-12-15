# metis-core

See root [AGENTS.md](../../AGENTS.md) for monorepo-wide instructions.

## Package Purpose

Core data models and abstractions for the METIS suite. Zero workspace dependencies — only Pydantic v2, httpx, python-dotenv, and stdlib.

## Shared schemas

Core owns all new shared file contracts. Published
`*.schema.json` files belong in `packages/core/schemas/` and must be generated from
core models. Register new schemas in `scripts/generate_schema.py`. Run
`make -C packages/core generate-schema` and `make -C packages/core check-schema`.
Private runtime models and API models stay in their owning packages. See the
[schema guide](schemas/README.md).

## Trace normalisation

`trace_processing.py` is METIS's trace normaliser. Each framework records its steps in Langfuse
in its own shape, and this module reads them into one model that names no framework: `Turn`,
`GenerationObservation`, `ToolObservation`, `ChosenTool`, `Message` and `OfferedTool`. The
typed observations are METIS's reading of a Langfuse row, not Langfuse objects. Graders and
`metis-insights` read traces only through it. It also defines `Problem`, for data METIS could
not read, which is never the target's fault, and `TargetError`, for an error the target
reported, which is evidence to grade.

**Why normalisation matters.** A grader can only be as right as the evidence it is shown.
Each framework records the same conversation in its own shape. A reader that misses a shape
does not stop the run. The judge is handed a turn with markers in place of what was said,
and it still returns a pass or a fail, which looks like a verdict on the target.

For example, an app behind FastAPI has a root observation that records no input. Read from
the root alone, every user message and every reply is shown to the judge as
`[unreadable: missing: no value]`, and every turn is marked as the target returning no
reply. In one run, 923 of 923 turns across two apps had this shape. Criteria that need the
user's words failed most of the sessions the apps had got right, and no grade was recorded
as `errored`. Three things follow:

- *One reader means one fix.* A shape taught here reaches every grader and the report at
  once. A grader that read raw fields would need its own fix, and would drift from the rest.
- *What cannot be read is reported, never guessed.* It becomes a `Problem`. When a select
  function cannot read a piece, such as a turn's reply, the grade is `errored`. Inside a
  turn, the judge sees an `[unreadable: …]` marker in place of the text, and the grade
  still counts. So a marker is a last resort, and every shape that real targets use needs
  teaching here.
- *METIS targets any app.* Each new target can bring a new shape, so a second reader would
  cost more with every target.

Two rules keep it the only normaliser:

- *Only this module reads raw payloads.* No other code reads an observation's `input`,
  `output` or `metadata`. There are two exceptions. The Langfuse extractor in
  `metis-engine` reads the raw rows to build the `Observation` objects, and
  `SessionTraces` in `traces.py` saves those rows without reading them.
- *A new trace shape is taught in two places together.* Change the reader in this module
  and the "Supported payloads" table in `docs/trace-contract.md` in the same change.

The module docstring lists what a grader can read, and its "Shapes it smooths over" part
gives examples of framework shapes it reads into the same model.

## Package-Specific Notes

- Dependencies: Pydantic v2, httpx, structlog, Rich, python-dotenv (plus stdlib). Zero workspace dependencies.
- Public logging API: `from metis.core.logging import get_logger, configure_logging`
- Public console API: `from metis.core.console import console`

- `metis.core.profile` owns Target context, Features, Behaviours, and Criteria.
- `metis.core.experiment` owns Personas, Scenarios, Tasks, and execution settings.
- `metis.core.specification` owns `Specification`, the specification document. Its fields
  are flat, the same in Python, YAML, and API JSON.
  Keep draft construction separate from complete execution validation.
  `Specification` is the source of `schemas/specification.schema.json`, the one
  published schema for `specification.yaml`. After changing it or a model it contains, run
  `make -C packages/core generate-schema` and commit the result.
- `target_binding.py`: `TargetBinding`, the YAML file a user writes by hand to bind an app
  to the generic HTTP or browser runner (`transport`). Source of `schemas/target-binding.schema.json`. Core checks
  its shape only; the engine loads it and expands `${NAME}` references. Secrets appear
  only as environment-variable names; validate it with `TargetBinding.model_validate` directly
  and never log `ValidationError.errors()` unredacted, or a pasted secret can leak. Call
  patterns reject OpenAPI `{name}` parameters.
- `traces.py`: `Observation`, `Trace` and `GradingInput`, the read-only input of every grader
  run. Frozen, tuple collections. `Trace.root` is METIS's port of Langfuse's
  `isRootObservation = true` filter.
- `grading.py`: `GraderResult`/`GradingOutput` (what a grader returns: a score, never a
  pass/fail) and `RecordedResult` (the outcome after the orchestrator applies the threshold).
- `reporting.py`: `EvaluationResults` (`outputs/reports/results.json`), one `GraderRecord`
  per grader per session. It is version-guarded like `TrialRecord` and has no published
  schema file.
- `report.py`: `Report` (`outputs/reports/report.json`), the target evaluation report.
  metis-insights writes it and apps/api reads it. Version-guarded by `_REPORT_VERSION`, no
  published schema file.
- `model_settings.py`: the model and gateway of each LLM role (`ModelRole`, `ROLES`,
  `resolve_role`, `missing_settings`, `check_roles`) and the one `.env` search (`load_env`).
  Every command uses it. Keys and URLs come only from the environment; `RoleSettings` hides
  them from `repr`, and an error names variables, never values. See `docs/guide/models.md`.
- `trials.py`: `TrialRecord` (`outputs/trials/<trial>/record.json`) and the models it nests
  (`TrialConfig`, `TrialOutcome`, `TrialFailure`, `GraderRef`). The engine writes and resumes
  from it; the report reads it. Version-guarded by `_TRIAL_RECORD_VERSION`, no published
  schema file.
- `langfuse_links.py`: the link from a trial to its session in the target's Langfuse.
  `target_langfuse_project` reads only `LANGFUSE_*`, never `METIS_INTERNAL_LANGFUSE_*`, and
  returns `None` with a warning on any failure, so a lookup never fails a simulate run or a
  report build. The engine saves the URL in `TrialRecord.target_session_langfuse_url`;
  metis-insights falls back to one lookup per build for older records.
- `phase_events.py`: `PhaseEvent` (one line of `logs/events.jsonl`: `seq`, `at`, `phase`,
  `trial` and `status`, plus the extra fields that `_SHAPES` gives each status) and
  `PhaseEventLog`, the one writer. It numbers lines with `seq`, continues from the last line
  of the file, and writes one flushed line per event under a lock. Source of
  `schemas/phase-event.schema.json`, versioned by `_PHASE_EVENT_VERSION`. Keep events small:
  IDs, counts, statuses and `short_reason` text, never a key, a prompt or a model reply.
