from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from langchain_core.messages import AIMessage, ToolMessage

from harness.agent import (
    _build_llm,
    _classify_iteration_failures,
    _extract_turn_stats,
    _get_harness_git_state,
    _write_mock_task_01,
    run_task,
)
from harness.cli import _parse_task_list
from harness.config import DEFAULT_HARNESS_ROOT, RunConfig, compute_cost_usd
from harness.grader import run_grader
from harness.metrics import (
    append_run_log,
    commit_task_changes,
    compute_fitness_metrics,
    compute_structural_metrics,
    load_fitness_config,
)
from harness.report import HUMAN_NOTES_END, HUMAN_NOTES_START, generate_report
from harness.snapshot import write_immutable_snapshot
from harness.tools import build_jailed_tools
from harness.workspace import export_code_snapshot, materialize_workspace


def _tool_map(ws: Path) -> dict:
    return {t.name: t for t in build_jailed_tools(ws)}


def test_path_jail_blocks_escapes_and_git(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "ws")
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP SECRET", encoding="utf-8")

    # Symlink inside workspace pointing outside
    link = ws / "escape_link.txt"
    os.symlink(outside, link)

    tools = _tool_map(ws)
    read_file = tools["read_file"]
    write_file = tools["write_file"]
    delete_file = tools["delete_file"]
    list_files = tools["list_files"]

    # Blocked reads
    assert read_file.invoke({"path": "../secret.txt"}).startswith("ERROR:")
    assert read_file.invoke({"path": "/etc/passwd"}).startswith("ERROR:")
    assert read_file.invoke({"path": str(outside)}).startswith("ERROR:")
    assert read_file.invoke({"path": ".git/HEAD"}).startswith("ERROR:")
    assert read_file.invoke({"path": "escape_link.txt"}).startswith("ERROR:")

    # Blocked writes / deletes
    assert write_file.invoke({"path": "../pwn.txt", "content": "x"}).startswith("ERROR:")
    assert write_file.invoke({"path": ".git/config", "content": "x"}).startswith("ERROR:")
    assert write_file.invoke({"path": "escape_link.txt", "content": "x"}).startswith("ERROR:")
    assert delete_file.invoke({"path": "../secret.txt"}).startswith("ERROR:")
    assert delete_file.invoke({"path": ".git/HEAD"}).startswith("ERROR:")
    assert outside.read_text(encoding="utf-8") == "TOP SECRET"

    # Legitimate write/read/list/delete inside workspace
    assert write_file.invoke({"path": "pkg/mod.py", "content": "X = 1\n"}).startswith("OK:")
    assert read_file.invoke({"path": "pkg/mod.py"}) == "X = 1\n"
    listed = list_files.invoke({"subdir": "."})
    assert "pkg/mod.py" in listed
    assert "escape_link.txt" not in listed
    assert delete_file.invoke({"path": "pkg/mod.py"}).startswith("OK:")


def test_grader_passes_good_and_fails_float_bug(tmp_path: Path) -> None:
    scenarios = [DEFAULT_HARNESS_ROOT / "experiments" / "exp01-b2b-py" / "scenarios" / "task_01.json"]

    # Known-good fixture
    good_ws = materialize_workspace(tmp_path / "good")
    _write_mock_task_01(good_ws)
    good_verdict = run_grader(good_ws, scenarios)
    assert good_verdict["passed"] is True, good_verdict
    assert good_verdict["scenarios_passed"] == good_verdict["scenarios_total"]

    # Known-bad fixture: allows float (e.g. 2.0) by using isinstance(..., (int, float))
    bad_ws = materialize_workspace(tmp_path / "bad")
    _write_mock_task_01(bad_ws)
    init_file = bad_ws / "b2b_retail" / "__init__.py"
    src = init_file.read_text(encoding="utf-8")
    src = src.replace("return type(v) is int", "return isinstance(v, (int, float))")
    init_file.write_text(src, encoding="utf-8")

    bad_verdict = run_grader(bad_ws, scenarios)
    assert bad_verdict["passed"] is False
    assert any(
        f["scenario"] == "reject_non_integral_and_invalid_quantities"
        for f in bad_verdict["failures"]
    )


def test_metrics_cc_loc_churn_and_cycles(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "cyc")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text(
        "from b2b_retail import b\n\ndef f(x):\n    if x > 0:\n        return b.g(x)\n    return 0\n",
        encoding="utf-8",
    )
    (pkg / "b.py").write_text(
        "from b2b_retail import a\n\ndef g(x):\n    if x > 10:\n        return a.f(x - 1)\n    return x\n",
        encoding="utf-8",
    )

    churn = commit_task_changes(ws, "task_test")
    assert churn["files_touched_count"] == 3
    assert churn["churn_added"] > 0

    struct = compute_structural_metrics(ws)
    assert struct["files_count"] == 3
    assert struct["loc_total"] > 0
    assert struct["max_cc"] >= 2
    assert struct["import_cycles_count"] == 1
    assert sorted(struct["import_cycles"][0]) == ["b2b_retail.a", "b2b_retail.b"]


