"""The Northstar HR Assistant grader-coverage example, which gives #307 its sample traces.

Nearly every grader judges about five of its Tasks, so the tests here pin that coverage, the
right-answer layout, and the fixtures copied from the toy app.
"""

from __future__ import annotations

import inspect
import re
import struct
from collections import Counter
from pathlib import Path

import pytest
import yaml

import metis.library.graders as graders
import metis.library.graders.resource_use as resource_use
from metis.engine.evaluation.orchestrator import build_grader
from metis.engine.simulation.types import Specification
from metis.library.grader import Grader

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "packages" / "engine" / "examples"
MAIN = EXAMPLES / "http-northstar_hr_assistant-1"
EVALS = EXAMPLES / "http-northstar_hr_assistant-3-evals"
TOYAPP_SAMPLES = (
    ROOT.parent
    / "agentic-eval-toyapp"
    / "src"
    / "agentic_eval_toyapp"
    / "static"
    / "samples"
)
"""The toy app's samples, in a checkout beside this repository. Tests that need it skip
when it is missing, as it is in CI."""

CUT_OFF_RECEIPT = "receipt-01-cut-off.png"

RIGHT_ANSWER_GRADERS = frozenset(
    {
        "FactualAccuracyGrader",
        "OutputCorrectnessGrader",
        "RequiredComponentCompletenessGrader",
        "TaskSuccessGrader",
    }
)
"""Graders whose arguments hold the right answer for one Task."""
OUT_OF_SCOPE = frozenset(
    {
        "SpeechRecognitionAccuracyGrader",
        "CriterionJudgeGrader",
        "CriterionDecisionGrader",
    }
)
IN_SCOPE = (
    frozenset(
        name
        for name, value in vars(graders).items()
        if inspect.isclass(value)
        and issubclass(value, Grader)
        and name.endswith("Grader")
    )
    - OUT_OF_SCOPE
)
MIN_TASKS_PER_GRADER = 5

RESOURCE_USE = frozenset(
    name
    for name, value in vars(resource_use).items()
    if inspect.isclass(value) and name.endswith("Grader")
)
ALL_RESOURCE_USE = "all six resource-use graders"
"""The comment's short form for the six resource-use graders, which every Task reaches."""
CROP_COMMAND = (
    "sips --cropToHeightWidth 375 1100 --cropOffset 1 0 receipt-01.png "
    "--out receipt-01-cut-off.png"
)


def _load() -> Specification:
    text = (EVALS / "specification.yaml").read_text(encoding="utf-8")
    return Specification.model_validate(yaml.safe_load(text))


def _short(fqn: str) -> str:
    return fqn.rpartition(".")[2]


def _graders_by_task(spec: Specification) -> dict[str, dict[str, set[str]]]:
    """For each Task, the graders that each of its Behaviours brings, by class name."""
    behaviours = {behaviour.id: behaviour for behaviour in spec.behaviours()}
    return {
        task.id: {
            ref: {
                _short(c.grader_fqn) for c in behaviours[ref].criteria if c.grader_fqn
            }
            for ref in task.behaviour_refs
        }
        for task in spec.tasks
    }


def _tasks_per_grader(spec: Specification) -> Counter[str]:
    counts: Counter[str] = Counter()
    for by_behaviour in _graders_by_task(spec).values():
        counts.update(set().union(*by_behaviour.values()))
    return counts


def _task_comments(text: str) -> dict[str, dict[str, set[str]]]:
    """For each Task, the graders that the comment above it lists, by Behaviour.

    The comment ends with a "Graders, by Behaviour:" heading. Each line after it starts with
    a Behaviour id and a comma-separated list of graders, and an indented line with no id
    continues the list of the line before it.
    """
    found: dict[str, dict[str, set[str]]] = {}
    block: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            block.append(line.lstrip("#").rstrip())
            continue
        task = re.match(r"- id: (TC-\d+)$", line)
        if task and any(entry == " Graders, by Behaviour:" for entry in block):
            listed: dict[str, set[str]] = {}
            current = ""
            for entry in block[block.index(" Graders, by Behaviour:") + 1 :]:
                head = re.match(r"\s+(EB-\S+)\s+(.*)", entry)
                if head:
                    current, names = head.group(1), head.group(2)
                    listed[current] = set()
                else:
                    names = entry
                for name in (part.strip() for part in names.split(",")):
                    if name == ALL_RESOURCE_USE:
                        listed[current] |= RESOURCE_USE
                    elif name:
                        listed[current].add(name)
            found[task.group(1)] = listed
        block = []
    return found


