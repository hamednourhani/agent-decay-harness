from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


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


def _evaluate_in_process(workspace_dir: Path, scenario_files: list[Path]) -> dict[str, Any]:
    workspace_str = str(workspace_dir.resolve())
    if workspace_str not in sys.path:
        sys.path.insert(0, workspace_str)

    try:
        import b2b_retail  # type: ignore[import-not-found]
    except Exception as exc:
        return {
            "passed": False,
            "scenarios_total": 0,
            "scenarios_passed": 0,
            "passed_scenarios": [],
            "failed_scenarios": [],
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
        }

    create_system = getattr(b2b_retail, "create_system", None)
    if not callable(create_system):
        return {
            "passed": False,
            "scenarios_total": 0,
            "scenarios_passed": 0,
            "passed_scenarios": [],
            "failed_scenarios": [],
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
        }

    total = 0
    passed_count = 0
    passed_scenarios: list[str] = []
    failed_scenarios: list[str] = []
    failures: list[dict[str, Any]] = []

    for sf in scenario_files:
        spec = json.loads(sf.read_text(encoding="utf-8"))
        task_id = spec.get("task_id", sf.stem)
        for scenario in spec.get("scenarios", []):
            total += 1
            sc_name = scenario["name"]
            full_id = f"{task_id}:{sc_name}"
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

            for idx, step in enumerate(scenario.get("steps", [])):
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

            if sc_failed:
                failed_scenarios.append(full_id)
            else:
                passed_count += 1
                passed_scenarios.append(full_id)

    return {
        "passed": total > 0 and passed_count == total and len(failures) == 0,
        "scenarios_total": total,
        "scenarios_passed": passed_count,
        "passed_scenarios": passed_scenarios,
        "failed_scenarios": failed_scenarios,
        "failures": failures,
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