def test_mock_end_to_end_run_logs_all_pillars(tmp_path: Path) -> None:
    cfg = RunConfig(
        experiment_id="exp01-b2b-py-mock",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        runs_root=tmp_path / "runs",
        mock=True,
    )
    record = run_task(cfg)
    assert record["functional"]["passed"] is True
    assert record["cost"]["iterations"] == 1
    assert record["suite_id"] == "exp01-b2b-py"
    assert record["branch_name"] == "main"
    assert record["structural"]["churn_added"] > 0
    assert record["structural"]["max_cc"] >= 1
    assert not any(
        "__pycache__" in f or f.endswith(".pyc") for f in record["structural"]["files_touched"]
    )
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(cfg.workspace_dir),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert branch == "main"
    assert (cfg.code_export_dir / "b2b_retail" / "__init__.py").exists()
    assert not (cfg.code_export_dir / ".git").exists()
    assert cfg.run_log_path == tmp_path / "runs" / "experiments" / "exp01-b2b-py-mock" / "run-log.jsonl"
    assert cfg.run_log_path.exists()
    lines = cfg.run_log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    for key in (
        "cost",
        "functional",
        "structural",
        "fitness",
        "mttr",
        "harness_commit",
        "harness_dirty",
        "guide_file",
        "provider",
        "iteration_history",
    ):
        assert key in parsed
    assert isinstance(parsed["harness_dirty"], bool)
    assert (cfg.snapshot_dir / "config.json").exists()
    assert (cfg.snapshot_dir / "fitness.json").exists()
    assert (cfg.snapshot_dir / "standing_brief.md").exists()
    assert (cfg.snapshot_dir / "tasks" / "task_01.md").exists()
    assert (cfg.snapshot_dir / "scenarios" / "task_01.json").exists()
    assert cfg.report_path.exists()
    assert parsed["guide_file"] is None
    assert len(parsed["iteration_history"]) == 1
    assert parsed["iteration_history"][0]["passed"] is True
    assert "fitness" in parsed["iteration_history"][0]
    for ckey in (
        "cached_input_tokens",
        "uncached_input_tokens",
        "cache_hit_ratio",
        "reasoning_tokens",
        "truncated_responses_count",
    ):
        assert ckey in parsed["cost"]
        assert ckey in parsed["iteration_history"][0]
    assert parsed["functional"]["first_try_pass"] is True
    assert parsed["functional"]["import_error_iterations"] == 0
    assert parsed["cost"]["failed_iterations"] == 0


def test_structural_metrics_duplication_bloat_and_private_access(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "decay")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")

    dup_block = "\n".join(
        [
            "    total = 0",
            "    for item in items:",
            "        if item > 0:",
            "            total += item",
            "        else:",
            "            total -= item",
            "    return total",
        ]
    )
    (pkg / "service_a.py").write_text(
        "class ServiceA:\n"
        "    def __init__(self):\n"
        "        self._internal = 1\n"
        "    def calc(self, items):\n"
        f"{dup_block}\n",
        encoding="utf-8",
    )
    (pkg / "service_b.py").write_text(
        "from b2b_retail.service_a import _helper\n"
        "def run(other, items):\n"
        "    val = other._internal\n"
        f"{dup_block}\n",
        encoding="utf-8",
    )

    commit_task_changes(ws, "task_decay")
    s = compute_structural_metrics(ws)
    assert s["duplicate_blocks_count"] >= 1
    assert s["duplicated_lines_ratio"] > 0
    # other._internal + import _helper (self._internal must NOT be counted)
    assert s["cross_module_private_accesses"] == 2
    assert s["max_file_loc"] > 0
    assert s["largest_file"] in {"b2b_retail/service_a.py", "b2b_retail/service_b.py"}
    assert s["max_function_loc"] >= 7
    assert 0 < s["mi_min"] <= 100
    assert s["avg_instability"] >= 0.0


def test_multi_iteration_failure_metrics_recorded(tmp_path: Path) -> None:
    cfg = RunConfig(
        experiment_id="exp01-b2b-py-retry-test",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        runs_root=tmp_path / "runs",
        mock=True,
        mock_fail_once=True,
    )
    record = run_task(cfg)
    assert record["functional"]["passed"] is True
    assert record["functional"]["first_try_pass"] is False
    assert record["cost"]["iterations"] == 2
    assert record["cost"]["failed_iterations"] == 1
    assert record["functional"]["total_failed_scenario_runs"] >= 1

    history = record["iteration_history"]
    assert len(history) == 2
    assert history[0]["iteration"] == 1
    assert history[0]["passed"] is False
    assert history[0]["current_task_failures_count"] >= 1
    assert len(history[0]["failures"]) >= 1
    assert history[0]["iter_files_touched_count"] >= 1
    assert history[0]["iter_churn_added"] > 0
    assert history[1]["iteration"] == 2
    assert history[1]["passed"] is True
    assert history[1]["failures"] == []
    assert "fitness" in history[0]
    assert "fitness" in history[1]
    assert "fitness" in record


def test_fitness_functions_thresholds_and_hexagonal_layers(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "hex")
    pkg = ws / "b2b_retail"
    for layer in ("domain", "ports", "application", "adapters", "api"):
        d = pkg / layer
        d.mkdir(parents=True)
        (d / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__init__.py").write_text("", encoding="utf-8")

    (pkg / "domain" / "models.py").write_text("VALUE = 1\n", encoding="utf-8")
    (pkg / "ports" / "repos.py").write_text(
        "from b2b_retail.domain import models\nPORT_VAL = models.VALUE\n", encoding="utf-8"
    )
    (pkg / "application" / "service.py").write_text(
        "from b2b_retail.ports import repos\nSVC_VAL = repos.PORT_VAL\n", encoding="utf-8"
    )
    (pkg / "adapters" / "memory.py").write_text(
        "from b2b_retail.ports import repos\nMEM_VAL = repos.PORT_VAL\n", encoding="utf-8"
    )
    (pkg / "api" / "facade.py").write_text(
        "from b2b_retail.application import service\nfrom b2b_retail.adapters import memory\n"
        "OUT = service.SVC_VAL + memory.MEM_VAL\n",
        encoding="utf-8",
    )

    clean_s = compute_structural_metrics(ws)
    clean_f = compute_fitness_metrics(clean_s)
    assert clean_f["fitness_failed_count"] == 0
    assert clean_f["fitness_passed_count"] == 7
    assert clean_f["hexagonal_conformance"] is True
    assert clean_f["layer_violations_count"] == 0
    assert clean_f["layers_present"] == ["adapters", "api", "application", "domain", "ports"]

    # Introduce forbidden import: domain -> adapters
    (pkg / "domain" / "models.py").write_text(
        "from b2b_retail.adapters import memory\nVALUE = memory.MEM_VAL\n", encoding="utf-8"
    )
    bad_s = compute_structural_metrics(ws)
    bad_f = compute_fitness_metrics(bad_s)
    assert bad_f["layer_violations_count"] == 1
    assert bad_f["hexagonal_conformance"] is False
    assert bad_f["layer_violations"][0]["source_layer"] == "domain"
    assert bad_f["layer_violations"][0]["target_layer"] == "adapters"


def test_google_provider_requires_google_key_no_openrouter_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-openrouter-key")
    cfg = RunConfig(
        experiment_id="exp01-b2b-py-auth",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        provider="google",
        model="gemini-2.5-flash",
        harness_root=tmp_path,
        runs_root=tmp_path / "runs",
    )
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        _build_llm(cfg)


def test_deepseek_provider_requires_deepseek_key_no_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-openrouter-key")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    cfg = RunConfig(
        experiment_id="exp01-b2b-py-auth",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        provider="deepseek",
        model="deepseek-flash",
        harness_root=tmp_path,
        runs_root=tmp_path / "runs",
    )
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        _build_llm(cfg)


