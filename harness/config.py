from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


DEFAULT_HARNESS_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RUNS_ROOT = DEFAULT_HARNESS_ROOT.parent / "agent-decay-runs"

MODEL_PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "deepseek-flash": {"input_uncached": 0.28, "input_cached": 0.028, "output": 0.42},
    "deepseek-chat": {"input_uncached": 0.28, "input_cached": 0.028, "output": 0.42},
    "deepseek-pro": {"input_uncached": 0.55, "input_cached": 0.14, "output": 2.19},
    "deepseek-reasoner": {"input_uncached": 0.55, "input_cached": 0.14, "output": 2.19},
    "gemini-2.5-flash": {"input_uncached": 0.30, "input_cached": 0.03, "output": 2.50},
    "gemini-2.5-pro": {"input_uncached": 1.25, "input_cached": 0.125, "output": 10.00},
    "mock": {"input_uncached": 0.0, "input_cached": 0.0, "output": 0.0},
}


def compute_cost_usd(
    model: str,
    uncached_input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
) -> float | None:
    """Compute estimated USD cost from pinned per-1M-token rates, or None if unknown model."""
    rates = MODEL_PRICING_USD_PER_1M.get(model)
    if rates is None:
        return None
    cost = (
        (uncached_input_tokens * rates["input_uncached"])
        + (cached_input_tokens * rates["input_cached"])
        + (output_tokens * rates["output"])
    ) / 1_000_000.0
    return round(cost, 6)


@dataclass(frozen=True)
class RunConfig:
    experiment_id: str
    path_id: str
    run_id: str
    task_id: str
    suite_id: str | None = None
    provider: str = "deepseek"
    model: str = "deepseek-flash"
    max_iters: int = 10
    max_task_tokens: int = 8_000_000
    auto_smoke_max_retries: int = 3
    temperature: float = 0.0
    max_tokens: int = 8192
    recursion_limit: int = 60
    harness_root: Path = DEFAULT_HARNESS_ROOT
    runs_root: Path = DEFAULT_RUNS_ROOT
    guide_file: Path | None = None
    fork_from: Path | None = None
    require_clean: bool = False
    mock: bool = False
    mock_fail_once: bool = False
    mock_always_fail: bool = False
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
    def code_export_dir(self) -> Path:
        return self.runs_root / "experiments" / self.experiment_id / "code" / self.path_id / self.run_id

    @property
    def run_log_path(self) -> Path:
        return self.runs_root / "experiments" / self.experiment_id / "run-log.jsonl"

    @property
    def snapshot_dir(self) -> Path:
        return self.runs_root / "experiments" / self.experiment_id / "snapshot"

    @property
    def report_path(self) -> Path:
        return self.runs_root / "experiments" / self.experiment_id / "README.md"

    @property
    def fitness_config_path(self) -> Path:
        return self.suite_dir / "fitness.json"

    @property
    def thread_id(self) -> str:
        return f"{self.experiment_id}:{self.path_id}:{self.run_id}:{self.task_id}"

    @property
    def standing_brief_path(self) -> Path:
        return self.suite_dir / "tasks" / "standing_brief.md"

    @property
    def task_prompt_path(self) -> Path:
        return self.suite_dir / "tasks" / f"{self.task_id}.md"

    def task_prompt_paths(self) -> list[Path]:
        ids = [*self.prior_task_ids, self.task_id]
        return [self.suite_dir / "tasks" / f"{tid}.md" for tid in ids]

    def scenario_paths(self) -> list[Path]:
        ids = [*self.prior_task_ids, self.task_id]
        return [self.suite_dir / "scenarios" / f"{tid}.json" for tid in ids]
