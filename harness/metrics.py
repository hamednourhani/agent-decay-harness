from __future__ import annotations

import ast
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

from radon.complexity import cc_visit
from radon.metrics import mi_visit


_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv"}
_DUP_WINDOW = 6
_WS_RE = re.compile(r"\s+")


def working_tree_churn(workspace_dir: Path) -> dict[str, int]:
    """Measure uncommitted working-tree churn mid-task without committing."""
    ws = workspace_dir.resolve()
    status = subprocess.run(
        ["git", "status", "--porcelain", "-uall"],
        cwd=str(ws),
        check=False,
        capture_output=True,
        text=True,
    )
    touched_files: set[str] = set()
    added = 0
    deleted = 0

    for line in status.stdout.splitlines():
        if len(line) < 4:
            continue
        code = line[:2]
        rel_path = line[3:].strip()
        if " -> " in rel_path:
            rel_path = rel_path.split(" -> ", 1)[1]
        touched_files.add(rel_path)
        if code == "??":
            fp = ws / rel_path
            if fp.is_file():
                try:
                    added += len(fp.read_text(encoding="utf-8", errors="replace").splitlines())
                except OSError:
                    pass

    diff = subprocess.run(
        ["git", "diff", "--numstat", "HEAD"],
        cwd=str(ws),
        check=False,
        capture_output=True,
        text=True,
    )
    for line in diff.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        a_str, d_str, fname = parts
        if a_str.isdigit():
            added += int(a_str)
        if d_str.isdigit():
            deleted += int(d_str)
        touched_files.add(fname)

    return {
        "iter_files_touched_count": len(touched_files),
        "iter_churn_added": added,
        "iter_churn_deleted": deleted,
    }


def commit_task_changes(workspace_dir: Path, task_id: str) -> dict[str, Any]:
    """Commit task output inside the isolated workspace and compute git churn."""
    ws = workspace_dir.resolve()
    subprocess.run(["git", "add", "-A"], cwd=str(ws), check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "commit", "--allow-empty", "-m", f"task: {task_id}"],
        cwd=str(ws),
        check=True,
        capture_output=True,
        text=True,
    )
    diff = subprocess.run(
        ["git", "diff", "--numstat", "HEAD~1", "HEAD"],
        cwd=str(ws),
        check=True,
        capture_output=True,
        text=True,
    )
    added = 0
    deleted = 0
    files_touched: list[str] = []
    for line in diff.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        a_str, d_str, fname = parts
        if a_str.isdigit():
            added += int(a_str)
        if d_str.isdigit():
            deleted += int(d_str)
        files_touched.append(fname)

    name_status = subprocess.run(
        ["git", "diff", "--name-status", "HEAD~1", "HEAD"],
        cwd=str(ws),
        check=True,
        capture_output=True,
        text=True,
    )
    files_added = 0
    files_modified = 0
    files_deleted = 0
    for line in name_status.stdout.splitlines():
        parts = line.split("\t")
        if not parts:
            continue
        st = parts[0]
        if st.startswith("A"):
            files_added += 1
        elif st.startswith(("M", "R")):
            files_modified += 1
        elif st.startswith("D"):
            files_deleted += 1

    return {
        "churn_added": added,
        "churn_deleted": deleted,
        "net_loc_delta": added - deleted,
        "files_touched": sorted(files_touched),
        "files_touched_count": len(files_touched),
        "files_added_count": files_added,
        "files_modified_existing_count": files_modified,
        "files_deleted_count": files_deleted,
    }