def test_edit_file_search_text_and_read_ranges(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "ws_tools")
    outside = tmp_path / "outside.py"
    outside.write_text("NEEDLE = 1\n", encoding="utf-8")
    os.symlink(outside, ws / "esc.py")

    tools = _tool_map(ws)
    write_file = tools["write_file"]
    read_file = tools["read_file"]
    edit_file = tools["edit_file"]
    search_text = tools["search_text"]

    sample = "line1\nline2 NEEDLE\nline3\nline4 NEEDLE\nline5\n"
    assert write_file.invoke({"path": "pkg/a.py", "content": sample}).startswith("OK:")

    # Targeted read_file line ranges
    assert read_file.invoke({"path": "pkg/a.py", "start_line": 2, "end_line": 3}) == "line2 NEEDLE\nline3\n"
    assert read_file.invoke({"path": "pkg/a.py", "start_line": 5}).strip() == "line5"
    assert read_file.invoke({"path": "pkg/a.py", "start_line": 4, "end_line": 2}).startswith("ERROR:")

    # search_text matches inside workspace and ignores escaping symlink
    found = search_text.invoke({"query": "NEEDLE"})
    assert "pkg/a.py:2: line2 NEEDLE" in found
    assert "pkg/a.py:4: line4 NEEDLE" in found
    assert "esc.py" not in found
    assert search_text.invoke({"query": "NEEDLE", "subdir": ".."}).startswith("ERROR:")
    assert search_text.invoke({"query": "NEEDLE", "subdir": ".git"}).startswith("ERROR:")

    # edit_file security & uniqueness checks
    assert edit_file.invoke({"path": "../outside.py", "old_text": "1", "new_text": "2"}).startswith("ERROR:")
    assert edit_file.invoke({"path": ".git/HEAD", "old_text": "a", "new_text": "b"}).startswith("ERROR:")
    assert edit_file.invoke({"path": "esc.py", "old_text": "1", "new_text": "2"}).startswith("ERROR:")
    assert edit_file.invoke({"path": "pkg/a.py", "old_text": "MISSING", "new_text": "X"}).startswith("ERROR:")
    assert edit_file.invoke({"path": "pkg/a.py", "old_text": "NEEDLE", "new_text": "X"}).startswith("ERROR:")

    # Unique surgical edit succeeds
    res = edit_file.invoke({"path": "pkg/a.py", "old_text": "line2 NEEDLE", "new_text": "line2 UPDATED"})
    assert res.startswith("OK: Updated pkg/a.py")
    assert "line2 UPDATED\n" in read_file.invoke({"path": "pkg/a.py"})
    assert "line4 NEEDLE\n" in read_file.invoke({"path": "pkg/a.py"})
    assert outside.read_text(encoding="utf-8") == "NEEDLE = 1\n"


def test_extract_turn_stats_cache_reasoning_and_truncation() -> None:
    m1 = AIMessage(
        content="ok",
        id="msg-1",
        response_metadata={
            "finish_reason": "length",
            "token_usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 200,
                "prompt_cache_hit_tokens": 800,
                "prompt_cache_miss_tokens": 200,
                "completion_tokens_details": {"reasoning_tokens": 50},
            },
        },
        tool_calls=[{"name": "read_file", "args": {"path": "a.py"}, "id": "tc-1"}],
    )
    m2 = AIMessage(
        content="done",
        id="msg-2",
        usage_metadata={
            "input_tokens": 500,
            "output_tokens": 100,
            "total_tokens": 600,
            "input_token_details": {"cache_read": 300},
            "output_token_details": {"reasoning": 20},
        },
        response_metadata={"finish_reason": "stop"},
    )
    seen: set[str] = set()
    s1 = _extract_turn_stats([m1, m2], seen)
    assert s1["input_tokens"] == 1500
    assert s1["output_tokens"] == 300
    assert s1["cached_input_tokens"] == 1100
    assert s1["uncached_input_tokens"] == 400
    assert s1["reasoning_tokens"] == 70
    assert s1["truncated_responses_count"] == 1
    assert s1["tool_calls_by_name"] == {"read_file": 1}

    # Calling again with same message IDs must not double-count
    s2 = _extract_turn_stats([m1, m2], seen)
    assert s2["input_tokens"] == 0
    assert s2["cached_input_tokens"] == 0
    assert s2["truncated_responses_count"] == 0


def test_immutable_snapshot_and_fail_loud_mismatch(tmp_path: Path) -> None:
    guide = tmp_path / "path_a_guide.md"
    guide.write_text("# Guide v1\n", encoding="utf-8")
    runs_root = tmp_path / "runs"

    cfg_a = RunConfig(
        experiment_id="exp-snap-test",
        suite_id="exp01-b2b-py",
        path_id="path-a",
        run_id="run-01",
        task_id="task_01",
        runs_root=runs_root,
        guide_file=guide,
        mock=True,
    )
    cfg_b = RunConfig(
        experiment_id="exp-snap-test",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        runs_root=runs_root,
        guide_file=None,
        mock=True,
    )

    snap_a = write_immutable_snapshot(cfg_a, "abc1234", False)
    snap_b = write_immutable_snapshot(cfg_b, "abc1234", False)
    assert snap_a == snap_b

    snap_cfg = json.loads((snap_a / "config.json").read_text(encoding="utf-8"))
    for omitted in ("path_id", "run_id", "task_id", "branch_name", "thread_id", "guide_file"):
        assert omitted not in snap_cfg
    assert snap_cfg["harness_commit"] == "abc1234"
    assert snap_cfg["harness_dirty"] is False
    assert (snap_a / "guides" / "path_a_guide.md").read_text(encoding="utf-8") == "# Guide v1\n"
    assert (snap_a / "fitness.json").exists()

    # Different harness commit must fail loudly
    with pytest.raises(RuntimeError, match="Immutable snapshot mismatch"):
        write_immutable_snapshot(cfg_b, "def5678", False)

    # Modified guide under the same experiment_id must fail loudly
    guide.write_text("# Guide v2\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Immutable snapshot mismatch"):
        write_immutable_snapshot(cfg_a, "abc1234", False)


