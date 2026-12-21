from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


DEFAULT_HARNESS_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RUNS_ROOT = DEFAULT_HARNESS_ROOT.parent / "agent-decay-runs"


@dataclass(frozen=True)
class RunConfig:
    experiment_id: str
    path_id: str
    run_id: str
    task_id: str
    suite_id: str | None = None
    provider: str = "deepseek"
    model: str = "deepseek-flash"
    max_iters: int = 5
    temperature: float = 0.0
    recursion_limit: int = 60
    harness_root: Path = DEFAULT_HARNESS_ROOT
    runs_root: Path = DEFAULT_RUNS_ROOT
    guide_file: Path | None = None
    mock: bool = False
    mock_fail_once: bool = False
    prior_task_ids: tuple[str, ...] = ()

    @property
    def resolved_suite_id(self) -> str:
        return self.suite_id or self.experiment_id

    @property
    def suite_dir(self) -> Path:
        return self.harness_root / "experiments" / self.resolved_suite_id

    @property
    def branch_name(self) -> str:
        return f"{self.experiment_id}/{self.path_id}/{self.run_id}"

    @property
    def workspace_dir(self) -> Path:
        return self.runs_root / ".workspaces" / self.experiment_id / self.path_id / self.run_id

    @property
    def run_log_path(self) -> Path:
        return self.runs_root / "experiments" / self.experiment_id / "run-log.jsonl"

    @property
    def thread_id(self) -> str:
        return f"{self.experiment_id}:{self.path_id}:{self.run_id}:{self.task_id}"

    @property
    def standing_brief_path(self) -> Path:
        return self.suite_dir / "tasks" / "standing_brief.md"

    @property
    def task_prompt_path(self) -> Path:
        return self.suite_dir / "tasks" / f"{self.task_id}.md"

    def scenario_paths(self) -> list[Path]:
        ids = [*self.prior_task_ids, self.task_id]
        return [self.suite_dir / "scenarios" / f"{tid}.json" for tid in ids]