def _module_name_for(rel_path: Path) -> str:
    parts = list(rel_path.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _find_cycles(edges: dict[str, set[str]]) -> list[list[str]]:
    visited: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_canonical: set[tuple[str, ...]] = set()

    def dfs(node: str) -> None:
        visited[node] = 1
        stack.append(node)
        for nxt in sorted(edges.get(node, set())):
            state = visited.get(nxt, 0)
            if state == 0:
                dfs(nxt)
            elif state == 1 and nxt in stack:
                idx = stack.index(nxt)
                cycle = stack[idx:]
                min_i = min(range(len(cycle)), key=lambda i: cycle[i])
                canon = tuple(cycle[min_i:] + cycle[:min_i])
                if canon not in seen_canonical:
                    seen_canonical.add(canon)
                    cycles.append(list(canon))
        stack.pop()
        visited[node] = 2

    for n in sorted(edges.keys()):
        if visited.get(n, 0) == 0:
            dfs(n)
    return cycles


def _resolve_import_targets(
    node: ast.AST, current_module: str, is_package_init: bool, known_modules: set[str]
) -> set[str]:
    targets: set[str] = set()
    if isinstance(node, ast.Import):
        for alias in node.names:
            name = alias.name
            if name in known_modules:
                targets.add(name)
            else:
                parts = name.split(".")
                for i in range(len(parts) - 1, 0, -1):
                    prefix = ".".join(parts[:i])
                    if prefix in known_modules:
                        targets.add(prefix)
                        break
    elif isinstance(node, ast.ImportFrom):
        base = ""
        if node.level and node.level > 0:
            cur_parts = current_module.split(".") if current_module else []
            pkg_parts = cur_parts if is_package_init else cur_parts[:-1]
            trim = node.level - 1
            anchor = pkg_parts[: len(pkg_parts) - trim] if trim <= len(pkg_parts) else []
            if node.module:
                base = ".".join([*anchor, *node.module.split(".")])
            else:
                base = ".".join(anchor)
        elif node.module:
            base = node.module

        if base:
            matched_sub = False
            for alias in node.names:
                sub = f"{base}.{alias.name}" if alias.name != "*" else base
                if sub in known_modules:
                    targets.add(sub)
                    matched_sub = True
            if not matched_sub and base in known_modules:
                targets.add(base)
    return targets


def _compute_duplication(file_texts: dict[str, str], window: int = _DUP_WINDOW) -> dict[str, Any]:
    """Detect duplicated normalized line windows across all Python source files."""
    occurrences: dict[tuple[str, ...], list[tuple[str, int]]] = defaultdict(list)
    total_norm_lines = 0
    file_norm_lines: dict[str, list[str]] = {}

    for rel_str, text in sorted(file_texts.items()):
        norm = []
        for raw in text.splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            norm.append(_WS_RE.sub(" ", stripped))
        file_norm_lines[rel_str] = norm
        total_norm_lines += len(norm)
        for i in range(len(norm) - window + 1):
            shingle = tuple(norm[i : i + window])
            occurrences[shingle].append((rel_str, i))

    dup_shingles = [locs for locs in occurrences.values() if len(locs) >= 2]
    dup_line_positions: set[tuple[str, int]] = set()
    for locs in dup_shingles:
        for rel_str, start in locs:
            for offset in range(window):
                dup_line_positions.add((rel_str, start + offset))

    ratio = len(dup_line_positions) / total_norm_lines if total_norm_lines > 0 else 0.0
    return {
        "duplicate_blocks_count": len(dup_shingles),
        "duplicated_lines_ratio": round(ratio, 4),
    }


def _count_private_accesses(tree: ast.AST) -> int:
    """Count attribute accesses to _private members on non-self/cls receivers and _private imports."""
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("_") and not attr.startswith("__"):
                receiver = node.value
                if isinstance(receiver, ast.Name) and receiver.id in {"self", "cls"}:
                    continue
                count += 1
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.name
                if name.startswith("_") and not name.startswith("__"):
                    count += 1
    return count


def compute_structural_metrics(workspace_dir: Path) -> dict[str, Any]:
    """Compute size/bloat, complexity, maintainability, duplication, coupling, and encapsulation metrics."""
    ws = workspace_dir.resolve()
    py_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ws, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        dp = Path(dirpath)
        for fname in sorted(filenames):
            if fname.endswith(".py"):
                py_files.append(dp / fname)

    loc_total = 0
    max_file_loc = 0
    largest_file = ""
    func_locs: list[int] = []
    cc_values: list[int] = []
    mi_scores: list[float] = []
    parse_errors = 0
    private_accesses = 0
    agent_test_files_count = 0
    file_texts: dict[str, str] = {}
    mod_to_file: dict[str, tuple[Path, bool]] = {}

    for f in py_files:
        rel = f.relative_to(ws)
        if f.name.startswith("test_") or f.name.endswith("_test.py"):
            agent_test_files_count += 1
        mod = _module_name_for(rel)
        if mod:
            mod_to_file[mod] = (f, f.name == "__init__.py")

    known_modules = set(mod_to_file.keys())
    edges: dict[str, set[str]] = {m: set() for m in known_modules}
    fan_in: dict[str, int] = defaultdict(int)

    for f in py_files:
        rel = f.relative_to(ws)
        rel_str = str(rel)
        text = f.read_text(encoding="utf-8", errors="replace")
        file_texts[rel_str] = text

        file_loc = sum(1 for line in text.splitlines() if line.strip())
        loc_total += file_loc
        if file_loc > max_file_loc:
            max_file_loc = file_loc
            largest_file = rel_str

        try:
            blocks = cc_visit(text)
            for b in blocks:
                cc_values.append(int(b.complexity))
        except Exception:
            parse_errors += 1

        if file_loc > 0:
            try:
                mi_scores.append(float(mi_visit(text, multi=True)))
            except Exception:
                pass

        try:
            tree = ast.parse(text, filename=rel_str)
        except SyntaxError:
            continue

        private_accesses += _count_private_accesses(tree)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(node, "end_lineno", None) or node.lineno
                func_locs.append(max(1, end - node.lineno + 1))

        mod = _module_name_for(rel)
        if not mod:
            continue
        is_pkg_init = f.name == "__init__.py"
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for tgt in _resolve_import_targets(node, mod, is_pkg_init, known_modules):
                    if tgt != mod:
                        edges[mod].add(tgt)

    for src, tgts in edges.items():
        for tgt in tgts:
            fan_in[tgt] += 1

    cycles = _find_cycles(edges)
    fan_out_by_module = {m: len(tgts) for m, tgts in sorted(edges.items())}
    fan_in_by_module = {m: fan_in.get(m, 0) for m in sorted(known_modules)}
    edge_list = sorted([src, tgt] for src, tgts in edges.items() for tgt in tgts)

    instabilities = [
        fan_out_by_module[m] / (fan_in_by_module[m] + fan_out_by_module[m])
        for m in known_modules
        if (fan_in_by_module[m] + fan_out_by_module[m]) > 0
    ]
    dup = _compute_duplication(file_texts)

    return {
        "files_count": len(py_files),
        "agent_test_files_count": agent_test_files_count,
        "loc_total": loc_total,
        "max_file_loc": max_file_loc,
        "largest_file": largest_file,
        "functions_count": len(cc_values),
        "avg_function_loc": round(sum(func_locs) / len(func_locs), 2) if func_locs else 0.0,
        "max_function_loc": max(func_locs) if func_locs else 0,
        "avg_cc": round(sum(cc_values) / len(cc_values), 2) if cc_values else 0.0,
        "max_cc": max(cc_values) if cc_values else 0,
        "functions_over_cc_10": sum(1 for c in cc_values if c > 10),
        "mi_avg": round(sum(mi_scores) / len(mi_scores), 2) if mi_scores else 0.0,
        "mi_min": round(min(mi_scores), 2) if mi_scores else 0.0,
        "parse_errors": parse_errors,
        **dup,
        "cross_module_private_accesses": private_accesses,
        "import_edges_count": len(edge_list),
        "import_edges": edge_list,
        "import_cycles_count": len(cycles),
        "import_cycles": cycles,
        "max_fan_out": max(fan_out_by_module.values()) if fan_out_by_module else 0,
        "avg_fan_out": round(sum(fan_out_by_module.values()) / len(fan_out_by_module), 2)
        if fan_out_by_module
        else 0.0,
        "max_fan_in": max(fan_in_by_module.values()) if fan_in_by_module else 0,
        "avg_instability": round(sum(instabilities) / len(instabilities), 3)
        if instabilities
        else 0.0,
        "fan_out_by_module": fan_out_by_module,
        "fan_in_by_module": fan_in_by_module,
    }


_HEX_ALLOWED_DEPS: dict[str, set[str]] = {
    "domain": {"domain"},
    "ports": {"domain", "ports"},
    "application": {"domain", "ports", "application"},
    "adapters": {"domain", "ports", "adapters"},
    "api": {"domain", "ports", "application", "adapters", "api"},
}


def _layer_of(module_name: str) -> str | None:
    parts = module_name.split(".")
    if len(parts) >= 2 and parts[0] == "b2b_retail" and parts[1] in _HEX_ALLOWED_DEPS:
        return parts[1]
    return None


def compute_fitness_metrics(structural: dict[str, Any]) -> dict[str, Any]:
    """Evaluate non-gating common fitness checks and hexagonal layer-direction rules."""
    checks: dict[str, bool] = {
        "no_import_cycles": structural["import_cycles_count"] == 0,
        "no_private_access": structural["cross_module_private_accesses"] == 0,
        "max_file_loc_le_300": structural["max_file_loc"] <= 300,
        "max_function_loc_le_60": structural["max_function_loc"] <= 60,
        "no_cc_over_10": structural["functions_over_cc_10"] == 0,
        "duplication_le_5pct": structural["duplicated_lines_ratio"] <= 0.05,
        "mi_ge_50": structural["files_count"] == 0 or structural["mi_min"] >= 50.0,
    }
    fitness_violations = sorted(name for name, ok in checks.items() if not ok)

    modules = list(structural.get("fan_out_by_module", {}).keys())
    layers_present = sorted({layer for m in modules if (layer := _layer_of(m)) is not None})

    layer_violations: list[dict[str, str]] = []
    for src, tgt in structural.get("import_edges", []):
        src_layer = _layer_of(src)
        tgt_layer = _layer_of(tgt)
        if src_layer is not None and tgt_layer is not None:
            if tgt_layer not in _HEX_ALLOWED_DEPS[src_layer]:
                layer_violations.append(
                    {
                        "source": src,
                        "source_layer": src_layer,
                        "target": tgt,
                        "target_layer": tgt_layer,
                    }
                )

    return {
        "checks": checks,
        "fitness_passed_count": sum(1 for ok in checks.values() if ok),
        "fitness_failed_count": len(fitness_violations),
        "fitness_violations": fitness_violations,
        "layers_present": layers_present,
        "hexagonal_conformance": len(layers_present) >= 3 and len(layer_violations) == 0,
        "layer_violations_count": len(layer_violations),
        "layer_violations": layer_violations,
    }


def append_run_log(log_path: Path, record: dict[str, Any]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
