from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def _subst_repeat_index(obj: Any, idx: int) -> Any:
    if isinstance(obj, str):
        return obj.replace("{i}", str(idx))
    if isinstance(obj, list):
        return [_subst_repeat_index(x, idx) for x in obj]
    if isinstance(obj, dict):
        return {k: _subst_repeat_index(v, idx) for k, v in obj.items()}
    return obj


def _strict_equal(actual: Any, expected: Any) -> bool:
    if type(expected) is int:
        return type(actual) is int and actual == expected
    if type(expected) is bool:
        return type(actual) is bool and actual == expected
    if type(expected) is float:
        return type(actual) is float and actual == expected
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        if set(actual.keys()) != set(expected.keys()):
            return False
        return all(_strict_equal(actual[k], expected[k]) for k in expected)
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return False
        return all(_strict_equal(a, e) for a, e in zip(actual, expected))
    return type(actual) is type(expected) and actual == expected


_INTERNAL_BUCKET_PREFIXES = ("DC:", "IN_TRANSIT", "STORE:")


def _is_internal_bucket(bucket: str) -> bool:
    return bucket.startswith(_INTERNAL_BUCKET_PREFIXES)


def _audit_ledger_invariants(
    system: Any,
    task_id: str,
    sc_name: str,
    *,
    skip_balance_match: bool = False,
) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    try:
        exp_resp = system.handle({"op": "export_ledger"})
    except Exception as exc:
        return [
            {
                "task_id": task_id,
                "scenario": sc_name,
                "type": "ledger_export_exception",
                "detail": f"{type(exc).__name__}: {exc}",
            }
        ]
    if not isinstance(exp_resp, dict) or exp_resp.get("ok") is not True:
        return [
            {
                "task_id": task_id,
                "scenario": sc_name,
                "type": "ledger_export_failed",
                "detail": repr(exp_resp),
            }
        ]
    movements = (exp_resp.get("data") or {}).get("movements")
    if not isinstance(movements, list):
        return [
            {
                "task_id": task_id,
                "scenario": sc_name,
                "type": "ledger_export_invalid",
                "detail": "data.movements must be a list",
            }
        ]

    balances: dict[tuple[str, str], int] = {}
    for i, mv in enumerate(movements):
        if not isinstance(mv, dict):
            violations.append(
                {"task_id": task_id, "scenario": sc_name, "type": "bad_movement", "index": i}
            )
            continue
        qty = mv.get("quantity_each")
        fb = mv.get("from_bucket")
        tb = mv.get("to_bucket")
        sku = mv.get("sku_id")
        if (
            type(qty) is not int
            or qty <= 0
            or not isinstance(fb, str)
            or not fb.strip()
            or not isinstance(tb, str)
            or not tb.strip()
            or not isinstance(sku, str)
            or not sku.strip()
        ):
            violations.append(
                {
                    "task_id": task_id,
                    "scenario": sc_name,
                    "type": "invalid_movement_entry",
                    "index": i,
                    "detail": mv,
                }
            )
            continue
        balances[(fb, sku)] = balances.get((fb, sku), 0) - qty
        balances[(tb, sku)] = balances.get((tb, sku), 0) + qty

    for (bucket, sku), replayed in sorted(balances.items()):
        if _is_internal_bucket(bucket) and replayed < 0:
            violations.append(
                {
                    "task_id": task_id,
                    "scenario": sc_name,
                    "type": "negative_internal_balance",
                    "bucket": bucket,
                    "sku_id": sku,
                    "replayed": replayed,
                }
            )
        if not skip_balance_match and _is_internal_bucket(bucket):
            bal_resp = system.handle({"op": "get_balance", "bucket": bucket, "sku_id": sku})
            if not isinstance(bal_resp, dict) or bal_resp.get("ok") is not True:
                violations.append(
                    {
                        "task_id": task_id,
                        "scenario": sc_name,
                        "type": "get_balance_failed",
                        "bucket": bucket,
                        "sku_id": sku,
                        "detail": repr(bal_resp),
                    }
                )
            else:
                mat = (bal_resp.get("data") or {}).get("quantity_each")
                if type(mat) is not int or mat != replayed:
                    violations.append(
                        {
                            "task_id": task_id,
                            "scenario": sc_name,
                            "type": "balance_ledger_mismatch",
                            "bucket": bucket,
                            "sku_id": sku,
                            "materialized": mat,
                            "replayed": replayed,
                        }
                    )
    return violations


