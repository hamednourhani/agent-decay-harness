from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from harness.agent import _build_llm, _write_mock_task_01, run_task
from harness.config import DEFAULT_HARNESS_ROOT, RunConfig
from harness.grader import run_grader
from harness.metrics import (
    commit_task_changes,
    compute_fitness_metrics,
    compute_structural_metrics,
)
from harness.tools import build_jailed_tools
from harness.workspace import materialize_workspace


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
    assert record["branch_name"] == "exp01-b2b-py-mock/path-b/run-01"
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
    assert branch == "exp01-b2b-py-mock/path-b/run-01"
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
        "guide_file",
        "provider",
        "iteration_history",
    ):
        assert key in parsed
    assert parsed["guide_file"] is None
    assert len(parsed["iteration_history"]) == 1
    assert parsed["iteration_history"][0]["passed"] is True
    assert "fitness" in parsed["iteration_history"][0]
    assert parsed["functional"]["first_try_pass"] is True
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
