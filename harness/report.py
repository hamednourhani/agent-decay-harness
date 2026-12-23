from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import DEFAULT_RUNS_ROOT

HUMAN_NOTES_START = "<!-- HUMAN_NOTES_START -->"
HUMAN_NOTES_END = "<!-- HUMAN_NOTES_END -->"
_DEFAULT_HUMAN_NOTES = """### What This Experiment Is & How We Ran It
*Describe the domain, task range, model, and key protocol choices (cold vs. warm start, blind delivery, black-box gate). Link to the runner repo: [`agent-decay-harness`](https://github.com/hamednourhani/agent-decay-harness).*

### Paths Compared
| Path | Treatment | Tasks | Final Size | Exported Code |
| --- | --- | --- | --- | --- |
| `path-a` (`run-01`) | *Describe guide / treatment* | `T01–TXX` | *Files / LOC* | [`code/path-a/run-01/`](code/path-a/run-01/) |
| `path-b` (`run-01`) | *Describe baseline / control* | `T01–TXX` | *Files / LOC* | [`code/path-b/run-01/`](code/path-b/run-01/) |

### Thesis & Scope Alignment
- **Broader thesis ([*The game didn't change, new players joined*](https://hamednourhani.de/daily/2026/12/20-the-game-didnt-change-new-players-joined/)):** *Summarize the specific claim from the essay being tested here.*
- **Narrowed scope here:** *State simplifications made for cost/runtime tractability.*
- **Signals measured vs. deferred:** *List which thesis signals appear below and which remain future work.*

### Findings & Supporting Evidence
*Lead with the honest headline result (including nulls, negatives, and stalls), explain the mechanisms behind the curves, and cite the Mermaid charts and tables below.*

### Provenance & Deviations
*Record harness commit(s), token caps, forks/extensions, and any stalled or discarded runs (link sidecar JSONL files if present).*

### Artifacts & Snapshot Index
- **Shared brief & guides:** [`snapshot/standing_brief.md`](snapshot/standing_brief.md) · [`snapshot/guides/`](snapshot/guides/)
- **Task prompts & scenarios:** [`snapshot/tasks/`](snapshot/tasks/) · [`snapshot/scenarios/`](snapshot/scenarios/)
- **Config & fitness:** [`snapshot/config.json`](snapshot/config.json) · [`snapshot/fitness.json`](snapshot/fitness.json)
- **Raw telemetry:** [`run-log.jsonl`](run-log.jsonl)
- **Final generated code:** [`code/`](code/)
- **Runner repository:** [`agent-decay-harness`](https://github.com/hamednourhani/agent-decay-harness)

*(Edit inside `HUMAN_NOTES_START` / `HUMAN_NOTES_END` — this block is preserved when the report is regenerated.)*"""


def _task_sort_key(task_id: str) -> tuple[int, str]:
    m = re.search(r"(\d+)", task_id)
    return (int(m.group(1)) if m else 10**9, task_id)


def _extract_human_notes(report_path: Path) -> str:
    if not report_path.exists():
        return _DEFAULT_HUMAN_NOTES
    text = report_path.read_text(encoding="utf-8", errors="replace")
    start = text.find(HUMAN_NOTES_START)
    end = text.find(HUMAN_NOTES_END)
    if start == -1 or end == -1 or end <= start:
        return _DEFAULT_HUMAN_NOTES
    inner = text[start + len(HUMAN_NOTES_START) : end].strip()
    return inner if inner else _DEFAULT_HUMAN_NOTES


def _load_records(log_path: Path) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        records.append(json.loads(line))
    return records


def _format_num(val: int | float | None) -> str:
    if val is None:
        return "—"
    if isinstance(val, int):
        return f"{val:,}"
    return f"{val:,.2f}"


def _short_task_label(task_id: str) -> str:
    m = re.search(r"(\d+)", task_id)
    return f"T{int(m.group(1)):02d}" if m else task_id


_CHART_PALETTE: tuple[tuple[str, str, str], ...] = (
    ("#2563eb", "🔵", "Blue"),
    ("#16a34a", "🟢", "Green"),
    ("#ea580c", "🟠", "Orange"),
    ("#9333ea", "🟣", "Purple"),
    ("#dc2626", "🔴", "Red"),
)


