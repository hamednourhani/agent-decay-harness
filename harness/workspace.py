from __future__ import annotations

import subprocess
from pathlib import Path


_DEFAULT_GITIGNORE = "__pycache__/\n*.pyc\n*.pyo\n.pytest_cache/\n"


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


def materialize_workspace(workspace_dir: Path, branch_name: str = "main") -> Path:
    """Create or reuse a standalone isolated git repository for a single run."""
    workspace_dir = workspace_dir.resolve()
    workspace_dir.mkdir(parents=True, exist_ok=True)

    git_dir = workspace_dir / ".git"
    if not git_dir.exists():
        _run_git(workspace_dir, "init", "-b", branch_name)
        _run_git(workspace_dir, "config", "user.name", "Experiment Harness")
        _run_git(workspace_dir, "config", "user.email", "harness@local")
        (workspace_dir / ".gitignore").write_text(_DEFAULT_GITIGNORE, encoding="utf-8")
        _run_git(workspace_dir, "add", ".gitignore")
        _run_git(workspace_dir, "commit", "-m", "chore: seed")

    return workspace_dir