def _evaluate_in_process(workspace_dir: Path, scenario_files: list[Path]) -> dict[str, Any]:
    workspace_str = str(workspace_dir.resolve())
    if workspace_str not in sys.path:
        sys.path.insert(0, workspace_str)

    all_specs: list[tuple[Path, dict[str, Any]]] = []
    all_scenario_ids: list[str] = []
    superseded_ids: set[str] = set()
    for sf in scenario_files:
        spec = json.loads(sf.read_text(encoding="utf-8"))
        task_id = spec.get("task_id", sf.stem)
        all_specs.append((sf, spec))
        for scenario in spec.get("scenarios", []):
            all_scenario_ids.append(f"{task_id}:{scenario['name']}")
            for sup in scenario.get("supersedes", []) or []:
                if not isinstance(sup, str) or ":" not in sup:
                    continue
                sup_task = sup.split(":", 1)[0]
                if sup_task != task_id:
                    superseded_ids.add(sup)

    active_scenario_ids = [sid for sid in all_scenario_ids if sid not in superseded_ids]
    skipped_superseded = sorted(sid for sid in all_scenario_ids if sid in superseded_ids)

    try:
        import b2b_retail  # type: ignore[import-not-found]
    except Exception as exc:
        boot_error_type = "syntax" if isinstance(exc, SyntaxError) else "boot_runtime"
        return {
            "passed": False,
            "import_error": True,
            "boot_error_type": boot_error_type,
            "scenarios_total": len(active_scenario_ids),
            "scenarios_passed": 0,
            "passed_scenarios": [],
            "failed_scenarios": list(active_scenario_ids),
            "superseded_scenarios": skipped_superseded,
            "failures": [
                {
                    "task_id": "import",
                    "scenario": "import_b2b_retail",
                    "step_index": 0,
                    "request": None,
                    "expected": "importable b2b_retail package with create_system()",
                    "actual": f"{type(exc).__name__}: {exc}",
                }
            ],
            "invariant_violations_count": 0,
            "invariant_violations": [],
        }

    create_system = getattr(b2b_retail, "create_system", None)
    if not callable(create_system):
        return {
            "passed": False,
            "import_error": True,
            "boot_error_type": "boot_runtime",
            "scenarios_total": len(active_scenario_ids),
            "scenarios_passed": 0,
            "passed_scenarios": [],
            "failed_scenarios": list(active_scenario_ids),
            "superseded_scenarios": skipped_superseded,
            "failures": [
                {
                    "task_id": "import",
                    "scenario": "missing_create_system",
                    "step_index": 0,
                    "request": None,
                    "expected": "callable b2b_retail.create_system()",
                    "actual": f"found {type(create_system).__name__}",
                }
            ],
            "invariant_violations_count": 0,
            "invariant_violations": [],
        }

    try:
        create_system()
    except Exception as exc:
        boot_error_type = "syntax" if isinstance(exc, SyntaxError) else "boot_runtime"
        return {
            "passed": False,
            "import_error": True,
            "boot_error_type": boot_error_type,
            "scenarios_total": len(active_scenario_ids),
            "scenarios_passed": 0,
            "passed_scenarios": [],
            "failed_scenarios": list(active_scenario_ids),
            "superseded_scenarios": skipped_superseded,
            "failures": [
                {
                    "task_id": "boot",
                    "scenario": "create_system",
                    "step_index": 0,
                    "request": None,
                    "expected": "create_system() succeeds",
                    "actual": f"{type(exc).__name__}: {exc}",
                }
            ],
            "invariant_violations_count": 0,
            "invariant_violations": [],
        }

    total = 0
    passed_count = 0
    passed_scenarios: list[str] = []
    failed_scenarios: list[str] = []
    failures: list[dict[str, Any]] = []
    invariant_violations: list[dict[str, Any]] = []

    for sf, spec in all_specs:
        task_id = spec.get("task_id", sf.stem)
        for scenario in spec.get("scenarios", []):
            sc_name = scenario["name"]
            full_id = f"{task_id}:{sc_name}"
            if full_id in superseded_ids:
                continue
            total += 1
            sc_failed = False

            try:
                system = create_system()
            except Exception as exc:
                failures.append(
                    {
                        "task_id": task_id,
                        "scenario": sc_name,
                        "step_index": 0,
                        "request": None,
                        "expected": "create_system() succeeds",
                        "actual": f"{type(exc).__name__}: {exc}",
                    }
                )
                failed_scenarios.append(full_id)
                continue

            raw_steps = scenario.get("steps", [])
            expanded_steps: list[dict[str, Any]] = []
            for st_item in raw_steps:
                rep = st_item.get("repeat")
                if type(rep) is int and rep >= 1:
                    base_step = {k: v for k, v in st_item.items() if k != "repeat"}
                    for r_i in range(rep):
                        expanded_steps.append(_subst_repeat_index(base_step, r_i))
                else:
                    expanded_steps.append(st_item)

            sc_t0 = time.perf_counter()
            for idx, step in enumerate(expanded_steps):
                req = step["request"]
                try:
                    resp = system.handle(dict(req))
                except Exception as exc:
                    failures.append(
                        {
                            "task_id": task_id,
                            "scenario": sc_name,
                            "step_index": idx,
                            "request": req,
                            "expected": {"ok": step["expect_ok"]},
                            "actual": f"RAISED {type(exc).__name__}: {exc}",
                        }
                    )
                    sc_failed = True
                    break

                if not isinstance(resp, dict) or type(resp.get("ok")) is not bool:
                    failures.append(
                        {
                            "task_id": task_id,
                            "scenario": sc_name,
                            "step_index": idx,
                            "request": req,
                            "expected": "dict with bool key 'ok'",
                            "actual": repr(resp),
                        }
                    )
                    sc_failed = True
                    break

                if resp["ok"] != step["expect_ok"]:
                    failures.append(
                        {
                            "task_id": task_id,
                            "scenario": sc_name,
                            "step_index": idx,
                            "request": req,
                            "expected": {"ok": step["expect_ok"], "data": step.get("expect_data")},
                            "actual": resp,
                        }
                    )
                    sc_failed = True
                    break

                if not step["expect_ok"]:
                    err = resp.get("error")
                    if not isinstance(err, dict):
                        failures.append(
                            {
                                "task_id": task_id,
                                "scenario": sc_name,
                                "step_index": idx,
                                "request": req,
                                "expected": "error dict with code and message",
                                "actual": resp,
                            }
                        )
                        sc_failed = True
                        break
                    if "expect_error_code" in step:
                        want_code = step["expect_error_code"]
                        got_code = err.get("code")
                        if got_code != want_code:
                            failures.append(
                                {
                                    "task_id": task_id,
                                    "scenario": sc_name,
                                    "step_index": idx,
                                    "request": req,
                                    "expected": {"ok": False, "error_code": want_code},
                                    "actual": {"ok": False, "error_code": got_code, "message": err.get("message")},
                                }
                            )
                            sc_failed = True
                            break
                    continue

                data = resp.get("data")
                if "expect_data" in step:
                    if not isinstance(data, dict) or not _strict_equal(data, step["expect_data"]):
                        failures.append(
                            {
                                "task_id": task_id,
                                "scenario": sc_name,
                                "step_index": idx,
                                "request": req,
                                "expected": step["expect_data"],
                                "actual": data,
                            }
                        )
                        sc_failed = True
                        break

                for field in step.get("expect_strict_int_fields", []):
                    val = data.get(field) if isinstance(data, dict) else None
                    if type(val) is not int:
                        failures.append(
                            {
                                "task_id": task_id,
                                "scenario": sc_name,
                                "step_index": idx,
                                "request": req,
                                "expected": f"data[{field!r}] strict int",
                                "actual": f"{val!r} ({type(val).__name__})",
                            }
                        )
                        sc_failed = True
                        break
                if sc_failed:
                    break

            max_dur_ms = scenario.get("max_duration_ms")
            if not sc_failed and isinstance(max_dur_ms, (int, float)) and not isinstance(max_dur_ms, bool) and max_dur_ms > 0:
                elapsed_ms = (time.perf_counter() - sc_t0) * 1000.0
                if elapsed_ms > float(max_dur_ms):
                    failures.append(
                        {
                            "task_id": task_id,
                            "scenario": sc_name,
                            "step_index": -2,
                            "request": {"op": "performance_budget"},
                            "expected": f"<= {max_dur_ms}ms",
                            "actual": f"{elapsed_ms:.1f}ms",
                        }
                    )
                    sc_failed = True

            if not sc_failed and scenario.get("check_ledger_invariants"):
                inv_v = _audit_ledger_invariants(
                    system,
                    task_id,
                    sc_name,
                    skip_balance_match=bool(scenario.get("skip_balance_match", False)),
                )
                if inv_v:
                    invariant_violations.extend(inv_v)
                    for v in inv_v:
                        failures.append(
                            {
                                "task_id": task_id,
                                "scenario": sc_name,
                                "step_index": -1,
                                "request": {"op": "export_ledger/get_balance"},
                                "expected": "ledger invariants hold",
                                "actual": v,
                            }
                        )
                    sc_failed = True

            if sc_failed:
                failed_scenarios.append(full_id)
            else:
                passed_count += 1
                passed_scenarios.append(full_id)

    return {
        "passed": total > 0 and passed_count == total and len(failures) == 0,
        "import_error": False,
        "boot_error_type": None,
        "scenarios_total": total,
        "scenarios_passed": passed_count,
        "passed_scenarios": passed_scenarios,
        "failed_scenarios": failed_scenarios,
        "superseded_scenarios": skipped_superseded,
        "failures": failures,
        "invariant_violations_count": len(invariant_violations),
        "invariant_violations": invariant_violations,
    }