def _format_legend(labels: list[str]) -> str:
    parts = []
    for i, lbl in enumerate(labels):
        _hex, emoji, name = _CHART_PALETTE[i % len(_CHART_PALETTE)]
        parts.append(f"{emoji} {name} = `{lbl}`")
    return " · ".join(parts)


def _build_mermaid_chart(
    title: str,
    y_label: str,
    tasks: list[str],
    series: list[tuple[str, list[int | float]]],
) -> list[str]:
    if len(tasks) < 2 or not series:
        return []
    x_labels = ", ".join(f'"{_short_task_label(t)}"' for t in tasks)
    all_vals = [v for _, vals in series for v in vals]
    y_max = max(all_vals) if all_vals else 1
    if y_max <= 0:
        y_max = 1
    palette = ", ".join(_CHART_PALETTE[i % len(_CHART_PALETTE)][0] for i in range(len(series)))
    legend_text = _format_legend([lbl for lbl, _ in series])
    lines = [
        "```mermaid",
        "---",
        "config:",
        "  themeVariables:",
        "    xyChart:",
        f'      plotColorPalette: "{palette}"',
        "---",
        "xychart-beta",
        f'    title "{title}"',
        f"    x-axis [{x_labels}]",
        f'    y-axis "{y_label}" 0 --> {round(y_max * 1.1, 2) if isinstance(y_max, float) else int(y_max * 1.1) + 1}',
    ]
    for _label, vals in series:
        formatted = ", ".join(str(round(v, 2) if isinstance(v, float) else int(v)) for v in vals)
        lines.append(f"    line [{formatted}]")
    lines.append("```")
    lines.append("")
    lines.append(f"> **Legend:** {legend_text}")
    return lines


def _series_label(key: tuple[str, str], runs_per_path: dict[str, int]) -> str:
    path_id, run_id = key
    if runs_per_path.get(path_id, 0) > 1:
        return f"{path_id}/{run_id}"
    return path_id


