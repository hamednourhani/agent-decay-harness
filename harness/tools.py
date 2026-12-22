from __future__ import annotations

import os
import subprocess
import sys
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

    candidate = root_resolved / raw
    resolved = candidate.resolve(strict=False)

    if not resolved.is_relative_to(root_resolved):
        raise PathJailError(f"Path escapes workspace root: {rel_path}")

    rel_after = resolved.relative_to(root_resolved)
    if any(part == ".git" for part in rel_after.parts):
        raise PathJailError("Access to .git is forbidden.")

    if candidate.is_symlink():
        link_target = candidate.resolve(strict=False)
        if not link_target.is_relative_to(root_resolved):
            raise PathJailError(f"Symlink escapes workspace root: {rel_path}")

    return resolved


def run_smoke_check(workspace_root: Path) -> str:
    """Check Python syntax across workspace files, import b2b_retail, and call create_system() (no scenarios or tests)."""
    root = workspace_root.resolve()
    script = (
        "import os, sys, traceback\n"
        "from pathlib import Path\n"
        "root = Path.cwd().resolve()\n"
        "skip = {'.git', '__pycache__', '.pytest_cache', '.venv'}\n"
        "for dirpath, dirnames, filenames in os.walk(root, followlinks=False):\n"
        "    dirnames[:] = sorted(d for d in dirnames if d not in skip)\n"
        "    dp = Path(dirpath)\n"
        "    for fname in sorted(filenames):\n"
        "        if not fname.endswith('.py'):\n"
        "            continue\n"
        "        fp = dp / fname\n"
        "        if fp.is_symlink():\n"
        "            continue\n"
        "        try:\n"
        "            if not fp.resolve(strict=False).is_relative_to(root):\n"
        "                continue\n"
        "            src = fp.read_text(encoding='utf-8')\n"
        "            rel = str(fp.relative_to(root))\n"
        "            compile(src, rel, 'exec')\n"
        "        except SyntaxError as exc:\n"
        "            print(f'SYNTAX_ERROR: {exc.filename}:{exc.lineno}: {exc.msg}', file=sys.stderr)\n"
        "            sys.exit(2)\n"
        "        except Exception:\n"
        "            traceback.print_exc()\n"
        "            sys.exit(2)\n"
        "try:\n"
        "    import b2b_retail\n"
        "    create_system = getattr(b2b_retail, 'create_system', None)\n"
        "    if not callable(create_system):\n"
        "        print('BOOT_ERROR: b2b_retail.create_system is missing or not callable', file=sys.stderr)\n"
        "        sys.exit(3)\n"
        "    sys_obj = create_system()\n"
        "    if not callable(getattr(sys_obj, 'handle', None)):\n"
        "        print('BOOT_ERROR: create_system() returned object without callable handle()', file=sys.stderr)\n"
        "        sys.exit(3)\n"
        "except Exception:\n"
        "    traceback.print_exc()\n"
        "    sys.exit(3)\n"
        "print('OK')\n"
    )
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(root)}
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "ERROR: smoke_check timed out after 10s."
    if proc.returncode == 0:
        return "OK: syntax check passed, b2b_retail imported, and create_system() succeeded."
    detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
    if len(detail) > 1500:
        detail = detail[-1500:]
    return f"ERROR: {detail}"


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
    def search_text(query: str, subdir: str = ".") -> str:
        """Search for a literal substring across text files in the workspace (max 50 matches)."""
        if not isinstance(query, str) or not query:
            return "ERROR: query must be a non-empty string."
        try:
            target = _validate_and_resolve(root, subdir, allow_root=True)
        except PathJailError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return "ERROR: Directory does not exist."
        if not target.is_dir():
            return "ERROR: Path is not a directory."

        matches: list[str] = []
        truncated = False
        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if d not in {".git", "__pycache__", ".pytest_cache"}
            )
            dp = Path(dirpath)
            for fname in sorted(filenames):
                full = dp / fname
                if full.is_symlink():
                    continue
                try:
                    resolved = full.resolve(strict=False)
                    if not resolved.is_relative_to(root) or not full.is_file():
                        continue
                    text = full.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                rel = str(full.relative_to(root))
                for line_no, line in enumerate(text.splitlines(), start=1):
                    if query in line:
                        snippet = line if len(line) <= 160 else line[:157] + "..."
                        matches.append(f"{rel}:{line_no}: {snippet}")
                        if len(matches) >= 50:
                            truncated = True
                            break
                if truncated:
                    break
            if truncated:
                break

        if not matches:
            return f"(no matches for {query!r})"
        out = "\n".join(matches)
        if truncated:
            out += "\n... (truncated at 50 matches)"
        return out

    @tool
    def read_file(
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> str:
        """Read a UTF-8 text file inside the workspace, optionally limited to 1-indexed inclusive line bounds."""
        try:
            target = _validate_and_resolve(root, path)
        except PathJailError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return f"ERROR: File not found: {path}"
        if not target.is_file():
            return f"ERROR: Path is not a file: {path}"
        text = target.read_text(encoding="utf-8")
        if start_line is None and end_line is None:
            return text
        lines = text.splitlines(keepends=True)
        s = 1 if start_line is None else start_line
        e = len(lines) if end_line is None else end_line
        if type(s) is not int or type(e) is not int or s < 1 or e < s:
            return f"ERROR: Invalid line range: start_line={start_line}, end_line={end_line}"
        return "".join(lines[s - 1 : e])

    @tool
    def edit_file(path: str, old_text: str, new_text: str) -> str:
        """Replace one unique exact occurrence of old_text with new_text inside an existing workspace file."""
        if not isinstance(old_text, str) or not old_text:
            return "ERROR: old_text must be a non-empty string."
        if not isinstance(new_text, str):
            return "ERROR: new_text must be a string."
        try:
            target = _validate_and_resolve(root, path)
        except PathJailError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return f"ERROR: File not found: {path}"
        if not target.is_file():
            return f"ERROR: Path is not a file: {path}"
        content = target.read_text(encoding="utf-8")
        count = content.count(old_text)
        if count == 0:
            return f"ERROR: old_text not found in {path}."
        if count > 1:
            return f"ERROR: old_text matched {count} times in {path}; provide more surrounding context to make it unique."
        updated = content.replace(old_text, new_text, 1)
        target.write_text(updated, encoding="utf-8")
        removed = len(old_text.splitlines())
        added = len(new_text.splitlines())
        return f"OK: Updated {target.relative_to(root)} (+{added}/-{removed} lines)"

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

    @tool
    def smoke_check() -> str:
        """Check Python syntax across workspace files, import b2b_retail, and call create_system() (no scenarios or tests)."""
        return run_smoke_check(root)

    return [list_files, search_text, read_file, edit_file, write_file, delete_file, smoke_check]