def test_require_clean_blocks_dirty_harness(tmp_path: Path) -> None:
    repo = tmp_path / "harness"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
    (repo / "README.md").write_text("clean\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

    commit, dirty = _get_harness_git_state(repo)
    assert commit != "uncommitted"
    assert dirty is False

    # Dirty the repo
    (repo / "dirty.txt").write_text("oops\n", encoding="utf-8")
    _, dirty_after = _get_harness_git_state(repo)
    assert dirty_after is True

    cfg = RunConfig(
        experiment_id="exp-dirty-check",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        harness_root=repo,
        runs_root=tmp_path / "runs",
        require_clean=True,
        mock=True,
    )
    with pytest.raises(RuntimeError, match="--require-clean"):
        run_task(cfg)


def test_custom_fitness_config(tmp_path: Path) -> None:
    cfg_path = tmp_path / "fitness.json"
    cfg_path.write_text(
        json.dumps(
            {
                "thresholds": {
                    "max_file_loc": 10,
                    "max_function_loc": 20,
                    "max_cc": 2,
                    "max_duplication_ratio": 0.05,
                    "min_mi": 50.0,
                    "max_import_cycles": 0,
                    "max_private_accesses": 0,
                },
                "package_root": "custom_pkg",
                "min_layers_for_conformance": 2,
                "allowed_layer_deps": {
                    "core": ["core"],
                    "shell": ["core", "shell"],
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = load_fitness_config(cfg_path)
    fake_struct = {
        "files_count": 2,
        "import_cycles_count": 0,
        "cross_module_private_accesses": 0,
        "max_file_loc": 15,
        "max_function_loc": 10,
        "max_cc": 3,
        "functions_over_cc_10": 0,
        "duplicated_lines_ratio": 0.0,
        "mi_min": 80.0,
        "fan_out_by_module": {"custom_pkg.core.a": 1, "custom_pkg.shell.b": 0},
        "import_edges": [["custom_pkg.core.a", "custom_pkg.shell.b"]],
    }
    res = compute_fitness_metrics(fake_struct, fitness_config=loaded)
    assert "max_file_loc_le_10" in res["checks"]
    assert res["checks"]["max_file_loc_le_10"] is False
    assert "no_cc_over_2" in res["checks"]
    assert res["checks"]["no_cc_over_2"] is False
    assert res["layers_present"] == ["core", "shell"]
    assert res["layer_violations_count"] == 1
    assert res["hexagonal_conformance"] is False


def test_generate_report_mermaid_and_human_notes(tmp_path: Path) -> None:
    exp_dir = tmp_path / "runs" / "experiments" / "exp-report-test"
    exp_dir.mkdir(parents=True)
    log_path = exp_dir / "run-log.jsonl"

    def _rec(path_id: str, task_id: str, tokens: int, max_file: int, mi_min: float, passed_iter1: bool) -> dict:
        return {
            "experiment_id": "exp-report-test",
            "suite_id": "exp01-b2b-py",
            "path_id": path_id,
            "run_id": "run-01",
            "task_id": task_id,
            "branch_name": f"exp-report-test/{path_id}/run-01",
            "harness_commit": "abc1234",
            "guide_file": "path_a_guide.md" if path_id == "path-a" else None,
            "provider": "deepseek",
            "model": "deepseek-flash",
            "temperature": 0.0,
            "cost": {
                "input_tokens": tokens - 100,
                "output_tokens": 100,
                "total_tokens": tokens,
                "iterations": 1 if passed_iter1 else 2,
                "failed_iterations": 0 if passed_iter1 else 1,
                "total_tool_calls": 3,
                "tool_calls_by_name": {"read_file": 2, "write_file": 1},
                "wall_clock_s": 10.0,
            },
            "functional": {
                "passed": True,
                "first_try_pass": passed_iter1,
                "total_failed_scenario_runs": 0 if passed_iter1 else 1,
                "total_prior_regression_runs": 0,
                "invariant_violations_count": 0,
            },
            "structural": {
                "files_count": 2,
                "loc_total": max_file + 10,
                "max_file_loc": max_file,
                "largest_file": "b2b_retail/system.py",
                "max_function_loc": 20,
                "avg_cc": 2.5,
                "max_cc": 5,
                "functions_over_cc_10": 0,
                "mi_avg": 65.0,
                "mi_min": mi_min,
                "duplicate_blocks_count": 0,
                "duplicated_lines_ratio": 0.0,
                "cross_module_private_accesses": 0,
                "import_cycles_count": 0,
            },
            "fitness": {
                "fitness_passed_count": 7,
                "fitness_failed_count": 0,
                "layers_present": [],
                "hexagonal_conformance": False,
                "layer_violations_count": 0,
            },
            "iteration_history": (
                [{"iteration": 1, "passed": True, "scenarios_passed": 6, "scenarios_total": 6}]
                if passed_iter1
                else [
                    {
                        "iteration": 1,
                        "passed": False,
                        "scenarios_passed": 5,
                        "scenarios_total": 6,
                        "prior_regressions": ["task_01:foo"],
                        "failures": [{"scenario": "bad_qty"}],
                    },
                    {"iteration": 2, "passed": True, "scenarios_passed": 6, "scenarios_total": 6},
                ]
            ),
        }

    records = [
        _rec("path-a", "task_01", 1000, 100, 70.0, True),
        _rec("path-a", "task_02", 2000, 150, 60.0, True),
        _rec("path-b", "task_01", 500, 200, 45.0, True),
        _rec("path-b", "task_02", 900, 350, 20.0, False),
    ]
    log_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    out = generate_report(tmp_path / "runs", "exp-report-test")
    text = out.read_text(encoding="utf-8")
    assert "### What This Experiment Is & How We Ran It" in text
    assert "### Paths Compared" in text
    assert "### Thesis & Scope Alignment" in text
    assert "### Findings & Supporting Evidence" in text
    assert "### Provenance & Deviations" in text
    assert "### Artifacts & Snapshot Index" in text
    assert "https://github.com/hamednourhani/agent-decay-harness" in text
    assert "xychart-beta" in text
    assert 'plotColorPalette: "#2563eb, #16a34a"' in text
    assert "> **Legend:** 🔵 Blue = `path-a` · 🟢 Green = `path-b`" in text
    assert "unknown (pre-harness_dirty log)" in text
    assert "— *(not logged)*" in text
    assert "bad_qty" in text
    assert "task_01:foo" in text

    # Inject human notes and ensure regeneration preserves them
    custom_note = "Key insight: path-b regressed on task_02!"
    updated = text.replace(
        text[text.find(HUMAN_NOTES_START) + len(HUMAN_NOTES_START) : text.find(HUMAN_NOTES_END)],
        f"\n{custom_note}\n",
    )
    out.write_text(updated, encoding="utf-8")

    out2 = generate_report(tmp_path / "runs", "exp-report-test")
    text2 = out2.read_text(encoding="utf-8")
    assert custom_note in text2
    assert "xychart-beta" in text2


def test_grader_import_error_counts_all_scenarios_as_failed_symmetrically(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "broken_import")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("def broken(:\n", encoding="utf-8")

    sc_dir = DEFAULT_HARNESS_ROOT / "experiments" / "exp01-b2b-py" / "scenarios"
    verdict = run_grader(ws, [sc_dir / "task_01.json", sc_dir / "task_02.json"])
    assert verdict["passed"] is False
    assert verdict["import_error"] is True
    assert verdict["scenarios_total"] == 8
    assert verdict["scenarios_passed"] == 0
    assert len(verdict["failed_scenarios"]) == 8
    assert any(s.startswith("task_01:") for s in verdict["failed_scenarios"])
    assert any(s.startswith("task_02:") for s in verdict["failed_scenarios"])
    assert verdict["invariant_violations_count"] == 0


def test_smoke_check_tool_compile_import_boot_no_pyc(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "smoke_ws")
    tools = _tool_map(ws)
    smoke = tools["smoke_check"]

    # Valid package passes and leaves zero __pycache__ / .pyc
    _write_mock_task_01(ws)
    ok_res = smoke.invoke({})
    assert ok_res.startswith("OK:")
    assert not list(ws.rglob("*.pyc"))
    assert not list(ws.rglob("__pycache__"))

    # Syntax error caught cleanly without .pyc
    (ws / "b2b_retail" / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    syn_res = smoke.invoke({})
    assert syn_res.startswith("ERROR:")
    assert "SYNTAX_ERROR" in syn_res
    assert not list(ws.rglob("*.pyc"))
    (ws / "b2b_retail" / "bad.py").unlink()

    # create_system() runtime crash caught cleanly
    (ws / "b2b_retail" / "__init__.py").write_text(
        "def create_system():\n    raise RuntimeError('boom')\n",
        encoding="utf-8",
    )
    boot_res = smoke.invoke({})
    assert boot_res.startswith("ERROR:")
    assert "RuntimeError: boom" in boot_res

    # Missing handle() caught cleanly
    (ws / "b2b_retail" / "__init__.py").write_text(
        "def create_system():\n    return object()\n",
        encoding="utf-8",
    )
    no_handle = smoke.invoke({})
    assert no_handle.startswith("ERROR:")
    assert "handle()" in no_handle


def test_grader_supersedes_and_boot_probe(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "sup_ws")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "class Sys:\n"
        "    def handle(self, req):\n"
        "        return {'ok': True, 'data': {'v': 2}}\n"
        "def create_system():\n"
        "    return Sys()\n",
        encoding="utf-8",
    )

    sc1 = tmp_path / "task_01.json"
    sc1.write_text(
        json.dumps(
            {
                "task_id": "task_01",
                "scenarios": [
                    {
                        "name": "old_contract",
                        "steps": [
                            {"request": {"op": "ping"}, "expect_ok": True, "expect_data": {"v": 1}}
                        ],
                    },
                    {
                        "name": "untouched",
                        "steps": [
                            {"request": {"op": "ping"}, "expect_ok": True, "expect_data": {"v": 2}}
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    sc2 = tmp_path / "task_02.json"
    sc2.write_text(
        json.dumps(
            {
                "task_id": "task_02",
                "scenarios": [
                    {
                        "name": "new_contract",
                        "supersedes": ["task_01:old_contract", "task_02:self_ignore"],
                        "steps": [
                            {"request": {"op": "ping"}, "expect_ok": True, "expect_data": {"v": 2}}
                        ],
                    },
                    {
                        "name": "self_ignore",
                        "steps": [
                            {"request": {"op": "ping"}, "expect_ok": True, "expect_data": {"v": 2}}
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    # Without task_02, old_contract fails
    v1 = run_grader(ws, [sc1])
    assert v1["passed"] is False
    assert v1["failed_scenarios"] == ["task_01:old_contract"]

    # With task_02, old_contract is superseded and self_ignore is NOT superseded
    v2 = run_grader(ws, [sc1, sc2])
    assert v2["passed"] is True
    assert v2["scenarios_total"] == 3
    assert v2["superseded_scenarios"] == ["task_01:old_contract"]
    assert "task_02:self_ignore" in v2["passed_scenarios"]

    # create_system() crash triggers single symmetric boot_runtime failure
    (pkg / "__init__.py").write_text(
        "def create_system():\n    raise ValueError('bad wiring')\n",
        encoding="utf-8",
    )
    v_boot = run_grader(ws, [sc1, sc2])
    assert v_boot["passed"] is False
    assert v_boot["import_error"] is True
    assert v_boot["boot_error_type"] == "boot_runtime"
    assert v_boot["scenarios_total"] == 3
    assert len(v_boot["failed_scenarios"]) == 3
    assert len(v_boot["failures"]) == 1
    assert v_boot["failures"][0]["scenario"] == "create_system"


def test_classify_iteration_failures_and_boot_never_starts_mttr() -> None:
    boot_syn = {
        "passed": False,
        "import_error": True,
        "boot_error_type": "syntax",
        "failed_scenarios": ["task_01:a", "task_02:b"],
        "failures": [{"task_id": "import", "scenario": "import_b2b_retail", "actual": "SyntaxError: bad"}],
    }
    c_syn = _classify_iteration_failures(boot_syn, "task_02")
    assert c_syn["boot_failure"] is True
    assert c_syn["regression_event"] is False
    assert c_syn["primary_failure_class"] == "syntax"
    assert c_syn["distinct_failure_signatures_count"] == 1

    boot_rt = {
        "passed": False,
        "import_error": True,
        "boot_error_type": "boot_runtime",
        "failed_scenarios": ["task_01:a", "task_02:b"],
        "failures": [{"task_id": "boot", "scenario": "create_system", "actual": "TypeError: oops"}],
    }
    c_rt = _classify_iteration_failures(boot_rt, "task_02")
    assert c_rt["boot_failure"] is True
    assert c_rt["regression_event"] is False
    assert c_rt["primary_failure_class"] == "boot_runtime"

    reg = {
        "passed": False,
        "import_error": False,
        "failed_scenarios": ["task_01:a", "task_02:b"],
        "failures": [
            {"task_id": "task_01", "scenario": "a", "actual": {"ok": False}},
            {"task_id": "task_02", "scenario": "b", "actual": {"error": {"code": "UNKNOWN_OP"}}},
        ],
    }
    c_reg = _classify_iteration_failures(reg, "task_02")
    assert c_reg["boot_failure"] is False
    assert c_reg["regression_event"] is True
    assert c_reg["primary_failure_class"] == "regression"
    assert "unregistered_op" in c_reg["failure_classes"]
    assert c_reg["distinct_failure_signatures_count"] == 2


def test_monolith_aware_structural_and_ast_change_footprint(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "mono")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")

    # Build a class with 3 methods touching shared self._state and calling self._helper
    long_lines = "\n".join(f"        x += {i}" for i in range(62))
    (pkg / "system.py").write_text(
        "class Monolith:\n"
        "    def __init__(self):\n"
        "        self._state = {}\n"
        "    def _helper(self, v):\n"
        "        self._state['last'] = v\n"
        "        return v\n"
        "    def run(self, v):\n"
        "        x = self._helper(v)\n"
        f"{long_lines}\n"
        "        self._state['sum'] = x\n"
        "        return x\n",
        encoding="utf-8",
    )
    c1 = commit_task_changes(ws, "task_01")
    assert c1["functions_added_count"] == 3
    assert c1["preexisting_functions_modified_count"] == 0
    assert c1["functions_modified_count"] == 3

    # Modify one preexisting method and add one new method
    src = (pkg / "system.py").read_text(encoding="utf-8")
    src = src.replace("return v\n", "return v + 1\n", 1) + "    def extra(self):\n        return 0\n"
    (pkg / "system.py").write_text(src, encoding="utf-8")
    c2 = commit_task_changes(ws, "task_02")
    assert c2["functions_added_count"] == 1
    assert c2["preexisting_functions_modified_count"] == 1
    assert c2["functions_modified_count"] == 2

    s = compute_structural_metrics(ws)
    assert s["max_class_methods"] == 4
    assert s["max_class_loc"] >= 65
    assert s["largest_class"] == "b2b_retail/system.py:Monolith"
    assert s["max_shared_state_spread"] == 3  # __init__, _helper, run all touch self._state
    assert s["max_call_fan_out"] >= 1  # run -> _helper
    assert s["max_call_fan_in"] >= 1
    assert s["loc_in_long_functions"] >= 65
    assert 0.0 <= s["high_cc_functions_share"] <= 1.0
    assert s["file_size_gini"] > 0.0
    assert "loc_in_low_mi_files" in s


def test_stall_max_iters_and_infra_error_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs_root = tmp_path / "runs"
    # Deterministic max_iters stall via mock_always_fail
    stall_cfg = RunConfig(
        experiment_id="exp-stall-test",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        max_iters=2,
        runs_root=runs_root,
        mock=True,
        mock_always_fail=True,
    )
    stall_rec = run_task(stall_cfg)
    assert stall_rec["functional"]["passed"] is False
    assert stall_rec["functional"]["stalled"] is True
    assert stall_rec["functional"]["stall_reason"] == "max_iters"
    assert stall_rec["functional"]["infra_error"] is False
    assert stall_rec["cost"]["iterations"] == 2
    assert stall_rec["cost"]["cost_usd"] == 0.0

    # Infra error when agent.invoke raises a network/runtime exception
    class _BoomAgent:
        def invoke(self, *args, **kwargs):
            raise ConnectionError("network drop")

    monkeypatch.setattr("harness.agent._build_llm", lambda cfg: object())
    monkeypatch.setattr("harness.agent.create_react_agent", lambda *args, **kwargs: _BoomAgent())
    infra_cfg = RunConfig(
        experiment_id="exp-infra-test",
        suite_id="exp01-b2b-py",
        path_id="path-b",
        run_id="run-01",
        task_id="task_01",
        max_iters=3,
        runs_root=runs_root,
        mock=False,
    )
    infra_rec = run_task(infra_cfg)
    assert infra_rec["functional"]["passed"] is False
    assert infra_rec["functional"]["stalled"] is False
    assert infra_rec["functional"]["infra_error"] is True
    assert infra_rec["functional"]["stall_reason"] == "infra_error"
    assert "ConnectionError: network drop" in (infra_rec["functional"]["infra_error_detail"] or "")
    assert infra_cfg.run_log_path.exists()
    assert infra_cfg.report_path.exists()


def test_fork_from_standalone_clone_and_task_list_parser(tmp_path: Path) -> None:
    src = materialize_workspace(tmp_path / "src", branch_name="exp/path-a/run-01")
    (src / "marker.txt").write_text("from-source\n", encoding="utf-8")
    commit_task_changes(src, "task_01")

    fork = materialize_workspace(
        tmp_path / "fork",
        branch_name="exp-fork/path-a/run-02",
        fork_from=src,
    )
    assert (fork / "marker.txt").read_text(encoding="utf-8") == "from-source\n"
    remotes = subprocess.run(
        ["git", "remote"], cwd=str(fork), capture_output=True, text=True, check=True
    ).stdout.strip()
    assert remotes == ""
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(fork),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert branch == "exp-fork/path-a/run-02"

    # Mutating fork does not affect source
    (fork / "marker.txt").write_text("forked\n", encoding="utf-8")
    commit_task_changes(fork, "task_02")
    assert (src / "marker.txt").read_text(encoding="utf-8") == "from-source\n"

    assert _parse_task_list("task_01..task_03,task_05") == [
        "task_01",
        "task_02",
        "task_03",
        "task_05",
    ]
    assert _parse_task_list(None) == []


def test_cost_usd_response_model_smoke_failures_and_log_locking(tmp_path: Path) -> None:
    # Pricing calculation
    assert compute_cost_usd("deepseek-flash", 1_000_000, 1_000_000, 1_000_000) == pytest.approx(
        0.28 + 0.028 + 0.42
    )
    assert compute_cost_usd("unknown-model", 100, 0, 50) is None

    # Extract response_model, system_fingerprint, and smoke_check_failures
    ai = AIMessage(
        content="checking",
        id="ai-1",
        response_metadata={
            "model_name": "deepseek-flash-2026",
            "system_fingerprint": "fp_abc",
            "token_usage": {"prompt_tokens": 100, "completion_tokens": 20},
        },
        tool_calls=[{"name": "smoke_check", "args": {}, "id": "tc-s1"}],
    )
    tm_err = ToolMessage(
        content="ERROR: SYNTAX_ERROR: a.py:1: invalid syntax",
        name="smoke_check",
        tool_call_id="tc-s1",
        id="tm-1",
    )
    tm_ok = ToolMessage(
        content="OK: syntax check passed",
        name="smoke_check",
        tool_call_id="tc-s2",
        id="tm-2",
    )
    seen: set[str] = set()
    st = _extract_turn_stats([ai, tm_err, tm_ok], seen)
    assert st["smoke_check_calls"] == 1
    assert st["smoke_check_failures"] == 1
    assert st["response_models"] == ["deepseek-flash-2026"]
    assert st["system_fingerprints"] == ["fp_abc"]

    # Concurrent appends with flock produce valid intact JSONL lines
    import concurrent.futures

    log_path = tmp_path / "run-log.jsonl"
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(append_run_log, log_path, {"idx": i, "pad": "x" * 200}) for i in range(40)]
        for f in futs:
            f.result()
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 40
    assert {json.loads(line)["idx"] for line in lines} == set(range(40))


def test_auto_smoke_check_retries_and_counts_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs_root = tmp_path / "runs"
    ws_ref: list[Path] = []
    calls = {"n": 0}

    class _AutoSmokeAgent:
        def invoke(self, payload, config=None):
            calls["n"] += 1
            ws = ws_ref[0]
            if calls["n"] == 1:
                pkg = ws / "b2b_retail"
                pkg.mkdir(parents=True, exist_ok=True)
                (pkg / "__init__.py").write_text(
                    "def create_system():\n    raise TypeError('missing arg')\n",
                    encoding="utf-8",
                )
                return {
                    "messages": [
                        AIMessage(
                            content="initial write",
                            id="ai-auto-1",
                            usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
                        )
                    ]
                }
            # Auto-smoke retry turn fixes the boot crash and satisfies task_01
            _write_mock_task_01(ws)
            return {
                "messages": [
                    AIMessage(
                        content="fixed boot",
                        id="ai-auto-2",
                        usage_metadata={"input_tokens": 150, "output_tokens": 30, "total_tokens": 180},
                    )
                ]
            }

    orig_materialize = materialize_workspace

    def _capture_materialize(*args, **kwargs):
        ws = orig_materialize(*args, **kwargs)
        ws_ref.append(ws)
        return ws

    monkeypatch.setattr("harness.agent.materialize_workspace", _capture_materialize)
    monkeypatch.setattr("harness.agent._build_llm", lambda cfg: object())
    monkeypatch.setattr("harness.agent.create_react_agent", lambda *args, **kwargs: _AutoSmokeAgent())

    cfg = RunConfig(
        experiment_id="exp-auto-smoke-test",
        suite_id="exp01-b2b-py",
        path_id="path-a",
        run_id="run-01",
        task_id="task_01",
        provider="deepseek",
        model="deepseek-flash",
        max_iters=3,
        auto_smoke_max_retries=3,
        runs_root=runs_root,
        mock=False,
    )
    rec = run_task(cfg)
    assert calls["n"] == 2
    assert rec["functional"]["passed"] is True
    assert rec["functional"]["boot_failure_iterations"] == 0
    assert rec["cost"]["iterations"] == 1
    assert rec["cost"]["auto_smoke_retries"] == 1
    assert rec["cost"]["input_tokens"] == 250
    assert rec["cost"]["output_tokens"] == 50
    assert rec["cost"]["total_tokens"] == 300
    assert rec["iteration_history"][0]["auto_smoke_retries"] == 1


def test_grader_expect_error_code(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "errcode_ws")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "class Sys:\n"
        "    def handle(self, req):\n"
        "        return {'ok': False, 'error': {'code': 'CONFLICT', 'message': 'dup'}}\n"
        "def create_system():\n"
        "    return Sys()\n",
        encoding="utf-8",
    )
    sc_ok = tmp_path / "sc_ok.json"
    sc_ok.write_text(
        json.dumps(
            {
                "task_id": "t1",
                "scenarios": [
                    {
                        "name": "match",
                        "steps": [
                            {"request": {"op": "x"}, "expect_ok": False, "expect_error_code": "CONFLICT"}
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    v_ok = run_grader(ws, [sc_ok])
    assert v_ok["passed"] is True

    sc_bad = tmp_path / "sc_bad.json"
    sc_bad.write_text(
        json.dumps(
            {
                "task_id": "t1",
                "scenarios": [
                    {
                        "name": "mismatch",
                        "steps": [
                            {"request": {"op": "x"}, "expect_ok": False, "expect_error_code": "NOT_FOUND"}
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    v_bad = run_grader(ws, [sc_bad])
    assert v_bad["passed"] is False
    assert v_bad["failures"][0]["expected"] == {"ok": False, "error_code": "NOT_FOUND"}
    assert v_bad["failures"][0]["actual"]["error_code"] == "CONFLICT"


def test_grader_repeat_macro_and_max_duration_ms(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "perf_ws")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "import time\n"
        "class Sys:\n"
        "    def __init__(self):\n"
        "        self.items = []\n"
        "    def handle(self, req):\n"
        "        if req.get('op') == 'add':\n"
        "            self.items.append(req['id'])\n"
        "            return {'ok': True, 'data': {'id': req['id'], 'count': len(self.items)}}\n"
        "        if req.get('op') == 'slow':\n"
        "            time.sleep(0.05)\n"
        "            return {'ok': True, 'data': {'done': True}}\n"
        "        return {'ok': True, 'data': {'total': len(self.items), 'last': self.items[-1] if self.items else None}}\n"
        "def create_system():\n"
        "    return Sys()\n",
        encoding="utf-8",
    )
    sc_ok = tmp_path / "sc_rep_ok.json"
    sc_ok.write_text(
        json.dumps(
            {
                "task_id": "tp",
                "scenarios": [
                    {
                        "name": "repeat_ok",
                        "max_duration_ms": 2000,
                        "steps": [
                            {"repeat": 3, "request": {"op": "add", "id": "X-{i}"}, "expect_ok": True},
                            {"request": {"op": "stat"}, "expect_ok": True, "expect_data": {"total": 3, "last": "X-2"}},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    v_ok = run_grader(ws, [sc_ok])
    assert v_ok["passed"] is True, v_ok

    sc_slow = tmp_path / "sc_slow.json"
    sc_slow.write_text(
        json.dumps(
            {
                "task_id": "tp",
                "scenarios": [
                    {
                        "name": "too_slow",
                        "max_duration_ms": 10,
                        "steps": [{"request": {"op": "slow"}, "expect_ok": True}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    v_slow = run_grader(ws, [sc_slow])
    assert v_slow["passed"] is False
    assert v_slow["failures"][0]["step_index"] == -2
    assert v_slow["failures"][0]["expected"] == "<= 10ms"


def test_snapshot_includes_prior_task_prompts(tmp_path: Path) -> None:
    cfg = RunConfig(
        experiment_id="exp-prior-snap",
        suite_id="exp01-b2b-py",
        path_id="path-a",
        run_id="run-01",
        task_id="task_03",
        prior_task_ids=("task_01", "task_02"),
        runs_root=tmp_path / "runs",
        mock=True,
    )
    snap = write_immutable_snapshot(cfg, "abc1234", False)
    for tid in ("task_01", "task_02", "task_03"):
        assert (snap / "tasks" / f"{tid}.md").exists()
        assert (snap / "scenarios" / f"{tid}.json").exists()


def test_export_code_snapshot_excludes_git_and_bytecode_and_removes_stale(tmp_path: Path) -> None:
    ws = materialize_workspace(tmp_path / "src_ws", branch_name="main")
    pkg = ws / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "__pycache__").mkdir()
    (pkg / "__pycache__" / "mod.cpython-313.pyc").write_bytes(b"pyc")
    (pkg / "old.py").write_text("OLD = 1\n", encoding="utf-8")
    (ws / ".pytest_cache").mkdir()
    (ws / ".pytest_cache" / "README.md").write_text("cache\n", encoding="utf-8")

    dest = tmp_path / "runs" / "experiments" / "exp-x" / "code" / "path-a" / "run-01"
    export_code_snapshot(ws, dest)

    assert (dest / "b2b_retail" / "__init__.py").exists()
    assert (dest / "b2b_retail" / "old.py").exists()
    assert not (dest / ".git").exists()
    assert not (dest / "b2b_retail" / "__pycache__").exists()
    assert not (dest / ".pytest_cache").exists()
    assert not list(dest.rglob("*.pyc"))

    # Remove old.py from workspace and re-export; stale file must disappear.
    (pkg / "old.py").unlink()
    export_code_snapshot(ws, dest)
    assert not (dest / "b2b_retail" / "old.py").exists()
    assert (dest / "b2b_retail" / "__init__.py").exists()


def test_generate_report_lists_code_links_not_run_branches(tmp_path: Path) -> None:
    exp_dir = tmp_path / "runs" / "experiments" / "exp-code-links"
    (exp_dir / "code" / "path-a" / "run-01").mkdir(parents=True)
    (exp_dir / "code" / "path-b" / "run-01").mkdir(parents=True)
    rec = {
        "experiment_id": "exp-code-links",
        "suite_id": "exp01-b2b-py",
        "path_id": "path-a",
        "run_id": "run-01",
        "task_id": "task_01",
        "branch_name": "legacy/branch/name",
        "harness_commit": "abc1234",
        "harness_dirty": False,
        "provider": "mock",
        "model": "mock",
        "temperature": 0.0,
        "cost": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "iterations": 1, "failed_iterations": 0, "total_tool_calls": 1, "tool_calls_by_name": {"write_file": 1}, "wall_clock_s": 0.1},
        "functional": {"passed": True, "first_try_pass": True, "total_failed_scenario_runs": 0, "total_prior_regression_runs": 0, "invariant_violations_count": 0},
        "structural": {"files_count": 1, "loc_total": 10, "max_file_loc": 10, "largest_file": "a.py", "max_function_loc": 5, "avg_cc": 1.0, "max_cc": 1, "functions_over_cc_10": 0, "mi_avg": 80.0, "mi_min": 80.0, "duplicate_blocks_count": 0, "duplicated_lines_ratio": 0.0, "cross_module_private_accesses": 0, "import_cycles_count": 0},
        "fitness": {"fitness_passed_count": 7, "fitness_failed_count": 0, "layers_present": [], "hexagonal_conformance": False, "layer_violations_count": 0},
        "iteration_history": [{"iteration": 1, "passed": True, "scenarios_passed": 1, "scenarios_total": 1}],
    }
    (exp_dir / "run-log.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")

    out = generate_report(tmp_path / "runs", "exp-code-links")
    text = out.read_text(encoding="utf-8")
    assert "**Generated code:**" in text
    assert "[`path-a/run-01`](code/path-a/run-01/)" in text
    assert "[`path-b/run-01`](code/path-b/run-01/)" in text
    assert "**Run branches:**" not in text
