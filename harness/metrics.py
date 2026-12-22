from __future__ import annotations

import ast
import fcntl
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


def _ast_function_signatures(source: str) -> dict[str, str]:
    """Map qualified function/method names to normalized AST dumps."""
    if not source.strip():
        return {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    sigs: dict[str, str] = {}

    def _visit(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qname = f"{prefix}.{node.name}" if prefix else node.name
                sigs[qname] = ast.dump(node, include_attributes=False)
            elif isinstance(node, ast.ClassDef):
                cname = f"{prefix}.{node.name}" if prefix else node.name
                _visit(node.body, cname)

    _visit(tree.body, "")
    return sigs


def _git_show_file(ws: Path, rev: str, rel_path: str) -> str:
    proc = subprocess.run(
        ["git", "show", f"{rev}:{rel_path}"],
        cwd=str(ws),
        check=False,
        capture_output=True,
        text=True,
    )
    return proc.stdout if proc.returncode == 0 else ""


def commit_task_changes(workspace_dir: Path, task_id: str) -> dict[str, Any]:
    """Commit task output inside the isolated workspace and compute git churn & AST function footprint."""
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
    functions_added = 0
    functions_deleted = 0
    preexisting_functions_modified = 0
    for line in name_status.stdout.splitlines():
        parts = line.split("\t")
        if not parts:
            continue
        st = parts[0]
        old_path = parts[1] if len(parts) >= 2 else ""
        new_path = parts[2] if len(parts) >= 3 else old_path
        if st.startswith("A"):
            files_added += 1
        elif st.startswith(("M", "R")):
            files_modified += 1
        elif st.startswith("D"):
            files_deleted += 1

        if old_path.endswith(".py") or new_path.endswith(".py"):
            prev_src = "" if st.startswith("A") else _git_show_file(ws, "HEAD~1", old_path)
            curr_src = "" if st.startswith("D") else _git_show_file(ws, "HEAD", new_path)
            prev_sigs = _ast_function_signatures(prev_src) if prev_src else {}
            curr_sigs = _ast_function_signatures(curr_src) if curr_src else {}
            prev_keys = set(prev_sigs.keys())
            curr_keys = set(curr_sigs.keys())
            functions_added += len(curr_keys - prev_keys)
            functions_deleted += len(prev_keys - curr_keys)
            for k in prev_keys & curr_keys:
                if prev_sigs[k] != curr_sigs[k]:
                    preexisting_functions_modified += 1

    functions_modified = functions_added + functions_deleted + preexisting_functions_modified

    return {
        "churn_added": added,
        "churn_deleted": deleted,
        "net_loc_delta": added - deleted,
        "files_touched": sorted(files_touched),
        "files_touched_count": len(files_touched),
        "files_added_count": files_added,
        "files_modified_existing_count": files_modified,
        "files_deleted_count": files_deleted,
        "functions_added_count": functions_added,
        "functions_deleted_count": functions_deleted,
        "preexisting_functions_modified_count": preexisting_functions_modified,
        "functions_modified_count": functions_modified,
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


def _gini(values: list[int]) -> float:
    """Compute standard Gini coefficient (0.0 for uniform or empty/single-item lists)."""
    n = len(values)
    total = sum(values)
    if n <= 1 or total <= 0:
        return 0.0
    sorted_vals = sorted(values)
    weighted_sum = sum((i + 1) * v for i, v in enumerate(sorted_vals))
    return round((2.0 * weighted_sum) / (n * total) - (n + 1.0) / n, 4)


def _compute_file_class_and_call_metrics(
    tree: ast.AST,
    rel_str: str,
) -> tuple[int, int, str, list[int], dict[str, int], dict[str, int]]:
    """Return (max_cls_methods, max_cls_loc, largest_cls, attr_spreads, call_fan_out, call_fan_in) for one file."""
    max_cls_methods = 0
    max_cls_loc = 0
    largest_cls = ""
    attr_spreads: list[int] = []

    top_level_funcs: set[str] = set()
    class_methods_map: dict[str, set[str]] = {}
    func_nodes: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    for node in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            top_level_funcs.add(node.name)
            func_nodes[node.name] = node
        elif isinstance(node, ast.ClassDef):
            end = getattr(node, "end_lineno", None) or node.lineno
            cls_loc = max(1, end - node.lineno + 1)
            methods = [
                m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            m_count = len(methods)
            if m_count > max_cls_methods:
                max_cls_methods = m_count
            if cls_loc > max_cls_loc:
                max_cls_loc = cls_loc
                largest_cls = f"{rel_str}:{node.name}"
            method_names = {m.name for m in methods}
            class_methods_map[node.name] = method_names

            attr_to_methods: dict[str, set[str]] = defaultdict(set)
            for m in methods:
                func_nodes[f"{node.name}.{m.name}"] = m
                for sub in ast.walk(m):
                    if (
                        isinstance(sub, ast.Attribute)
                        and isinstance(sub.value, ast.Name)
                        and sub.value.id == "self"
                        and sub.attr not in method_names
                    ):
                        attr_to_methods[sub.attr].add(m.name)
            for touching_methods in attr_to_methods.values():
                attr_spreads.append(len(touching_methods))

    call_edges: dict[str, set[str]] = {qname: set() for qname in func_nodes}
    call_fan_in: dict[str, int] = {qname: 0 for qname in func_nodes}

    for qname, fnode in func_nodes.items():
        cls_prefix = qname.split(".", 1)[0] if "." in qname else None
        cls_methods = class_methods_map.get(cls_prefix, set()) if cls_prefix else set()
        for sub in ast.walk(fnode):
            if not isinstance(sub, ast.Call):
                continue
            callee = sub.func
            target: str | None = None
            if isinstance(callee, ast.Name) and callee.id in top_level_funcs:
                target = callee.id
            elif (
                cls_prefix is not None
                and isinstance(callee, ast.Attribute)
                and isinstance(callee.value, ast.Name)
                and callee.value.id == "self"
                and callee.attr in cls_methods
            ):
                target = f"{cls_prefix}.{callee.attr}"
            if target is not None and target != qname:
                call_edges[qname].add(target)

    call_fan_out = {qname: len(tgts) for qname, tgts in call_edges.items()}
    for tgts in call_edges.values():
        for tgt in tgts:
            call_fan_in[tgt] = call_fan_in.get(tgt, 0) + 1

    return max_cls_methods, max_cls_loc, largest_cls, attr_spreads, call_fan_out, call_fan_in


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
    file_locs: list[int] = []
    func_locs: list[int] = []
    cc_values: list[int] = []
    mi_scores: list[float] = []
    loc_in_low_mi_files = 0
    max_class_methods = 0
    max_class_loc = 0
    largest_class = ""
    all_attr_spreads: list[int] = []
    all_call_fan_outs: list[int] = []
    all_call_fan_ins: list[int] = []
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
        file_locs.append(file_loc)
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
                file_mi = float(mi_visit(text, multi=True))
                mi_scores.append(file_mi)
                if file_mi < 50.0:
                    loc_in_low_mi_files += file_loc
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

        (
            f_max_cls_m,
            f_max_cls_loc,
            f_largest_cls,
            f_spreads,
            f_call_out,
            f_call_in,
        ) = _compute_file_class_and_call_metrics(tree, rel_str)
        if f_max_cls_m > max_class_methods:
            max_class_methods = f_max_cls_m
        if f_max_cls_loc > max_class_loc:
            max_class_loc = f_max_cls_loc
            largest_class = f_largest_cls
        all_attr_spreads.extend(f_spreads)
        all_call_fan_outs.extend(f_call_out.values())
        all_call_fan_ins.extend(f_call_in.values())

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
    functions_over_cc_10 = sum(1 for c in cc_values if c > 10)
    high_cc_functions_share = (
        round(functions_over_cc_10 / len(cc_values), 4) if cc_values else 0.0
    )
    loc_in_long_functions = sum(fl for fl in func_locs if fl > 60)

    return {
        "files_count": len(py_files),
        "agent_test_files_count": agent_test_files_count,
        "loc_total": loc_total,
        "max_file_loc": max_file_loc,
        "largest_file": largest_file,
        "file_size_gini": _gini(file_locs),
        "functions_count": len(cc_values),
        "avg_function_loc": round(sum(func_locs) / len(func_locs), 2) if func_locs else 0.0,
        "max_function_loc": max(func_locs) if func_locs else 0,
        "loc_in_long_functions": loc_in_long_functions,
        "max_class_methods": max_class_methods,
        "max_class_loc": max_class_loc,
        "largest_class": largest_class,
        "max_shared_state_spread": max(all_attr_spreads) if all_attr_spreads else 0,
        "avg_shared_state_spread": round(sum(all_attr_spreads) / len(all_attr_spreads), 2)
        if all_attr_spreads
        else 0.0,
        "max_call_fan_out": max(all_call_fan_outs) if all_call_fan_outs else 0,
        "avg_call_fan_out": round(sum(all_call_fan_outs) / len(all_call_fan_outs), 2)
        if all_call_fan_outs
        else 0.0,
        "max_call_fan_in": max(all_call_fan_ins) if all_call_fan_ins else 0,
        "avg_cc": round(sum(cc_values) / len(cc_values), 2) if cc_values else 0.0,
        "max_cc": max(cc_values) if cc_values else 0,
        "functions_over_cc_10": functions_over_cc_10,
        "high_cc_functions_share": high_cc_functions_share,
        "mi_avg": round(sum(mi_scores) / len(mi_scores), 2) if mi_scores else 0.0,
        "mi_min": round(min(mi_scores), 2) if mi_scores else 0.0,
        "loc_in_low_mi_files": loc_in_low_mi_files,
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


DEFAULT_FITNESS_CONFIG: dict[str, Any] = {
    "thresholds": {
        "max_file_loc": 300,
        "max_function_loc": 60,
        "max_cc": 10,
        "max_duplication_ratio": 0.05,
        "min_mi": 50.0,
        "max_import_cycles": 0,
        "max_private_accesses": 0,
    },
    "package_root": "b2b_retail",
    "min_layers_for_conformance": 3,
    "allowed_layer_deps": {
        "domain": ["domain"],
        "ports": ["domain", "ports"],
        "application": ["domain", "ports", "application"],
        "adapters": ["domain", "ports", "adapters"],
        "api": ["domain", "ports", "application", "adapters", "api"],
    },
}


def load_fitness_config(path: Path | None) -> dict[str, Any]:
    """Load per-suite fitness thresholds and layer rules, falling back to defaults."""
    cfg: dict[str, Any] = json.loads(json.dumps(DEFAULT_FITNESS_CONFIG))
    if path is None or not path.exists():
        return cfg
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Fitness config must be a JSON object: {path}")
    if isinstance(raw.get("thresholds"), dict):
        cfg["thresholds"].update(raw["thresholds"])
    for key in ("package_root", "min_layers_for_conformance", "allowed_layer_deps"):
        if key in raw:
            cfg[key] = raw[key]
    return cfg


def _layer_of(
    module_name: str,
    package_root: str,
    allowed_layer_deps: dict[str, set[str]],
) -> str | None:
    parts = module_name.split(".")
    if len(parts) >= 2 and parts[0] == package_root and parts[1] in allowed_layer_deps:
        return parts[1]
    return None


def compute_fitness_metrics(
    structural: dict[str, Any],
    fitness_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate non-gating common fitness checks and configured layer-direction rules."""
    cfg = fitness_config if fitness_config is not None else load_fitness_config(None)
    thresholds = cfg.get("thresholds", DEFAULT_FITNESS_CONFIG["thresholds"])
    max_file_loc = int(thresholds.get("max_file_loc", 300))
    max_function_loc = int(thresholds.get("max_function_loc", 60))
    max_cc = int(thresholds.get("max_cc", 10))
    max_dup = float(thresholds.get("max_duplication_ratio", 0.05))
    min_mi = float(thresholds.get("min_mi", 50.0))
    max_cycles = int(thresholds.get("max_import_cycles", 0))
    max_private = int(thresholds.get("max_private_accesses", 0))

    dup_label = f"{max_dup * 100:g}"
    mi_label = f"{min_mi:g}"

    checks: dict[str, bool] = {
        "no_import_cycles": structural["import_cycles_count"] <= max_cycles,
        "no_private_access": structural["cross_module_private_accesses"] <= max_private,
        f"max_file_loc_le_{max_file_loc}": structural["max_file_loc"] <= max_file_loc,
        f"max_function_loc_le_{max_function_loc}": structural["max_function_loc"] <= max_function_loc,
        f"no_cc_over_{max_cc}": structural["max_cc"] <= max_cc,
        f"duplication_le_{dup_label}pct": structural["duplicated_lines_ratio"] <= max_dup,
        f"mi_ge_{mi_label}": structural["files_count"] == 0 or structural["mi_min"] >= min_mi,
    }
    fitness_violations = sorted(name for name, ok in checks.items() if not ok)

    package_root = str(cfg.get("package_root", "b2b_retail"))
    min_layers = int(cfg.get("min_layers_for_conformance", 3))
    raw_allowed = cfg.get("allowed_layer_deps", DEFAULT_FITNESS_CONFIG["allowed_layer_deps"])
    allowed_deps: dict[str, set[str]] = {
        str(k): {str(v) for v in vs} for k, vs in raw_allowed.items()
    }

    modules = list(structural.get("fan_out_by_module", {}).keys())
    layers_present = sorted(
        {
            layer
            for m in modules
            if (layer := _layer_of(m, package_root, allowed_deps)) is not None
        }
    )

    layer_violations: list[dict[str, str]] = []
    for src, tgt in structural.get("import_edges", []):
        src_layer = _layer_of(src, package_root, allowed_deps)
        tgt_layer = _layer_of(tgt, package_root, allowed_deps)
        if src_layer is not None and tgt_layer is not None:
            if tgt_layer not in allowed_deps[src_layer]:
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
        "hexagonal_conformance": len(layers_present) >= min_layers and len(layer_violations) == 0,
        "layer_violations_count": len(layer_violations),
        "layer_violations": layer_violations,
    }


def append_run_log(log_path: Path, record: dict[str, Any]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            fh.write(json.dumps(record) + "\n")
            fh.flush()
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
