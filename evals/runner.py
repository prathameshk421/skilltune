"""Batch runner and comparative scorecard generator for A/B skill evaluations."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evals.rubrics import grade_task1, grade_task2


def collect_results(outputs_dir: Path) -> dict:
    """Grade all ``<model>__<task>__<arm>.md`` files under ``outputs_dir``."""
    summary: dict[str, dict] = {"cells": {}, "by_arm": {}, "by_task": {}}
    if not outputs_dir.is_dir():
        return summary

    files = sorted(outputs_dir.glob("*__*__*.md"))
    for path in files:
        stem = path.stem
        if stem.endswith("_outreach"):
            continue
        parts = stem.split("__", 2)
        if len(parts) != 3:
            continue
        model, task, arm = parts
        text = path.read_text(encoding="utf-8", errors="replace")

        if task == "task1":
            outreach_path = outputs_dir / f"{model}__task1__{arm}_outreach.md"
            outreach_text = (
                outreach_path.read_text(encoding="utf-8", errors="replace")
                if outreach_path.is_file()
                else None
            )
            passed, total, details = grade_task1(text, outreach_text=outreach_text)
        elif task == "task2":
            passed, total, details = grade_task2(text)
        else:
            continue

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

    # Aggregate averages by arm and task+arm
    for arm in sorted({c["arm"] for c in summary["cells"].values()}):
        arm_cells = [c for c in summary["cells"].values() if c["arm"] == arm]
        avg_pct = round(sum(c["pct"] for c in arm_cells) / len(arm_cells), 1)
        summary["by_arm"][arm] = {
            "count": len(arm_cells),
            "avg_pct": avg_pct,
            "passed_checks": sum(c["passed"] for c in arm_cells),
            "total_checks": sum(c["total"] for c in arm_cells),
        }

    for task in sorted({c["task"] for c in summary["cells"].values()}):
        summary["by_task"][task] = {}
        for arm in sorted({c["arm"] for c in summary["cells"].values()}):
            sub = [c for c in summary["cells"].values() if c["task"] == task and c["arm"] == arm]
            if sub:
                summary["by_task"][task][arm] = {
                    "avg_pct": round(sum(c["pct"] for c in sub) / len(sub), 1),
                    "passed_checks": sum(c["passed"] for c in sub),
                    "total_checks": sum(c["total"] for c in sub),
                }

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Grade skilltune A/B evaluation outputs.")
    parser.add_argument(
        "--outputs-dir",
        type=Path,
        default=Path(".eval_runs/outputs"),
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=Path(".eval_runs/results.json"),
    )
    args = parser.parse_args(argv)

    summary = collect_results(args.outputs_dir)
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
    print("Summary by Task:", json.dumps(summary["by_task"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
