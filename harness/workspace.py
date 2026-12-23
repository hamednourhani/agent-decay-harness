from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


_DEFAULT_GITIGNORE = "__pycache__/\n*.pyc\n*.pyo\n.pytest_cache/\n"
_EXPORT_IGNORE_PATTERNS = (".git", "__pycache__", ".pytest_cache", "*.pyc", "*.pyo")


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


def materialize_workspace(
    workspace_dir: Path,
    branch_name: str = "main",
    fork_from: Path | None = None,
) -> Path:
    """Create, fork (standalone clone without shared refs), or reuse an isolated git repository."""
    workspace_dir = workspace_dir.resolve()
    git_dir = workspace_dir / ".git"
    if git_dir.exists():
        return workspace_dir

    if fork_from is not None:
        src = fork_from.resolve()
        if not src.exists():
            raise FileNotFoundError(f"fork_from directory does not exist: {fork_from}")
        if not (src / ".git").exists():
            raise ValueError(f"fork_from directory is not a git repository: {fork_from}")
        if workspace_dir.exists():
            if any(workspace_dir.iterdir()):
                raise ValueError(
                    f"Cannot fork into non-empty workspace without .git: {workspace_dir}"
                )
            workspace_dir.rmdir()
        workspace_dir.parent.mkdir(parents=True, exist_ok=True)
        _run_git(workspace_dir.parent, "clone", "--no-hardlinks", str(src), str(workspace_dir))
        _run_git(workspace_dir, "remote", "remove", "origin")
        _run_git(workspace_dir, "checkout", "-B", branch_name)
        _run_git(workspace_dir, "config", "user.name", "Experiment Harness")
        _run_git(workspace_dir, "config", "user.email", "harness@local")
        return workspace_dir

    workspace_dir.mkdir(parents=True, exist_ok=True)
    _run_git(workspace_dir, "init", "-b", branch_name)
    _run_git(workspace_dir, "config", "user.name", "Experiment Harness")
    _run_git(workspace_dir, "config", "user.email", "harness@local")
    (workspace_dir / ".gitignore").write_text(_DEFAULT_GITIGNORE, encoding="utf-8")
    _run_git(workspace_dir, "add", ".gitignore")
    _run_git(workspace_dir, "commit", "-m", "chore: seed")

    return workspace_dir


def export_code_snapshot(workspace_dir: Path, dest_dir: Path) -> Path:
    """Mirror workspace files into dest_dir without .git or bytecode artifacts."""
    src = workspace_dir.resolve()
    if not src.exists():
        raise FileNotFoundError(f"workspace_dir does not exist: {workspace_dir}")
    dest = dest_dir.resolve()
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src,
        dest,
        symlinks=True,
        ignore=shutil.ignore_patterns(*_EXPORT_IGNORE_PATTERNS),
    )
    return dest
