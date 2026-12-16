# Examples

Each `http-northstar_hr_assistant-*` folder here is a ready-to-run experiment input for
`metis engine run`. Each one needs the toy app running, plus user-agent and runner-agent model
credentials. Evaluating a different system requires writing your own specification.
`browser-chat-1/` holds only a template binding, so it is not runnable on its own.

Folder names say how the example runs: `{http|browser}-{target}-{variant}`. The first part
is the generic runner for that transport, driven by a target binding file. `http` calls the
target's API (`HttpRunnerFactory`); `browser` drives its web page (`BrowserRunnerFactory`).
The target names the system under test, such as `northstar_hr_assistant` for the Northstar HR
Assistant, or `chat`. The variant tells apart different experiments with the same transport and
target. It is a number, or a short name when the name says more, such as `lite`.

| Folder | What it shows | Runner |
|---|---|---|
| [`http-northstar_hr_assistant-1/`](http-northstar_hr_assistant-1/specification.yaml) | The full experiment for the [agentic-eval toy app](https://github.com/govtech-responsibleai/agentic-eval-toyapp), the Northstar HR Assistant, designed in the Wizard's Interview. The app answers questions about Northstar policy, and reviews a medical certificate (MC) or an expense receipt against the policies. The experiment has four Behaviours across three Features (policy answers, MC review, and expense-receipt review), five Scenarios, three Personas, and five Tasks with three Trials each, for 15 Trials. Two Tasks upload a file: a synthetic MC, [`mc-01.txt`](http-northstar_hr_assistant-1/fixtures/mc-01.txt), and a receipt image, [`receipt-01.png`](http-northstar_hr_assistant-1/fixtures/receipt-01.png). The specification names `gpt-6-luna` as the judge and user-agent model. Its binding, [`toyapp-api.yaml`](http-northstar_hr_assistant-1/toyapp-api.yaml), has no auth and no advice. Start the app and set `TOYAPP_API_URL` (for example `http://127.0.0.1:8000`) first. | `HttpRunnerFactory` |
| [`http-northstar_hr_assistant-lite/`](http-northstar_hr_assistant-lite/specification.yaml) | A short version of `http-northstar_hr_assistant-1/` for the workshop. The wizard demo that each new user account gets is built from a run of it. It keeps one Task for each Behaviour, with one Trial each, for 4 Trials: the MC review, the expense-receipt review, the flexible-work policy question, and the unclear policy question. The two review Tasks upload a file, so run four Trials at a time. It keeps all three Features and four Behaviours of the full experiment, and drops the Task about a detail the policy passages do not resolve. Run it as `http-northstar_hr_assistant-1/`. | `HttpRunnerFactory` |
| [`http-northstar_hr_assistant-decision/`](http-northstar_hr_assistant-decision/specification.yaml) | The decision grader on the Northstar HR Assistant. It is a short version of `http-northstar_hr_assistant-1/`: one Task (the flexible-work policy question) and one Behaviour, whose three Criteria use `CriterionDecisionGrader` with TypeSafe Jev. Each result records the probability that the Criterion applies and the probability that the conversation satisfies it, and the report shows them as bars. Run it as `http-northstar_hr_assistant-1/`, and also set `JUDGE_BASE_URL=https://api.typesafe.ai/v1` and set `JUDGE_API_KEY` to the TypeSafe key. If you do not set `JUDGE_BASE_URL`, the judge uses `OPENAI_BASE_URL`, and a gateway that does not accept decision requests refuses them. For OpenAI Decisions, see [Use a decision grader](../../../docs/guide/library/graders.md#use-a-decision-grader). | `HttpRunnerFactory` |
| [`http-northstar_hr_assistant-3-evals/`](http-northstar_hr_assistant-3-evals/README.md) | The sample traces for grader validation (#307). It grows from `http-northstar_hr_assistant-1/`, with the same target, binding and models, into 25 Tasks with three Trials each, for 75 Trials. Every grader in `metis.library.graders` except three judges at least five of them, and the comment above each Task lists the graders it reaches. The Tasks cover policy questions, the review of each of the toy app's five sample MCs and five sample receipts, a cut-off receipt followed by the full one, corrections, changes of plan, an unclear question, and requests the app cannot carry out. Its [README](http-northstar_hr_assistant-3-evals/README.md) says where each fixture comes from. Run it as `http-northstar_hr_assistant-1/`. | `HttpRunnerFactory` |
| [`browser-chat-1/`](browser-chat-1/web-chat.yaml) | A template target binding for a chat app that has only a web page, for the generic browser runner. It has no specification or fixtures: the URL, secret names and sign-in steps in it are made up, so change them for your app. The runner has never met a live page. | `BrowserRunnerFactory` |

## Structure

```
examples/
├── browser-chat-1/
│   └── web-chat.yaml          # a template binding, with no specification
├── http-northstar_hr_assistant-1/
│   ├── specification.yaml
│   ├── toyapp-api.yaml        # the target binding, beside the specification
│   └── fixtures/              # mc-01.txt, receipt-01.png
├── http-northstar_hr_assistant-lite/
│   ├── specification.yaml     # 4 Trials, one per Behaviour; the wizard demo comes from it
│   ├── toyapp-api.yaml
│   └── fixtures/              # mc-01.txt, receipt-01.png
├── http-northstar_hr_assistant-decision/
│   ├── specification.yaml     # Criteria graded by CriterionDecisionGrader
│   └── toyapp-api.yaml
└── http-northstar_hr_assistant-3-evals/
    ├── README.md              # how Tasks reach graders, and where each fixture comes from
    ├── specification.yaml     # 75 Trials; nearly every grader judges at least five Tasks
    ├── toyapp-api.yaml
    └── fixtures/              # the toy app's ten samples and one cut-off receipt
```

## Running

From the repository root, with the toy app running and the model credentials set:

```bash
# Simulate, evaluate, and write results. The MC and receipt Tasks upload a file,
# so run four Trials at a time.
uv run metis engine run --input-dir packages/engine/examples/http-northstar_hr_assistant-lite/ -c 4

# Separate phases: simulate prints the evaluate command for the output it wrote.
# The --experiment-dir value is that output directory. Its real name holds the
# experiment id and the start time of the run.
uv run metis engine simulate --input-dir packages/engine/examples/http-northstar_hr_assistant-lite/ -c 4
uv run metis engine evaluate --experiment-dir evaluations/experiments/northstar-hr-assistant-lite-20261216-000201/

# The full experiment, with three Trials for each Task.
uv run metis engine run --input-dir packages/engine/examples/http-northstar_hr_assistant-1/ -c 4
```

`run` writes `outputs/reports/results.json` (holding one GraderRecord per grader per session)
under the new `evaluations/experiments/<specification id>-<timestamp>/` directory and prints the
`metis insights report` command that builds a report from it.

Simulation uses the live TUI in a terminal. Use `--no-tui` to turn it off. Evaluation uses a
normal progress bar, has no TUI option, and writes one complete `logs/evaluate.log` file in
the named output.

## Binding another API

`http-northstar_hr_assistant-1/` shows how an experiment uses a target binding. Its
specification names the generic HTTP runner and the binding file next to it:

```yaml
runner_factory_ref: metis.engine.simulation.runners.http.HttpRunnerFactory
target_binding: toyapp-api.yaml
```

The path is relative to the specification and must stay inside the experiment folder, so each
experiment keeps its own copy of the binding. The
[simulation README](../src/metis/engine/simulation/README.md) explains each field and how
to write a binding for your own app. The toy app is the only target the runner has been
tried on. The wizard demo comes from a run of `http-northstar_hr_assistant-lite/` against the
toy app.

See the [engine guide](../../../docs/guide/engine.md) for setup and runner details.
