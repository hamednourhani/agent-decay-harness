from __future__ import annotations

import os
from pathlib import Path

from langchain_core.tools import tool


class PathJailError(ValueError):
    """Raised when a tool attempts to access a path outside the sandbox root."""


def _validate_and_resolve(root: Path, rel_path: str, *, allow_root: bool = False) -> Path:
    root_resolved = root.resolve()

    if not isinstance(rel_path, str):
        raise PathJailError("Path must be a string.")

    cleaned = rel_path.strip()
    if cleaned in ("", "."):
        if allow_root:
            return root_resolved
        raise PathJailError("Path must point to a file inside the workspace.")

    if "\x00" in cleaned:
        raise PathJailError("Null bytes are not allowed in paths.")

    raw = Path(cleaned)
    if raw.is_absolute() or cleaned.startswith(("/", "\\")):
        raise PathJailError(f"Absolute paths are forbidden: {rel_path}")

    for part in raw.parts:
        if part == ".git":
            raise PathJailError("Access to .git is forbidden.")
        if part == "..":
            raise PathJailError(f"Parent directory traversal is forbidden: {rel_path}")

    # Check lexical normalization before following symlinks
    candidate = root_resolved / raw
    resolved = candidate.resolve(strict=False)

    if not resolved.is_relative_to(root_resolved):
        raise PathJailError(f"Path escapes workspace root: {rel_path}")

    rel_after = resolved.relative_to(root_resolved)
    if any(part == ".git" for part in rel_after.parts):
        raise PathJailError("Access to .git is forbidden.")

    # Extra guard: if candidate exists as a symlink, verify its resolved target is inside root
    if candidate.is_symlink():
        link_target = candidate.resolve(strict=False)
        if not link_target.is_relative_to(root_resolved):
            raise PathJailError(f"Symlink escapes workspace root: {rel_path}")

    return resolved


def build_jailed_tools(workspace_root: Path) -> list:
    """Build path-jailed file tools bound strictly to workspace_root (no shell tool)."""
    root = workspace_root.resolve()

    @tool
    def list_files(subdir: str = ".") -> str:
        """List files inside the workspace (relative paths, excluding .git and __pycache__)."""
        try:
            target = _validate_and_resolve(root, subdir, allow_root=True)
        except PathJailError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return "ERROR: Directory does not exist."
        if not target.is_dir():
            return "ERROR: Path is not a directory."
        entries: list[str] = []
        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if d not in {".git", "__pycache__", ".pytest_cache"}
            )
            dp = Path(dirpath)
            for fname in sorted(filenames):
                full = dp / fname
                try:
                    resolved = full.resolve(strict=False)
                    if not resolved.is_relative_to(root):
                        continue
                except OSError:
                    continue
                entries.append(str(full.relative_to(root)))
        return "\n".join(entries) if entries else "(empty workspace)"

    @tool
    def read_file(path: str) -> str:
        """Read a UTF-8 text file inside the workspace by relative path."""
        try:
            target = _validate_and_resolve(root, path)
        except PathJailError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return f"ERROR: File not found: {path}"
        if not target.is_file():
            return f"ERROR: Path is not a file: {path}"
        return target.read_text(encoding="utf-8")

    @tool
    def write_file(path: str, content: str) -> str:
        """Create or overwrite a UTF-8 text file inside the workspace by relative path."""
        try:
            target = _validate_and_resolve(root, path)
        except PathJailError as exc:
            return f"ERROR: {exc}"
        if target == root:
            return "ERROR: Cannot overwrite workspace root."
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-check parent didn't turn out to be a symlink escaping root
        if not target.parent.resolve().is_relative_to(root):
            return f"ERROR: Parent path escapes workspace root: {path}"
        target.write_text(content, encoding="utf-8")
        return f"OK: Wrote {len(content)} bytes to {target.relative_to(root)}"

    @tool
    def delete_file(path: str) -> str:
        """Delete a file inside the workspace by relative path."""
        try:
            target = _validate_and_resolve(root, path)
        except PathJailError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return f"ERROR: File not found: {path}"
        if target.is_dir():
            return f"ERROR: Path is a directory, not a file: {path}"
        target.unlink()
        return f"OK: Deleted {path}"

    return [list_files, read_file, write_file, delete_file]
