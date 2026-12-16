"""Build the demo Target files of the API from an engine example and one finished Experiment.

Run it again after a new run of the example, or after the example changes:

    uv run python apps/api/scripts/build_demo_target.py \
        --example packages/engine/examples/http-northstar_hr_assistant-lite \
        --experiment evaluations/experiments/northstar-hr-assistant-lite-<timestamp>

The Experiment needs its report, so run `metis insights report` on it first. The script keeps
only the files that the web app reads. It keeps the saved traces of each session, and the
session ids and Langfuse session URLs of the run, so each trial links to its session in Langfuse.
The demo has the name of the example's Target with "[DEMO] " before it, in the Interview, in
the Specification of the Experiment, and in its report. The Experiment folder has the name of
the source folder with "demo-" before it, so the experiments table shows that it came with the
demo.
The Experiment can have more trials than the example plans. The script then keeps only the
planned trials, and it builds the report again from them, with the conversations of the
first report.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from metis.api.demo import DEMO_FILES, EXPERIMENTS, INTERVIEW, RECORD
from metis.api.store import FILES
from metis.core import execution_layout
from metis.core.report import Report
from metis.core.reporting import EvaluationResults
from metis.core.target_binding import TargetBinding
from metis.insights import build_report
from metis.insights._report_page import render_report_page
from metis.wizard import (
    ConnectionTransport,
    InterviewContext,
    InterviewState,
    Specification,
    TargetConnection,
)

EVENTS = execution_layout.LOGS / execution_layout.EVENTS_FILE


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _specification(example: Path) -> dict[str, Any]:
    document = _load(example / "specification.yaml")
    document["target"]["name"] = f"[DEMO] {document['target']['name']}"
    return document


def _interview(example: Path, document: dict[str, Any]) -> dict[str, Any]:
    binding = TargetBinding.model_validate(_load(example / document["target_binding"]))
    state = InterviewState(
        specification=Specification.model_validate(document),
        context=InterviewContext(
            connection=TargetConnection(
                transport=ConnectionTransport(binding.transport), binding=binding
            )
        ),
        behaviours_confirmed=True,
        confirmed=True,
    )
    return {
        "title": state.specification.target.name,
        "state": state.model_dump(mode="json"),
        "transcript": [],
    }


def _planned(specification: dict[str, Any]) -> set[tuple[str, int]]:
    return {
        (task["id"], index)
        for task in specification["tasks"]
        for index in range(1, task["num_trials"] + 1)
    }


def _experiment_files(
    specification: dict[str, Any], experiment: Path
) -> dict[PurePosixPath, str]:
    """The event log, the results, the report and the traces of the planned trials of
    ``experiment``."""
    planned = _planned(specification)
    results = EvaluationResults.load_file(experiment / execution_layout.RESULTS)
    results.records = [
        record
        for record in results.records
        if (record.task_id, record.trial_index) in planned
    ]
    first_report = json.loads(
        (experiment / execution_layout.REPORT_JSON).read_text(encoding="utf-8")
    )
    trials = [
        item
        for item in first_report["trials"]["items"]
        if (item["task_id"], item["trial_index"]) in planned
    ]
    report = build_report(
        specification, results, timestamp=first_report["date"], trial_outcomes=trials
    )

    kept = {item["id"] for item in trials}
    events = []
    for line in (experiment / EVENTS).read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["trial"] is not None and event["trial"] not in kept:
            continue
        event["seq"] = len(events) + 1
        if "total" in event:
            event["total"] = len(kept)
        events.append(json.dumps(event, separators=(",", ":")) + "\n")
    traces = {
        execution_layout.TRACES / name: (
            experiment / execution_layout.TRACES / name
        ).read_text(encoding="utf-8")
        for name in sorted(
            execution_layout.trace_file_name(item["session"]) for item in trials
        )
    }
    return {
        **traces,
        EVENTS: "".join(events),
        execution_layout.RESULTS: results.model_dump_json(indent=1) + "\n",
        execution_layout.REPORT_JSON: json.dumps(
            Report.model_validate(report).model_dump(by_alias=True),
            indent=1,
            default=str,
        )
        + "\n",
        execution_layout.REPORT_HTML: render_report_page(
            report, title=report["target"]
        ),
    }


def build(example: Path, experiment: Path, output: Path) -> None:
    specification = _specification(example)
    shutil.rmtree(output, ignore_errors=True)
    (output / INTERVIEW / FILES).mkdir(parents=True)
    (output / INTERVIEW / RECORD).write_text(
        json.dumps(_interview(example, specification), indent=1) + "\n",
        encoding="utf-8",
    )
    for fixture in sorted((example / "fixtures").iterdir()):
        shutil.copyfile(fixture, output / INTERVIEW / FILES / fixture.name)

    folder = output / EXPERIMENTS / f"demo-{experiment.name}"
    shutil.copytree(example, folder / execution_layout.SPECIFICATION_DIR)
    (folder / execution_layout.SPECIFICATION).write_text(
        yaml.safe_dump(specification, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    for relative, text in _experiment_files(specification, experiment).items():
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the demo Target files.")
    parser.add_argument("--example", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEMO_FILES)
    arguments = parser.parse_args()
    build(arguments.example, arguments.experiment, arguments.output)


if __name__ == "__main__":
    main()
