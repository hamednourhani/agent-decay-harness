from __future__ import annotations

import shutil
from pathlib import Path

from harness.config import DEFAULT_HARNESS_ROOT
from harness.grader import run_grader


def test_exp01_tasks_01_to_24_scenarios_pass_reference(tmp_path: Path) -> None:
    ws = tmp_path / "ref_ws_24"
    src_pkg = DEFAULT_HARNESS_ROOT / "tests" / "ref_b2b_retail"
    shutil.copytree(src_pkg, ws / "b2b_retail", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    sc_dir = DEFAULT_HARNESS_ROOT / "experiments" / "exp01-b2b-py" / "scenarios"
    files = [sc_dir / f"task_{i:02d}.json" for i in range(1, 25)]
    verdict = run_grader(ws, files)
    assert verdict["passed"] is True, verdict
    assert verdict["scenarios_passed"] == verdict["scenarios_total"]
    assert verdict["superseded_scenarios"] == ["task_03:global_credit_limit_shared_across_suppliers"]
    assert verdict["invariant_violations_count"] == 0
