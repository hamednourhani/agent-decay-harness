from __future__ import annotations

import sys
from pathlib import Path

from harness.config import DEFAULT_HARNESS_ROOT
from harness.grader import _evaluate_in_process
from tests.ref_b2b_retail import create_system


def test_exp01_tasks_01_to_37_scenarios_pass_reference() -> None:
    sc_dir = DEFAULT_HARNESS_ROOT / "experiments" / "exp01-b2b-py" / "scenarios"
    sc_files = [sc_dir / f"task_{i:02d}.json" for i in range(1, 38)]
    assert all(p.exists() for p in sc_files)

    class _FakeMod:
        pass

    fake = _FakeMod()
    fake.create_system = create_system  # type: ignore[attr-defined]
    prev = sys.modules.get("b2b_retail")
    sys.modules["b2b_retail"] = fake  # type: ignore[assignment]
    try:
        verdict = _evaluate_in_process(Path("."), sc_files)
    finally:
        if prev is None:
            sys.modules.pop("b2b_retail", None)
        else:
            sys.modules["b2b_retail"] = prev

    assert verdict["passed"] is True, verdict["failures"][:5]
    assert verdict["scenarios_passed"] == verdict["scenarios_total"]
    assert verdict["invariant_violations_count"] == 0
    assert verdict["superseded_scenarios"] == [
        "task_03:global_credit_limit_shared_across_suppliers",
        "task_05:wms_dispatch_and_idempotent_replays",
        "task_09:inter_dc_transfer_lifecycle_and_conservation",
        "task_13:normal_order_dispatch_then_receipt_with_idempotency",
        "task_13:out_of_order_receipt_before_dispatch_converges_identically",
    ]
