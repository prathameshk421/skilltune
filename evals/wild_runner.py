"""Batch runner and comparative scorecard generator for wild-skill A/B evaluations."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evals.wild_rubrics import grade_wild_task1, grade_wild_task2, grade_wild_task3

_GRADERS = {
    "wild_t1": grade_wild_task1,
    "wild_t2": grade_wild_task2,
    "wild_t3": grade_wild_task3,
}


def collect_wild_results(outputs_dir: Path) -> dict:
    """Grade all ``<model>__<task>__<arm>.md`` files under ``outputs_dir``."""
    summary: dict[str, dict] = {"cells": {}, "by_arm": {}, "by_task": {}, "by_model": {}}
    if not outputs_dir.is_dir():
        return summary

    for path in sorted(outputs_dir.glob("*__*__*.md")):
        parts = path.stem.split("__", 2)
        if len(parts) != 3:
            continue
        model, task, arm = parts
        grader = _GRADERS.get(task)
        if grader is None:
            continue

        text = path.read_text(encoding="utf-8", errors="replace")
        passed, total, details = grader(text)
        pct = round(100.0 * passed / total, 1) if total else 0.0
        failed_checks = [k for k, ok in details.items() if not ok]
        cell_key = f"{model}__{task}__{arm}"
        summary["cells"][cell_key] = {
            "model": model,
            "task": task,
            "arm": arm,
            "passed": passed,
            "total": total,
            "pct": pct,
            "failed": failed_checks,
            "details": details,
        }

    cells = list(summary["cells"].values())
    for arm in sorted({c["arm"] for c in cells}):
        sub = [c for c in cells if c["arm"] == arm]
        summary["by_arm"][arm] = {
            "count": len(sub),
            "avg_pct": round(sum(c["pct"] for c in sub) / len(sub), 1),
            "passed_checks": sum(c["passed"] for c in sub),
            "total_checks": sum(c["total"] for c in sub),
        }

    for task in sorted({c["task"] for c in cells}):
        summary["by_task"][task] = {}
        for arm in sorted({c["arm"] for c in cells}):
            sub = [c for c in cells if c["task"] == task and c["arm"] == arm]
            if sub:
                summary["by_task"][task][arm] = {
                    "avg_pct": round(sum(c["pct"] for c in sub) / len(sub), 1),
                    "passed_checks": sum(c["passed"] for c in sub),
                    "total_checks": sum(c["total"] for c in sub),
                }

    for model in sorted({c["model"] for c in cells}):
        summary["by_model"][model] = {}
        for arm in sorted({c["arm"] for c in cells}):
            sub = [c for c in cells if c["model"] == model and c["arm"] == arm]
            if sub:
                summary["by_model"][model][arm] = {
                    "avg_pct": round(sum(c["pct"] for c in sub) / len(sub), 1),
                    "passed_checks": sum(c["passed"] for c in sub),
                    "total_checks": sum(c["total"] for c in sub),
                }

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Grade wild-skill A/B evaluation outputs.")
    parser.add_argument(
        "--outputs-dir",
        type=Path,
        default=Path(".eval_runs/wild_eval/outputs"),
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=Path(".eval_runs/wild_eval/results.json"),
    )
    args = parser.parse_args(argv)

    summary = collect_wild_results(args.outputs_dir)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print("| Model | Task | Arm | Score | % | Failed Checks |")
    print("| :--- | :--- | :--- | :---: | :---: | :--- |")
    for cell in summary["cells"].values():
        fails = ", ".join(cell["failed"]) or "none"
        print(
            f"| {cell['model']} | {cell['task']} | {cell['arm']} | "
            f"{cell['passed']}/{cell['total']} | {cell['pct']:.1f}% | {fails} |"
        )
    print("\nSummary by Arm:", json.dumps(summary["by_arm"], indent=2))
    print("Summary by Model:", json.dumps(summary["by_model"], indent=2))
    print("Summary by Task:", json.dumps(summary["by_task"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
