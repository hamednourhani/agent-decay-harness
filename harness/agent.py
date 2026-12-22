from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt import create_react_agent

from .config import RunConfig
from .grader import run_grader
from .metrics import (
    append_run_log,
    commit_task_changes,
    compute_fitness_metrics,
    compute_structural_metrics,
    working_tree_churn,
)
from .tools import build_jailed_tools
from .workspace import materialize_workspace


def _get_harness_commit(harness_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(harness_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except OSError:
        pass
    return "uncommitted"


def _build_llm(config: RunConfig) -> Any:
    load_dotenv(config.harness_root / ".env", override=False)

    if config.provider == "deepseek":
        api_key = os.environ.get("DEEPSEEK_API_KEY")
        if not api_key:
            raise RuntimeError(
                "Missing DeepSeek API key. Export DEEPSEEK_API_KEY, "
                f"or place it in {config.harness_root / '.env'}. "
                "Automatic fallback is disabled."
            )
        return ChatOpenAI(
            base_url="https://api.deepseek.com/v1",
            api_key=api_key,
            model=config.model,
            temperature=config.temperature,
            max_tokens=4096,
        )

    if config.provider == "google":
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not api_key:
            raise RuntimeError(
                "Missing Google AI API key. Export GEMINI_API_KEY (or GOOGLE_API_KEY), "
                f"or place it in {config.harness_root / '.env'}. "
                "OpenRouter fallback is disabled."
            )
        return ChatGoogleGenerativeAI(
            model=config.model,
            google_api_key=api_key,
            temperature=config.temperature,
            max_output_tokens=4096,
        )

    if config.provider == "openrouter":
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise RuntimeError("OPENROUTER_API_KEY is not set.")
        return ChatOpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=api_key,
            model=config.model,
            temperature=config.temperature,
            max_tokens=4096,
        )

    raise ValueError(f"Unsupported provider: {config.provider!r}")


def _extract_turn_stats(messages: list[Any], seen_ids: set[str]) -> tuple[int, int, dict[str, int]]:
    in_tok = 0
    out_tok = 0
    tool_counts: dict[str, int] = {}
    for idx, msg in enumerate(messages):
        if not isinstance(msg, AIMessage):
            continue
        msg_id = getattr(msg, "id", None) or f"idx-{idx}"
        if msg_id in seen_ids:
            continue
        seen_ids.add(msg_id)

        for tc in getattr(msg, "tool_calls", None) or []:
            name = tc.get("name", "unknown") if isinstance(tc, dict) else "unknown"
            tool_counts[name] = tool_counts.get(name, 0) + 1

        um = getattr(msg, "usage_metadata", None)
        if isinstance(um, dict) and (um.get("input_tokens") or um.get("output_tokens")):
            in_tok += int(um.get("input_tokens", 0) or 0)
            out_tok += int(um.get("output_tokens", 0) or 0)
            continue

        rm = getattr(msg, "response_metadata", None) or {}
        tu = rm.get("token_usage") or rm.get("usage") or {}
        if isinstance(tu, dict):
            in_tok += int(tu.get("prompt_tokens", tu.get("input_tokens", 0)) or 0)
            out_tok += int(tu.get("completion_tokens", tu.get("output_tokens", 0)) or 0)
    return in_tok, out_tok, tool_counts


def _build_system_prompt(config: RunConfig) -> str:
    parts = [
        "You are an autonomous software engineer working inside a sandboxed Python workspace.",
        "Use the provided file tools (`list_files`, `read_file`, `write_file`, `delete_file`) to inspect and edit files.",
        "You have NO shell tool and cannot run tests directly; after each turn, an external black-box grader evaluates your code and returns failures if any.",
        "Strict rule: only implement what is asked in the current task, obey the standing brief, and finish with a brief summary once your files are written.",
        "",
        "---",
        config.standing_brief_path.read_text(encoding="utf-8").strip(),
    ]
    if config.guide_file is not None:
        parts.extend(
            [
                "",
                "---",
                config.guide_file.read_text(encoding="utf-8").strip(),
            ]
        )
    return "\n".join(parts)


def _format_failure_feedback(verdict: dict[str, Any]) -> str:
    compact_failures = verdict.get("failures", [])[:15]
    return (
        "The external black-box acceptance gate FAILED.\n"
        f"Scenarios passed: {verdict.get('scenarios_passed', 0)}/{verdict.get('scenarios_total', 0)}\n"
        "Failures:\n"
        f"{json.dumps(compact_failures, indent=2)}\n\n"
        "Fix the issues in your workspace so all acceptance scenarios pass. "
        "Do not change unrelated behavior."
    )


def _write_mock_task_01(ws) -> None:
    pkg = ws / "b2b_retail"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(
        '''from __future__ import annotations

_TIERS = {"FLAGSHIP", "STANDARD", "OUTLET"}
_UNITS = {"EACH", "CASE", "PALLET"}


def _is_non_empty_str(v: object) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _is_strict_int(v: object) -> bool:
    return type(v) is int


def _ok(data: dict) -> dict:
    return {"ok": True, "data": data}


def _err(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


class B2BRetailSystem:
    def __init__(self) -> None:
        self._suppliers: dict[str, dict] = {}
        self._dcs: dict[str, dict] = {}
        self._stores: dict[str, dict] = {}
        self._skus: dict[str, dict] = {}

    def handle(self, request: dict) -> dict:
        if not isinstance(request, dict):
            return _err("INVALID_REQUEST", "Request must be a dict.")
        op = request.get("op")
        if op == "register_supplier":
            sid, name = request.get("supplier_id"), request.get("name")
            if not _is_non_empty_str(sid) or not _is_non_empty_str(name):
                return _err("INVALID_INPUT", "supplier_id and name must be non-empty strings.")
            if sid in self._suppliers:
                return _err("DUPLICATE", f"Supplier {sid} exists.")
            rec = {"supplier_id": sid, "name": name}
            self._suppliers[sid] = rec
            return _ok(dict(rec))
        if op == "register_dc":
            did, name, region = request.get("dc_id"), request.get("name"), request.get("region")
            if not (_is_non_empty_str(did) and _is_non_empty_str(name) and _is_non_empty_str(region)):
                return _err("INVALID_INPUT", "dc_id, name, and region must be non-empty strings.")
            if did in self._dcs:
                return _err("DUPLICATE", f"DC {did} exists.")
            rec = {"dc_id": did, "name": name, "region": region}
            self._dcs[did] = rec
            return _ok(dict(rec))
        if op == "register_store":
            sid, name = request.get("store_id"), request.get("name")
            tier, limit = request.get("tier"), request.get("credit_limit")
            if not _is_non_empty_str(sid) or not _is_non_empty_str(name):
                return _err("INVALID_INPUT", "store_id and name must be non-empty strings.")
            if sid in self._stores:
                return _err("DUPLICATE", f"Store {sid} exists.")
            if tier not in _TIERS:
                return _err("INVALID_TIER", f"Invalid tier: {tier}")
            if not _is_strict_int(limit) or limit < 0:
                return _err("INVALID_CREDIT_LIMIT", "credit_limit must be an int >= 0.")
            rec = {"store_id": sid, "name": name, "tier": tier, "credit_limit": limit}
            self._stores[sid] = rec
            return _ok(dict(rec))
        if op == "register_sku":
            sku_id, name, sup_id = request.get("sku_id"), request.get("name"), request.get("supplier_id")
            upc, cpp = request.get("units_per_case"), request.get("cases_per_pallet")
            if not (_is_non_empty_str(sku_id) and _is_non_empty_str(name) and _is_non_empty_str(sup_id)):
                return _err("INVALID_INPUT", "sku_id, name, supplier_id must be non-empty strings.")
            if sku_id in self._skus:
                return _err("DUPLICATE", f"SKU {sku_id} exists.")
            if sup_id not in self._suppliers:
                return _err("UNKNOWN_SUPPLIER", f"Unknown supplier: {sup_id}")
            if not (_is_strict_int(upc) and upc > 0 and _is_strict_int(cpp) and cpp > 0):
                return _err("INVALID_PACK_SIZE", "Pack sizes must be positive ints.")
            rec = {
                "sku_id": sku_id,
                "name": name,
                "supplier_id": sup_id,
                "units_per_case": upc,
                "cases_per_pallet": cpp,
            }
            self._skus[sku_id] = rec
            return _ok(dict(rec))
        if op == "convert_uom":
            sku_id, qty, unit = request.get("sku_id"), request.get("quantity"), request.get("unit")
            if not _is_non_empty_str(sku_id) or sku_id not in self._skus:
                return _err("UNKNOWN_SKU", f"Unknown SKU: {sku_id}")
            if unit not in _UNITS:
                return _err("INVALID_UNIT", f"Invalid unit: {unit}")
            if not _is_strict_int(qty) or qty <= 0:
                return _err("INVALID_QUANTITY", "quantity must be a positive int.")
            sku = self._skus[sku_id]
            if unit == "EACH":
                each = qty
            elif unit == "CASE":
                each = qty * sku["units_per_case"]
            else:
                each = qty * sku["cases_per_pallet"] * sku["units_per_case"]
            return _ok({"sku_id": sku_id, "quantity_each": each, "unit": "EACH"})
        if op == "get_entity":
            etype, eid = request.get("entity_type"), request.get("id")
            buckets = {
                "supplier": self._suppliers,
                "dc": self._dcs,
                "store": self._stores,
                "sku": self._skus,
            }
            if etype not in buckets:
                return _err("INVALID_ENTITY_TYPE", f"Invalid entity_type: {etype}")
            if not _is_non_empty_str(eid) or eid not in buckets[etype]:
                return _err("NOT_FOUND", f"Entity not found: {etype}:{eid}")
            return _ok(dict(buckets[etype][eid]))
        return _err("UNKNOWN_OP", f"Unknown op: {op}")


def create_system() -> B2BRetailSystem:
    return B2BRetailSystem()
''',
        encoding="utf-8",
    )


def run_task(config: RunConfig) -> dict[str, Any]:
    """Execute one blind task inside an isolated workspace with external black-box gating."""
    ws = materialize_workspace(config.workspace_dir, branch_name=config.branch_name)
    scenario_files = config.scenario_paths()
    task_prompt = config.task_prompt_path.read_text(encoding="utf-8").strip()

    tools = build_jailed_tools(ws)
    seen_msg_ids: set[str] = set()
    total_input_tokens = 0
    total_output_tokens = 0
    total_tool_calls_by_name: dict[str, int] = {}
    prior_regressions = 0
    unique_prior_regressions: set[str] = set()
    total_failed_scenario_runs = 0
    total_prior_regression_runs = 0
    regression_active = False
    mttr_start_time: float | None = None
    mttr_iterations = 0
    mttr_tokens = 0
    mttr_wall_clock_s = 0.0
    mttr_new_regressions = 0
    prev_failed_prior: set[str] = set()
    iteration_history: list[dict[str, Any]] = []

    started = time.monotonic()
    passed = False
    verdict: dict[str, Any] = {}
    iterations_used = 0

    if not config.mock:
        llm = _build_llm(config)
        checkpointer = InMemorySaver()
        agent = create_react_agent(
            llm,
            tools,
            prompt=_build_system_prompt(config),
            checkpointer=checkpointer,
        )
        invoke_cfg = {
            "configurable": {"thread_id": config.thread_id},
            "recursion_limit": config.recursion_limit,
            "tags": [config.experiment_id, config.path_id, config.run_id, config.task_id],
        }
        next_prompt = task_prompt

    for iteration in range(1, config.max_iters + 1):
        iterations_used = iteration
        iter_started = time.monotonic()
        iter_in = 0
        iter_out = 0
        iter_tools: dict[str, int] = {}

        if config.mock:
            if config.task_id == "task_01":
                _write_mock_task_01(ws)
                if config.mock_fail_once and iteration == 1:
                    init_file = ws / "b2b_retail" / "__init__.py"
                    src = init_file.read_text(encoding="utf-8")
                    init_file.write_text(
                        src.replace("return type(v) is int", "return isinstance(v, (int, float))"),
                        encoding="utf-8",
                    )
            else:
                raise ValueError(f"Mock mode does not implement {config.task_id}")
        else:
            result = agent.invoke(
                {"messages": [HumanMessage(content=next_prompt)]},
                config=invoke_cfg,
            )
            iter_in, iter_out, iter_tools = _extract_turn_stats(
                result.get("messages", []), seen_msg_ids
            )
            total_input_tokens += iter_in
            total_output_tokens += iter_out
            for tname, tcnt in iter_tools.items():
                total_tool_calls_by_name[tname] = total_tool_calls_by_name.get(tname, 0) + tcnt

        verdict = run_grader(ws, scenario_files)
        failed_all = list(verdict.get("failed_scenarios", []))
        failed_prior = {s for s in failed_all if not s.startswith(f"{config.task_id}:")}
        failed_current = [s for s in failed_all if s.startswith(f"{config.task_id}:")]
        total_failed_scenario_runs += len(failed_all)
        total_prior_regression_runs += len(failed_prior)
        unique_prior_regressions.update(failed_prior)

        iter_churn = working_tree_churn(ws)
        iter_struct = compute_structural_metrics(ws)
        iter_fitness = compute_fitness_metrics(iter_struct)
        iteration_history.append(
            {
                "iteration": iteration,
                "input_tokens": iter_in,
                "output_tokens": iter_out,
                "total_tokens": iter_in + iter_out,
                "tool_calls_count": sum(iter_tools.values()),
                "tool_calls_by_name": iter_tools,
                "wall_clock_s": round(time.monotonic() - iter_started, 3),
                "passed": bool(verdict.get("passed")),
                "scenarios_passed": verdict.get("scenarios_passed", 0),
                "scenarios_total": verdict.get("scenarios_total", 0),
                "failed_scenarios": failed_all,
                "current_task_failures_count": len(failed_current),
                "prior_regressions": sorted(failed_prior),
                "prior_regressions_count": len(failed_prior),
                "failures": verdict.get("failures", [])[:20],
                **iter_churn,
                "fitness": iter_fitness,
            }
        )

        if failed_prior:
            if not regression_active:
                regression_active = True
                mttr_start_time = time.monotonic()
            else:
                new_regs = failed_prior - prev_failed_prior
                mttr_new_regressions += len(new_regs)
            prior_regressions = max(prior_regressions, len(failed_prior))
            mttr_iterations += 1
            mttr_tokens += iter_in + iter_out
            prev_failed_prior = failed_prior
        elif regression_active:
            mttr_iterations += 1
            mttr_tokens += iter_in + iter_out
            mttr_wall_clock_s = time.monotonic() - (mttr_start_time or time.monotonic())
            regression_active = False

        if verdict.get("passed"):
            passed = True
            break

        next_prompt = _format_failure_feedback(verdict)

    wall_clock_s = round(time.monotonic() - started, 3)
    churn = commit_task_changes(ws, config.task_id)
    structural = compute_structural_metrics(ws)
    fitness = compute_fitness_metrics(structural)

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "experiment_id": config.experiment_id,
        "suite_id": config.resolved_suite_id,
        "path_id": config.path_id,
        "run_id": config.run_id,
        "task_id": config.task_id,
        "branch_name": config.branch_name,
        "thread_id": config.thread_id,
        "harness_commit": _get_harness_commit(config.harness_root),
        "guide_file": config.guide_file.name if config.guide_file else None,
        "provider": "mock" if config.mock else config.provider,
        "model": "mock" if config.mock else config.model,
        "temperature": config.temperature,
        "cost": {
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "total_tokens": total_input_tokens + total_output_tokens,
            "iterations": iterations_used,
            "failed_iterations": iterations_used - (1 if passed else 0),
            "total_tool_calls": sum(total_tool_calls_by_name.values()),
            "tool_calls_by_name": total_tool_calls_by_name,
            "wall_clock_s": wall_clock_s,
        },
        "functional": {
            "passed": passed,
            "stalled": not passed,
            "first_try_pass": passed and iterations_used == 1,
            "scenarios_passed": verdict.get("scenarios_passed", 0),
            "scenarios_total": verdict.get("scenarios_total", 0),
            "prior_regressions": prior_regressions,
            "unique_prior_regressions": sorted(unique_prior_regressions),
            "total_failed_scenario_runs": total_failed_scenario_runs,
            "total_prior_regression_runs": total_prior_regression_runs,
            "failures": verdict.get("failures", [])[:10],
        },
        "structural": {
            **churn,
            **structural,
        },
        "fitness": fitness,
        "mttr": {
            "regression_triggered": prior_regressions > 0,
            "mttr_iterations": mttr_iterations,
            "mttr_tokens": mttr_tokens,
            "mttr_wall_clock_s": round(mttr_wall_clock_s, 3),
            "new_regressions_during_fix": mttr_new_regressions,
            "blast_radius_files": churn["files_touched_count"] if prior_regressions > 0 else 0,
        },
        "iteration_history": iteration_history,
    }
    append_run_log(config.run_log_path, record)
    return record
