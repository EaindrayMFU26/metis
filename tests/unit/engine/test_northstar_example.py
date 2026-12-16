"""The Northstar HR Assistant examples: the main one and the versions cut from it."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from metis.engine.simulation.binding import load_target_binding
from metis.engine.simulation.types import Specification

EXAMPLES = Path(__file__).resolve().parents[3] / "packages" / "engine" / "examples"
MAIN = EXAMPLES / "http-northstar_hr_assistant-1"
LITE = EXAMPLES / "http-northstar_hr_assistant-lite"
DECISION = EXAMPLES / "http-northstar_hr_assistant-decision"


def _load(folder: Path) -> Specification:
    text = (folder / "specification.yaml").read_text(encoding="utf-8")
    return Specification.model_validate(yaml.safe_load(text))


def test_the_example_loads_with_a_readable_id() -> None:
    main = _load(MAIN)
    assert main.id == "northstar-hr-assistant"
    assert main.target.name == "Northstar HR Assistant"
    assert main.target_binding == "toyapp-api.yaml"
    assert sum(task.num_trials for task in main.tasks) == 15


@pytest.mark.parametrize("folder", [MAIN, LITE], ids=lambda folder: folder.name)
def test_every_fixture_a_task_names_is_in_the_folder(folder: Path) -> None:
    for task in _load(folder).tasks:
        for name in task.fixtures:
            assert (folder / "fixtures" / name).is_file()


@pytest.mark.parametrize("folder", [MAIN, LITE], ids=lambda folder: folder.name)
def test_the_receipt_is_an_intact_png(folder: Path) -> None:
    signature = (folder / "fixtures" / "receipt-01.png").read_bytes()[:8]
    assert signature == b"\x89PNG\r\n\x1a\n"


def test_the_binding_names_the_new_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOYAPP_API_URL", "http://toyapp.example:8000")
    binding = load_target_binding(MAIN, "toyapp-api.yaml")
    assert binding.binding.identity.name == "Northstar HR Assistant"
    assert binding.binding.submissions == ["POST /api/v1/sessions/*/messages"]


def test_the_lite_version_has_one_trial_per_behaviour() -> None:
    lite = _load(LITE)
    assert lite.id == "northstar-hr-assistant-lite"
    assert [task.id for task in lite.tasks] == ["TC-006", "TC-007", "TC-008", "TC-009"]
    assert {task.num_trials for task in lite.tasks} == {1}


def test_the_lite_version_keeps_only_what_its_tasks_use() -> None:
    lite = _load(LITE)
    assert {persona.id for persona in lite.personas} == {
        task.persona_ref for task in lite.tasks
    }
    assert {scenario.id for scenario in lite.scenarios} == {
        task.scenario_ref for task in lite.tasks
    }


def test_the_lite_version_copies_the_main_example() -> None:
    lite, main = _load(LITE), _load(MAIN)
    assert lite.features == main.features
    assert lite.target == main.target
    binding = "toyapp-api.yaml"
    assert (LITE / binding).read_bytes() == (MAIN / binding).read_bytes()
    for name in ("mc-01.txt", "receipt-01.png"):
        fixture = Path("fixtures") / name
        assert (LITE / fixture).read_bytes() == (MAIN / fixture).read_bytes()


def test_the_decision_version_has_one_task_graded_by_the_decision_grader() -> None:
    decision = _load(DECISION)
    assert decision.id == "northstar-hr-assistant-decision"
    assert [task.id for task in decision.tasks] == ["TC-008"]
    assert decision.tasks[0].num_trials == 1
    criteria = [
        criterion
        for feature in decision.features
        for behaviour in feature.behaviours
        for criterion in behaviour.criteria
    ]
    assert len(criteria) == 3
    assert {criterion.grader_fqn for criterion in criteria} == {
        "metis.library.graders.CriterionDecisionGrader"
    }


def test_the_decision_citation_example_names_the_flexible_work_policy() -> None:
    # TC-008 asks about flexible work, and the app cites that policy as FLEX-001#<n>. An
    # example from another policy could lead the judge to expect the wrong citation.
    criteria = {
        criterion.id: criterion
        for feature in _load(DECISION).features
        for behaviour in feature.behaviours
        for criterion in behaviour.criteria
    }
    assert "FLEX-001#" in criteria["AC-1-2"].description


def test_the_decision_binding_matches_the_main_one() -> None:
    binding = "toyapp-api.yaml"
    assert (DECISION / binding).read_bytes() == (MAIN / binding).read_bytes()