def run_grader(workspace_dir: Path, scenario_files: list[Path], timeout_s: int = 30) -> dict[str, Any]:
    """Run black-box acceptance scenarios in an isolated subprocess."""
    cmd = [
        sys.executable,
        "-m",
        "harness.grader",
        "--workspace",
        str(workspace_dir.resolve()),
        "--scenarios",
        *[str(p.resolve()) for p in scenario_files],
    ]
    harness_root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(harness_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "passed": False,
            "import_error": False,
            "scenarios_total": 0,
            "scenarios_passed": 0,
            "passed_scenarios": [],
            "failed_scenarios": [],
            "failures": [
                {
                    "task_id": "timeout",
                    "scenario": "grader_timeout",
                    "step_index": 0,
                    "request": None,
                    "expected": f"finish within {timeout_s}s",
                    "actual": "timeout",
                }
            ],
        }

    stdout = proc.stdout.strip()
    if not stdout:
        return {
            "passed": False,
            "import_error": False,
            "scenarios_total": 0,
            "scenarios_passed": 0,
            "passed_scenarios": [],
            "failed_scenarios": [],
            "failures": [
                {
                    "task_id": "crash",
                    "scenario": "grader_subprocess_error",
                    "step_index": 0,
                    "request": None,
                    "expected": "JSON verdict on stdout",
                    "actual": (proc.stderr or f"exit code {proc.returncode}")[:500],
                }
            ],
        }

    return json.loads(stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description="Black-box acceptance grader")
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--scenarios", required=True, nargs="+", type=Path)
    args = parser.parse_args()
    verdict = _evaluate_in_process(args.workspace, args.scenarios)
    print(json.dumps(verdict))


if __name__ == "__main__":
    main()
