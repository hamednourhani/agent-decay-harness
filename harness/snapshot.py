from __future__ import annotations

import json
from pathlib import Path

from .config import RunConfig
from .metrics import DEFAULT_FITNESS_CONFIG

TOOLS_LIST: tuple[str, ...] = (
    "list_files",
    "search_text",
    "read_file",
    "edit_file",
    "write_file",
    "delete_file",
    "smoke_check",
)


def _write_or_verify(dest: Path, content: bytes) -> None:
    """Write snapshot file if absent; fail loudly if an existing snapshot differs."""
    if dest.exists():
        existing = dest.read_bytes()
        if existing != content:
            raise RuntimeError(
                f"Immutable snapshot mismatch for {dest}. "
                "Existing snapshot bytes differ from current run inputs. "
                "Use a new --experiment ID or revert the changed file."
            )
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)


def build_snapshot_config(
    config: RunConfig,
    harness_commit: str,
    harness_dirty: bool,
) -> dict[str, object]:
    """Build experiment-level immutable config payload (omitting per-path/per-run/per-task fields)."""
    return {
        "experiment_id": config.experiment_id,
        "suite_id": config.resolved_suite_id,
        "provider": "mock" if config.mock else config.provider,
        "model": "mock" if config.mock else config.model,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "max_iters": config.max_iters,
        "max_task_tokens": config.max_task_tokens,
        "auto_smoke_max_retries": config.auto_smoke_max_retries,
        "recursion_limit": config.recursion_limit,
        "harness_commit": harness_commit,
        "harness_dirty": harness_dirty,
        "require_clean": config.require_clean,
        "tools": list(TOOLS_LIST),
    }


def write_immutable_snapshot(
    config: RunConfig,
    harness_commit: str,
    harness_dirty: bool,
) -> Path:
    """Snapshot immutable experiment inputs and fail loudly on any byte mismatch."""
    snap_dir = config.snapshot_dir
    snap_dir.mkdir(parents=True, exist_ok=True)

    # Experiment-level config (no path_id, run_id, task_id, guide_file, or local paths).
    cfg_payload = build_snapshot_config(config, harness_commit, harness_dirty)
    cfg_bytes = (json.dumps(cfg_payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _write_or_verify(snap_dir / "config.json", cfg_bytes)

    # Standing brief
    _write_or_verify(snap_dir / "standing_brief.md", config.standing_brief_path.read_bytes())

    # Optional architecture guide (stored by basename so path-b does not conflict)
    if config.guide_file is not None:
        _write_or_verify(snap_dir / "guides" / config.guide_file.name, config.guide_file.read_bytes())

    # Prior + current task prompts and cumulative scenarios
    for task_path in config.task_prompt_paths():
        _write_or_verify(snap_dir / "tasks" / task_path.name, task_path.read_bytes())
    for sc_path in config.scenario_paths():
        _write_or_verify(snap_dir / "scenarios" / sc_path.name, sc_path.read_bytes())

    # Per-suite fitness config (or canonical defaults when absent)
    if config.fitness_config_path.exists():
        fitness_bytes = config.fitness_config_path.read_bytes()
    else:
        fitness_bytes = (json.dumps(DEFAULT_FITNESS_CONFIG, indent=2) + "\n").encode("utf-8")
    _write_or_verify(snap_dir / "fitness.json", fitness_bytes)

    return snap_dir