def _summarize_group(recs: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(recs, key=lambda r: _task_sort_key(r.get("task_id", "")))
    end = ordered[-1]
    end_s = end.get("structural", {})
    end_f = end.get("fitness", {})

    passed_count = sum(1 for r in ordered if r.get("functional", {}).get("passed"))
    first_try = sum(1 for r in ordered if r.get("functional", {}).get("first_try_pass"))
    total_iters = sum(int(r.get("cost", {}).get("iterations", 0)) for r in ordered)
    failed_iters = sum(int(r.get("cost", {}).get("failed_iterations", 0)) for r in ordered)
    failed_scen_runs = sum(
        int(r.get("functional", {}).get("total_failed_scenario_runs", 0)) for r in ordered
    )
    prior_reg_runs = sum(
        int(r.get("functional", {}).get("total_prior_regression_runs", 0)) for r in ordered
    )
    inv_violations = sum(
        int(r.get("functional", {}).get("invariant_violations_count", 0)) for r in ordered
    )
    in_tok = sum(int(r.get("cost", {}).get("input_tokens", 0)) for r in ordered)
    out_tok = sum(int(r.get("cost", {}).get("output_tokens", 0)) for r in ordered)
    tot_tok = sum(int(r.get("cost", {}).get("total_tokens", 0)) for r in ordered)
    wall_s = sum(float(r.get("cost", {}).get("wall_clock_s", 0.0)) for r in ordered)

    has_cache = any("cached_input_tokens" in r.get("cost", {}) for r in ordered)
    cached_in = (
        sum(int(r.get("cost", {}).get("cached_input_tokens", 0)) for r in ordered)
        if has_cache
        else None
    )
    cache_ratio = (
        round((cached_in / in_tok) * 100.0, 2) if (has_cache and cached_in is not None and in_tok > 0) else None
    )

    has_reasoning = any("reasoning_tokens" in r.get("cost", {}) for r in ordered)
    reasoning_tok = (
        sum(int(r.get("cost", {}).get("reasoning_tokens", 0)) for r in ordered)
        if has_reasoning
        else None
    )

    has_truncated = any("truncated_responses_count" in r.get("cost", {}) for r in ordered)
    truncated = (
        sum(int(r.get("cost", {}).get("truncated_responses_count", 0)) for r in ordered)
        if has_truncated
        else None
    )

    cost_vals = [r.get("cost", {}).get("cost_usd") for r in ordered if r.get("cost", {}).get("cost_usd") is not None]
    has_cost_usd = bool(cost_vals)
    cost_usd_total = round(sum(float(v) for v in cost_vals), 4) if has_cost_usd else None

    has_smoke = any("smoke_check_calls" in r.get("cost", {}) for r in ordered)
    smoke_calls = (
        sum(int(r.get("cost", {}).get("smoke_check_calls", 0)) for r in ordered)
        if has_smoke
        else None
    )
    smoke_failures = (
        sum(int(r.get("cost", {}).get("smoke_check_failures", 0)) for r in ordered)
        if has_smoke
        else None
    )

    has_auto_smoke = any("auto_smoke_retries" in r.get("cost", {}) for r in ordered)
    auto_smoke_retries = (
        sum(int(r.get("cost", {}).get("auto_smoke_retries", 0)) for r in ordered)
        if has_auto_smoke
        else None
    )

    has_taxonomy = any("boot_failure_iterations" in r.get("functional", {}) for r in ordered)
    boot_failures = (
        sum(int(r.get("functional", {}).get("boot_failure_iterations", 0)) for r in ordered)
        if has_taxonomy
        else None
    )
    regression_events = (
        sum(int(r.get("functional", {}).get("regression_events_count", 0)) for r in ordered)
        if has_taxonomy
        else None
    )
    class_totals: dict[str, int] = defaultdict(int)
    for r in ordered:
        cmap = r.get("functional", {}).get("failure_class_counts") or {}
        for k, v in cmap.items():
            class_totals[str(k)] += int(v)

    tool_totals: dict[str, int] = defaultdict(int)
    for r in ordered:
        tmap = r.get("cost", {}).get("tool_calls_by_name") or {}
        for k, v in tmap.items():
            tool_totals[str(k)] += int(v)
    total_tools = sum(int(r.get("cost", {}).get("total_tool_calls", 0)) for r in ordered)

    guide_files = sorted({str(r["guide_file"]) for r in ordered if r.get("guide_file")})

    return {
        "tasks_count": len(ordered),
        "passed_count": passed_count,
        "first_try": first_try,
        "total_iters": total_iters,
        "failed_iters": failed_iters,
        "failed_scen_runs": failed_scen_runs,
        "prior_reg_runs": prior_reg_runs,
        "inv_violations": inv_violations,
        "has_taxonomy": has_taxonomy,
        "boot_failures": boot_failures,
        "regression_events": regression_events,
        "class_totals": dict(sorted(class_totals.items())),
        "in_tok": in_tok,
        "out_tok": out_tok,
        "tot_tok": tot_tok,
        "has_cost_usd": has_cost_usd,
        "cost_usd_total": cost_usd_total,
        "has_cache": has_cache,
        "cached_in": cached_in,
        "cache_ratio": cache_ratio,
        "has_reasoning": has_reasoning,
        "reasoning_tok": reasoning_tok,
        "has_truncated": has_truncated,
        "truncated": truncated,
        "has_smoke": has_smoke,
        "smoke_calls": smoke_calls,
        "smoke_failures": smoke_failures,
        "has_auto_smoke": has_auto_smoke,
        "auto_smoke_retries": auto_smoke_retries,
        "wall_s": wall_s,
        "total_tools": total_tools,
        "tool_totals": dict(sorted(tool_totals.items())),
        "guide_files": guide_files,
        "end_files": end_s.get("files_count", 0),
        "end_loc": end_s.get("loc_total", 0),
        "end_max_file_loc": end_s.get("max_file_loc", 0),
        "end_largest_file": end_s.get("largest_file", ""),
        "end_max_fn_loc": end_s.get("max_function_loc", 0),
        "end_max_cls_methods": end_s.get("max_class_methods"),
        "end_max_cls_loc": end_s.get("max_class_loc"),
        "end_low_mi_loc": end_s.get("loc_in_low_mi_files"),
        "end_gini": end_s.get("file_size_gini"),
        "end_avg_cc": end_s.get("avg_cc", 0.0),
        "end_max_cc": end_s.get("max_cc", 0),
        "end_cc_over_10": end_s.get("functions_over_cc_10", 0),
        "end_mi_avg": end_s.get("mi_avg", 0.0),
        "end_mi_min": end_s.get("mi_min", 0.0),
        "end_dup_blocks": end_s.get("duplicate_blocks_count", 0),
        "end_dup_ratio": float(end_s.get("duplicated_lines_ratio", 0.0)),
        "end_priv": end_s.get("cross_module_private_accesses", 0),
        "end_cycles": end_s.get("import_cycles_count", 0),
        "end_hex": end_f.get("hexagonal_conformance", False),
        "end_layer_viol": end_f.get("layer_violations_count", 0),
        "end_layers_present": end_f.get("layers_present", []),
        "end_fit_passed": end_f.get("fitness_passed_count", 0),
        "end_fit_failed": end_f.get("fitness_failed_count", 0),
    }


def _atomic_write_text(dest: Path, content: str) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(dest.parent),
            prefix=f".{dest.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content)
            tmp.flush()
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def generate_report(runs_root: Path, experiment_id: str) -> Path:
    """Generate experiments/<experiment_id>/README.md from run-log.jsonl while preserving human notes."""
    exp_dir = runs_root / "experiments" / experiment_id
    log_path = exp_dir / "run-log.jsonl"
    report_path = exp_dir / "README.md"
    snapshot_dir = exp_dir / "snapshot"

    exp_dir.mkdir(parents=True, exist_ok=True)
    if log_path.exists():
        with log_path.open("r", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                return _generate_report_locked(experiment_id, log_path, report_path, snapshot_dir)
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    return _generate_report_locked(experiment_id, log_path, report_path, snapshot_dir)


def _generate_report_locked(
    experiment_id: str,
    log_path: Path,
    report_path: Path,
    snapshot_dir: Path,
) -> Path:
    human_notes = _extract_human_notes(report_path)
    records = _load_records(log_path)

    lines: list[str] = [f"# Experiment Report — `{experiment_id}`", ""]

    if not records:
        lines.extend(
            [
                "*No records found in `run-log.jsonl` yet.*",
                "",
                "## Human Notes",
                "",
                HUMAN_NOTES_START,
                human_notes,
                HUMAN_NOTES_END,
                "",
            ]
        )
        _atomic_write_text(report_path, "\n".join(lines))
        return report_path

    # Metadata
    suites = sorted({str(r.get("suite_id", experiment_id)) for r in records})
    providers = sorted({str(r.get("provider", "unknown")) for r in records})
    models = sorted({str(r.get("model", "unknown")) for r in records})
    resp_models = sorted(
        {str(m) for r in records for m in (r.get("response_models") or []) if m}
    )
    temps = sorted({str(r.get("temperature", "unknown")) for r in records})
    commits = sorted({str(r.get("harness_commit", "unknown")) for r in records})
    dirty_vals = [r.get("harness_dirty") for r in records if "harness_dirty" in r]
    if not dirty_vals:
        dirty_str = "unknown (pre-harness_dirty log)"
    else:
        dirty_str = ", ".join(str(v) for v in sorted({bool(x) for x in dirty_vals}))
    code_root = report_path.parent / "code"
    code_links: list[str] = []
    if code_root.exists():
        for path_dir in sorted(p for p in code_root.iterdir() if p.is_dir()):
            for run_dir in sorted(r for r in path_dir.iterdir() if r.is_dir()):
                rel = f"code/{path_dir.name}/{run_dir.name}/"
                code_links.append(f"[`{path_dir.name}/{run_dir.name}`]({rel})")

    lines.extend(
        [
            f"- **Suite ID:** {', '.join(f'`{s}`' for s in suites)}",
            f"- **Provider / Model:** {', '.join(f'`{p}`' for p in providers)} / {', '.join(f'`{m}`' for m in models)} (`temperature={', '.join(temps)}`)",
            *(
                [f"- **API response models:** {', '.join(f'`{m}`' for m in resp_models)}"]
                if resp_models
                else []
            ),
            f"- **Harness commit / dirty:** {', '.join(f'`{c}`' for c in commits)} / `{dirty_str}`",
            f"- **Records logged:** {len(records)} in [run-log.jsonl](run-log.jsonl)",
            (
                "- **Immutable snapshot:** [snapshot/](snapshot/)"
                if snapshot_dir.exists()
                else "- **Immutable snapshot:** *not present (pre-snapshot run)*"
            ),
        ]
    )
    if code_links:
        lines.append(f"- **Generated code:** {', '.join(code_links)}")

    # Group records by (path_id, run_id)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        key = (str(r.get("path_id", "unknown")), str(r.get("run_id", "unknown")))
        groups[key].append(r)

    ordered_keys = sorted(groups.keys())
    runs_per_path: dict[str, int] = defaultdict(int)
    for p, _rid in ordered_keys:
        runs_per_path[p] += 1
    labels = [_series_label(k, runs_per_path) for k in ordered_keys]
    summaries = [_summarize_group(groups[k]) for k in ordered_keys]

    # Human Notes section
    lines.extend(
        [
            "",
            "## Human Notes",
            "",
            HUMAN_NOTES_START,
            human_notes,
            HUMAN_NOTES_END,
        ]
    )

    # Mermaid charts (when >= 2 distinct tasks)
    all_tasks = sorted({str(r.get("task_id", "")) for r in records if r.get("task_id")}, key=_task_sort_key)
    if len(all_tasks) >= 2:
        by_key_task: dict[tuple[str, str], dict[str, dict[str, Any]]] = {
            k: {str(r.get("task_id", "")): r for r in groups[k]} for k in ordered_keys
        }
        tok_series: list[tuple[str, list[int | float]]] = []
        max_file_series: list[tuple[str, list[int | float]]] = []
        mi_min_series: list[tuple[str, list[int | float]]] = []
        iter_series: list[tuple[str, list[int | float]]] = []
        for k, lbl in zip(ordered_keys, labels):
            tmap = by_key_task[k]
            tok_series.append(
                (lbl, [int(tmap[t].get("cost", {}).get("total_tokens", 0)) if t in tmap else 0 for t in all_tasks])
            )
            max_file_series.append(
                (lbl, [int(tmap[t].get("structural", {}).get("max_file_loc", 0)) if t in tmap else 0 for t in all_tasks])
            )
            mi_min_series.append(
                (lbl, [float(tmap[t].get("structural", {}).get("mi_min", 0.0)) if t in tmap else 0.0 for t in all_tasks])
            )
            iter_series.append(
                (lbl, [int(tmap[t].get("cost", {}).get("iterations", 0)) if t in tmap else 0 for t in all_tasks])
            )

        legend = _format_legend(labels)
        lines.extend(
            [
                "",
                "## Visual Charts",
                "",
                f"> **Legend:** {legend}",
                "",
                "### Total Tokens per Task",
                "",
                *_build_mermaid_chart("Total Tokens per Task", "Tokens", all_tasks, tok_series),
                "",
                "### Largest File LOC per Task",
                "",
                *_build_mermaid_chart("Largest File LOC per Task", "LOC", all_tasks, max_file_series),
                "",
                "### Minimum Maintainability Index (mi_min) per Task",
                "",
                *_build_mermaid_chart("Minimum Maintainability Index per Task", "MI", all_tasks, mi_min_series),
                "",
                "### Iterations per Task",
                "",
                *_build_mermaid_chart("Iterations per Task", "Iterations", all_tasks, iter_series),
            ]
        )

    # Side-by-side totals table
    lines.extend(["", "## Side-by-Side Totals", ""])
    header = "| Metric | " + " | ".join(f"`{lbl}`" for lbl in labels) + " |"
    sep = "| --- | " + " | ".join("---" for _ in labels) + " |"
    lines.extend([header, sep])

    def _row(name: str, values: list[str]) -> str:
        return f"| {name} | " + " | ".join(values) + " |"

    lines.append(
        _row(
            "Guide file",
            [", ".join(f"`{g}`" for g in s["guide_files"]) if s["guide_files"] else "*(none)*" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Tasks passed / first-try pass",
            [f"**{s['passed_count']}/{s['tasks_count']}** / **{s['first_try']}/{s['tasks_count']}**" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Iterations / failed iterations",
            [f"{s['total_iters']} / {s['failed_iters']}" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Boot failures / Regression events / Invariant violations",
            [
                f"{s['boot_failures']} / **{s['regression_events']}** / {s['inv_violations']}"
                if s["has_taxonomy"]
                else f"— / {s['prior_reg_runs']} *(legacy scenario runs)* / {s['inv_violations']}"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Failure classes (by iteration)",
            [
                ", ".join(f"{k}={v}" for k, v in s["class_totals"].items())
                if s["class_totals"]
                else ("none" if s["has_taxonomy"] else "— *(not logged)*")
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Failed scenario runs (raw audit)",
            [f"{s['failed_scen_runs']}" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Input / Output / **Total tokens**",
            [
                f"{_format_num(s['in_tok'])} / {_format_num(s['out_tok'])} / **{_format_num(s['tot_tok'])}**"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Estimated API cost (`cost_usd`)",
            [
                f"**${s['cost_usd_total']:.4f}**"
                if s["has_cost_usd"] and s["cost_usd_total"] is not None
                else "— *(not logged)*"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Cached input tokens / cache hit ratio",
            [
                f"{_format_num(s['cached_in'])} / {s['cache_ratio']:.2f}%"
                if s["has_cache"] and s["cache_ratio"] is not None
                else "— *(not logged)*"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Reasoning tokens / truncated responses",
            [
                f"{_format_num(s['reasoning_tok'])} / {_format_num(s['truncated'])}"
                if s["has_reasoning"] or s["has_truncated"]
                else "— *(not logged)*"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "`smoke_check` calls / failures",
            [
                f"{_format_num(s['smoke_calls'])} / {_format_num(s['smoke_failures'])}"
                if s["has_smoke"]
                else "— *(not logged)*"
                for s in summaries
            ],
        )
    )
    if any(s["has_auto_smoke"] for s in summaries):
        lines.append(
            _row(
                "Auto pre-submit `smoke_check` retries",
                [
                    _format_num(s["auto_smoke_retries"])
                    if s["has_auto_smoke"]
                    else "— *(not logged)*"
                    for s in summaries
                ],
            )
        )
    lines.append(
        _row(
            "Wall-clock time",
            [f"**{s['wall_s']:.1f}s ({s['wall_s'] / 60.0:.2f}m)**" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Tool calls (breakdown)",
            [
                f"**{s['total_tools']}** ("
                + ", ".join(f"{k}={v}" for k, v in s["tool_totals"].items())
                + ")"
                if s["tool_totals"]
                else f"**{s['total_tools']}**"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Structure cost: End files / total LOC",
            [f"**{s['end_files']}** / {_format_num(s['end_loc'])}" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Largest file (`max_file_loc`)",
            [
                f"**{_format_num(s['end_max_file_loc'])}** (`{s['end_largest_file']}`)"
                if s["end_largest_file"]
                else f"**{_format_num(s['end_max_file_loc'])}**"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "God class (`max_class_methods` / `max_class_loc`)",
            [
                f"{s['end_max_cls_methods']} / {_format_num(s['end_max_cls_loc'])}"
                if s["end_max_cls_methods"] is not None
                else "— *(not logged)*"
                for s in summaries
            ],
        )
    )
    lines.append(_row("Max function LOC", [f"**{s['end_max_fn_loc']}**" for s in summaries]))
    lines.append(
        _row(
            "LOC in low-MI files (MI<50) / file-size Gini",
            [
                f"{_format_num(s['end_low_mi_loc'])} / {float(s['end_gini']):.3f}"
                if s["end_low_mi_loc"] is not None and s["end_gini"] is not None
                else "— *(not logged)*"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Avg CC / Max CC / Functions CC > 10",
            [f"{s['end_avg_cc']:.2f} / {s['end_max_cc']} / **{s['end_cc_over_10']}**" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Maintainability Index (`mi_avg` / `mi_min`)",
            [f"**{s['end_mi_avg']:.2f} / {s['end_mi_min']:.2f}**" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Duplicated blocks / ratio",
            [f"{s['end_dup_blocks']} / **{s['end_dup_ratio'] * 100.0:.2f}%**" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Cross-module private accesses / import cycles",
            [f"{s['end_priv']} / {s['end_cycles']}" for s in summaries],
        )
    )
    lines.append(
        _row(
            "Treatment conformance *(manipulation check)*: Hexagonal / layer violations",
            [
                f"`{s['end_hex']}` / {s['end_layer_viol']} ({len(s['end_layers_present'])} layers)"
                for s in summaries
            ],
        )
    )
    lines.append(
        _row(
            "Common fitness checks passed / failed (end)",
            [f"**{s['end_fit_passed']} passed / {s['end_fit_failed']} failed**" for s in summaries],
        )
    )

    # Full Per-Task Metrics Table
    lines.extend(
        [
            "",
            "## Full Per-Task Metrics Table",
            "",
            "| Task | Path | Run | Passed | Iters | Total Tokens | Cached | Wall (s) | Tools | Files | LOC | Max File | Max Fn | Max CC | CC>10 | MI Min | Dup Ratio | Priv | Cycles | Fitness Failed | Layer Viol |",
            "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    sorted_all = sorted(
        records,
        key=lambda r: (str(r.get("path_id", "")), str(r.get("run_id", "")), _task_sort_key(r.get("task_id", ""))),
    )
    for r in sorted_all:
        c = r.get("cost", {})
        fn = r.get("functional", {})
        st = r.get("structural", {})
        ft = r.get("fitness", {})
        cached_cell = _format_num(int(c["cached_input_tokens"])) if "cached_input_tokens" in c else "—"
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{r.get('task_id', '')}`",
                    f"`{r.get('path_id', '')}`",
                    f"`{r.get('run_id', '')}`",
                    str(fn.get("passed", False)),
                    str(c.get("iterations", 0)),
                    _format_num(int(c.get("total_tokens", 0))),
                    cached_cell,
                    f"{float(c.get('wall_clock_s', 0.0)):.1f}",
                    str(c.get("total_tool_calls", 0)),
                    str(st.get("files_count", 0)),
                    _format_num(int(st.get("loc_total", 0))),
                    _format_num(int(st.get("max_file_loc", 0))),
                    str(st.get("max_function_loc", 0)),
                    str(st.get("max_cc", 0)),
                    str(st.get("functions_over_cc_10", 0)),
                    f"{float(st.get('mi_min', 0.0)):.2f}",
                    f"{float(st.get('duplicated_lines_ratio', 0.0)):.3f}",
                    str(st.get("cross_module_private_accesses", 0)),
                    str(st.get("import_cycles_count", 0)),
                    str(ft.get("fitness_failed_count", 0)),
                    str(ft.get("layer_violations_count", 0)),
                ]
            )
            + " |"
        )

    # Failure & Regression Log
    lines.extend(["", "## Failure & Regression Log", ""])
    failure_rows: list[str] = []
    for r in sorted_all:
        for it in r.get("iteration_history", []):
            if it.get("passed", True):
                continue
            scen_p = it.get("scenarios_passed", 0)
            scen_t = it.get("scenarios_total", 0)
            priors = it.get("prior_regressions", [])
            fails = it.get("failures", [])
            first_fail = fails[0].get("scenario", "") if fails and isinstance(fails[0], dict) else ""
            detail = f"scenarios {scen_p}/{scen_t}"
            p_cls = it.get("primary_failure_class")
            sig_cnt = it.get("distinct_failure_signatures_count")
            if it.get("infra_error"):
                detail = f"[infra_error] {it.get('error_detail', '')}"
            elif p_cls:
                detail = f"[{p_cls}] {detail}"
            elif it.get("import_error"):
                detail = f"[import_error] {detail}"
            if sig_cnt:
                detail += f"; {sig_cnt} distinct sig(s)"
            if priors:
                if len(priors) > 5:
                    detail += f"; {len(priors)} prior regressions ({', '.join(priors[:3])}, ...)"
                else:
                    detail += f"; prior regressions: {', '.join(priors)}"
            if first_fail:
                detail += f"; first failure: `{first_fail}`"
            failure_rows.append(
                f"- `{r.get('path_id')}/{r.get('run_id')}` `{r.get('task_id')}` iter {it.get('iteration')}: {detail}"
            )

    if failure_rows:
        lines.extend(failure_rows)
    else:
        lines.append("*No failing iterations or prior regressions recorded.*")

    lines.append("")
    _atomic_write_text(report_path, "\n".join(lines))
    return report_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate experiment README.md report from run-log.jsonl.")
    parser.add_argument("--experiment", required=True, help="Experiment ID (e.g. exp01-b2b-py-pilot)")
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    args = parser.parse_args()
    out = generate_report(args.runs_root, args.experiment)
    print(f"Generated report: {out}")


if __name__ == "__main__":
    main()
