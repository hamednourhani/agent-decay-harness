from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from .agent import run_task
from .config import DEFAULT_RUNS_ROOT, RunConfig


def _parse_task_list(raw: str | None) -> list[str]:
    """Parse comma-separated task IDs with optional range syntax (e.g. task_01..task_15)."""
    if not raw:
        return []
    result: list[str] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if ".." in token:
            start_s, end_s = token.split("..", 1)
            m1 = re.fullmatch(r"(.+?)(\d+)", start_s.strip())
            m2 = re.fullmatch(r"(.+?)(\d+)", end_s.strip())
            if not m1 or not m2 or m1.group(1) != m2.group(1):
                raise ValueError(f"Invalid task range syntax: {token!r}")
            prefix = m1.group(1)
            start_n, end_n = int(m1.group(2)), int(m2.group(2))
            width = max(len(m1.group(2)), len(m2.group(2)))
            if end_n < start_n:
                raise ValueError(f"Descending task range not supported: {token!r}")
            for i in range(start_n, end_n + 1):
                result.append(f"{prefix}{i:0{width}d}")
        else:
            result.append(token)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run blind sequential tasks inside an isolated B2B Retail workspace."
    )
    parser.add_argument("--experiment", required=True, help="Experiment ID (e.g. exp01-b2b-py)")
    parser.add_argument("--suite", default=None, help="Task/scenario suite ID (defaults to --experiment)")
    parser.add_argument("--path", required=True, help="Path ID (e.g. path-a, path-b)")
    parser.add_argument("--run", required=True, help="Run ID (e.g. run-01)")
    parser.add_argument("--task", required=True, help="Task ID or comma-separated/range list (e.g. task_01 or task_16..task_24)")
    parser.add_argument(
        "--prior-tasks",
        default=None,
        help="Optional prior completed task IDs (comma-separated or range, e.g. task_01..task_15) to keep cumulative gate active",
    )
    parser.add_argument(
        "--fork-from",
        type=Path,
        default=None,
        help="Optional existing workspace git repo to clone (standalone, no shared refs) as starting state",
    )
    parser.add_argument(
        "--provider",
        choices=["deepseek", "google", "openrouter"],
        default="deepseek",
        help="LLM provider (default: deepseek)",
    )
    parser.add_argument("--model", default="deepseek-flash", help="Model ID for the selected provider")
    parser.add_argument("--max-iters", type=int, default=10, help="Max fix-and-verify iterations per task")
    parser.add_argument(
        "--max-task-tokens",
        type=int,
        default=8_000_000,
        help="Max total tokens per task before stalling (0 disables)",
    )
    parser.add_argument(
        "--auto-smoke-retries",
        type=int,
        default=3,
        help="Max automatic pre-submit compile/boot check retries per iteration (0 disables)",
    )
    parser.add_argument("--guide", type=Path, default=None, help="Optional architecture guide file (Path A)")
    parser.add_argument(
        "--require-clean",
        action="store_true",
        help="Fail immediately if agent-decay-harness has uncommitted changes",
    )
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    parser.add_argument("--mock", action="store_true", help="Run offline mock implementation (for harness testing)")
    args = parser.parse_args()

    completed: list[str] = _parse_task_list(args.prior_tasks)
    tasks = _parse_task_list(args.task)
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
            max_task_tokens=args.max_task_tokens,
            auto_smoke_max_retries=args.auto_smoke_retries,
            runs_root=args.runs_root,
            guide_file=args.guide,
            fork_from=args.fork_from,
            require_clean=args.require_clean,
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