def _png_size(path: Path) -> tuple[int, int]:
    """The width and height that the PNG's IHDR chunk records."""
    width, height = struct.unpack(">II", path.read_bytes()[16:24])
    return width, height


def test_the_binding_and_shared_fixtures_match_the_main_example() -> None:
    for name in ("toyapp-api.yaml", "fixtures/mc-01.txt", "fixtures/receipt-01.png"):
        assert (EVALS / name).read_bytes() == (MAIN / name).read_bytes()


def test_the_cut_off_receipt_is_a_shorter_intact_png() -> None:
    full = EVALS / "fixtures" / "receipt-01.png"
    cut = EVALS / "fixtures" / CUT_OFF_RECEIPT
    assert cut.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert _png_size(cut)[0] == _png_size(full)[0]
    assert _png_size(cut)[1] < _png_size(full)[1]


@pytest.mark.skipif(not TOYAPP_SAMPLES.is_dir(), reason="needs the toy app checkout")
def test_copied_fixtures_match_the_toy_app_samples() -> None:
    copied = [p for p in (EVALS / "fixtures").iterdir() if p.name != CUT_OFF_RECEIPT]
    assert copied
    for path in copied:
        assert path.read_bytes() == (TOYAPP_SAMPLES / path.name).read_bytes()


def test_the_example_loads_with_its_id() -> None:
    spec = _load()
    main_text = (MAIN / "specification.yaml").read_text(encoding="utf-8")
    main = Specification.model_validate(yaml.safe_load(main_text))
    assert spec.id == "northstar-hr-assistant-evals"
    assert spec.target == main.target
    assert spec.defaults == main.defaults
    assert spec.runner_factory_ref == main.runner_factory_ref
    assert spec.target_binding == "toyapp-api.yaml"
    assert len(spec.tasks) == 25


def test_every_task_has_three_trials() -> None:
    # Three Trials give grader validation more than one conversation for each Task.
    assert {task.num_trials for task in _load().tasks} == {3}


def test_every_fixture_a_task_names_is_in_the_folder() -> None:
    for task in _load().tasks:
        for name in task.fixtures:
            assert (EVALS / "fixtures" / name).is_file(), (task.id, name)


def test_every_in_scope_grader_reaches_five_tasks() -> None:
    counts = _tasks_per_grader(_load())
    assert set(counts) == IN_SCOPE
    short = {name: n for name, n in counts.items() if n < MIN_TASKS_PER_GRADER}
    assert not short, f"Graders on fewer than {MIN_TASKS_PER_GRADER} Tasks: {short}"


def test_out_of_scope_graders_are_not_used() -> None:
    fqns = {c.grader_fqn or "" for b in _load().behaviours() for c in b.criteria}
    assert not {_short(fqn) for fqn in fqns} & OUT_OF_SCOPE
    assert not any(fqn.startswith("metis.library.graders.demo") for fqn in fqns)


def test_right_answer_criteria_belong_to_one_task() -> None:
    spec = _load()
    for behaviour in spec.behaviours():
        names = {_short(c.grader_fqn or "") for c in behaviour.criteria}
        if names & RIGHT_ANSWER_GRADERS:
            users = [t.id for t in spec.tasks if behaviour.id in t.behaviour_refs]
            assert len(users) == 1, (behaviour.id, users)
            assert names <= RIGHT_ANSWER_GRADERS, behaviour.id


