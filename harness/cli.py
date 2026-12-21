from __future__ import annotations

import argparse
import json
from pathlib import Path

from .agent import run_task
from .config import DEFAULT_RUNS_ROOT, RunConfig


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run blind sequential tasks inside an isolated B2B Retail workspace."
    )
    parser.add_argument("--experiment", required=True, help="Experiment ID (e.g. exp01-b2b-py)")
    parser.add_argument("--suite", default=None, help="Task/scenario suite ID (defaults to --experiment)")
    parser.add_argument("--path", required=True, help="Path ID (e.g. path-a, path-b)")
    parser.add_argument("--run", required=True, help="Run ID (e.g. run-01)")
    parser.add_argument("--task", required=True, help="Task ID or comma-separated list (e.g. task_01)")
    parser.add_argument(
        "--provider",
        choices=["deepseek", "google", "openrouter"],
        default="deepseek",
        help="LLM provider (default: deepseek)",
    )
    parser.add_argument("--model", default="deepseek-flash", help="Model ID for the selected provider")
    parser.add_argument("--max-iters", type=int, default=5, help="Max fix-and-verify iterations per task")
    parser.add_argument("--guide", type=Path, default=None, help="Optional architecture guide file (Path A)")
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    parser.add_argument("--mock", action="store_true", help="Run offline mock implementation (for harness testing)")
    args = parser.parse_args()

    tasks = [t.strip() for t in args.task.split(",") if t.strip()]
    completed: list[str] = []
    for task_id in tasks:
        cfg = RunConfig(
            experiment_id=args.experiment,
            suite_id=args.suite,
            path_id=args.path,
            run_id=args.run,
            task_id=task_id,
            provider=args.provider,
            model=args.model,
            max_iters=args.max_iters,
            runs_root=args.runs_root,
            guide_file=args.guide,
            mock=args.mock,
            prior_task_ids=tuple(completed),
        )
        record = run_task(cfg)
        print(json.dumps(record, indent=2))
        if not record["functional"]["passed"]:
            break
        completed.append(task_id)


if __name__ == "__main__":
    main()