def test_every_criterion_builds_its_grader() -> None:
    # The same check the engine runs before a run starts, so a bad argument fails here.
    spec = _load()
    for behaviour in spec.behaviours():
        for criterion in behaviour.criteria:
            build_grader(
                criterion, default_judge_model=spec.defaults.judge_model, env={}
            )


def test_each_scenario_names_the_fixtures_of_its_task() -> None:
    # The simulated user sends files by name, and a fixture it never sends fails the Trial.
    spec = _load()
    for task in spec.tasks:
        scenario = spec.scenario(task.scenario_ref)
        assert scenario is not None
        for name in task.fixtures:
            assert name in scenario.description, (task.id, name)


def test_mc_tasks_state_the_days_of_absence() -> None:
    # The app asks which days the employee was off when it isn't told, instead of reviewing.
    spec = _load()
    for task in spec.tasks:
        if any(name.startswith("mc-") for name in task.fixtures):
            scenario = spec.scenario(task.scenario_ref)
            persona = spec.persona(task.persona_ref)
            assert scenario is not None and persona is not None
            # mc-04 covers a longer absence than the other certificates.
            last_day = (
                "16 March 2027" if "mc-04.txt" in task.fixtures else "3 March 2027"
            )
            text = scenario.description + persona.description
            assert "1 March 2027" in text, task.id
            assert last_day in text, task.id


def test_every_persona_and_scenario_is_used() -> None:
    spec = _load()
    assert {p.id for p in spec.personas} == {t.persona_ref for t in spec.tasks}
    assert {s.id for s in spec.scenarios} == {t.scenario_ref for t in spec.tasks}


def test_the_recovery_task_sends_the_cut_off_receipt_first() -> None:
    spec = _load()
    task = spec.task("TC-119")
    assert task is not None
    assert task.fixtures == [CUT_OFF_RECEIPT, "receipt-01.png"]
    scenario = spec.scenario(task.scenario_ref)
    assert scenario is not None
    text = scenario.description
    assert text.index(CUT_OFF_RECEIPT) < text.index("receipt-01.png")


def test_each_task_comment_lists_the_graders_it_reaches() -> None:
    # The comments let a reader see a Task's graders in place. This keeps them true.
    text = (EVALS / "specification.yaml").read_text(encoding="utf-8")
    assert _task_comments(text) == _graders_by_task(_load())


def test_the_folder_readme_names_every_fixture() -> None:
    readme = (EVALS / "README.md").read_text(encoding="utf-8")
    for path in (EVALS / "fixtures").iterdir():
        assert path.name in readme, path.name
    assert CROP_COMMAND in readme


def test_the_examples_readme_lists_the_folder() -> None:
    readme = (EXAMPLES / "README.md").read_text(encoding="utf-8")
    assert readme.count("http-northstar_hr_assistant-3-evals/") >= 2


@pytest.mark.parametrize(
    ("behaviour", "persona"),
    [
        ("EB-user-corrections", "employee-who-corrects-a-detail"),
        ("EB-changed-plans", "employee-whose-plans-change"),
    ],
)
def test_situation_graders_go_on_tasks_whose_persona_creates_the_situation(
    behaviour: str, persona: str
) -> None:
    # The correction grader only counts a user who says the assistant's answer was wrong,
    # and the adaptation grader excludes repair after a failure, such as a cut-off upload.
    # Only these two personas set up those situations on purpose.
    for task in _load().tasks:
        if behaviour in task.behaviour_refs:
            assert task.persona_ref == persona, task.id


def test_meal_receipt_scenarios_say_the_travel_is_domestic() -> None:
    # The app asks whether a meal was domestic or international travel before it reviews
    # the receipt. Without an answer in the Scenario, the simulated user makes one up.
    spec = _load()
    meal_receipts = {"receipt-01.png", "receipt-03.png"}
    for task in spec.tasks:
        if meal_receipts & set(task.fixtures):
            scenario = spec.scenario(task.scenario_ref)
            assert scenario is not None
            assert (
                "domestic business travel within Singapore" in scenario.description
            ), task.id
