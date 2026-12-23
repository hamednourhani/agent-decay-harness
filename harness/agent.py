from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt import create_react_agent

from .config import RunConfig, compute_cost_usd
from .grader import run_grader
from .metrics import (
    append_run_log,
    commit_task_changes,
    compute_fitness_metrics,
    compute_structural_metrics,
    load_fitness_config,
    working_tree_churn,
)
from .report import generate_report
from .snapshot import write_immutable_snapshot
from .tools import build_jailed_tools, run_smoke_check
from .workspace import export_code_snapshot, materialize_workspace


def _get_harness_git_state(harness_root: Path) -> tuple[str, bool]:
    commit = "uncommitted"
    dirty = True
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(harness_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            commit = proc.stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(harness_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if status.returncode == 0:
            dirty = bool(status.stdout.strip())
    except OSError:
        pass
    return commit, dirty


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
            max_tokens=config.max_tokens,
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
            max_output_tokens=config.max_tokens,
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
            max_tokens=config.max_tokens,
        )

    raise ValueError(f"Unsupported provider: {config.provider!r}")


def _extract_turn_stats(messages: list[Any], seen_ids: set[str]) -> dict[str, Any]:
    in_tok = 0
    out_tok = 0
    cached_in_tok = 0
    uncached_in_tok = 0
    reasoning_tok = 0
    truncated_count = 0
    smoke_check_failures = 0
    tool_counts: dict[str, int] = {}
    response_models: set[str] = set()
    system_fingerprints: set[str] = set()

    for idx, msg in enumerate(messages):
        if isinstance(msg, ToolMessage):
            msg_id = getattr(msg, "id", None) or f"tool-idx-{idx}"
            if msg_id in seen_ids:
                continue
            seen_ids.add(msg_id)
            if getattr(msg, "name", None) == "smoke_check":
                content = getattr(msg, "content", "")
                if isinstance(content, str) and content.startswith("ERROR:"):
                    smoke_check_failures += 1
            continue

        if not isinstance(msg, AIMessage):
            continue
        msg_id = getattr(msg, "id", None) or f"ai-idx-{idx}"
        if msg_id in seen_ids:
            continue
        seen_ids.add(msg_id)

        for tc in getattr(msg, "tool_calls", None) or []:
            name = tc.get("name", "unknown") if isinstance(tc, dict) else "unknown"
            tool_counts[name] = tool_counts.get(name, 0) + 1

        rm = getattr(msg, "response_metadata", None) or {}
        if rm.get("finish_reason") in {"length", "max_tokens", "MAX_TOKENS"}:
            truncated_count += 1
        resp_model = rm.get("model_name") or rm.get("model")
        if isinstance(resp_model, str) and resp_model.strip():
            response_models.add(resp_model.strip())
        sys_fp = rm.get("system_fingerprint")
        if isinstance(sys_fp, str) and sys_fp.strip():
            system_fingerprints.add(sys_fp.strip())

        tu = rm.get("token_usage") or rm.get("usage") or {}
        if not isinstance(tu, dict):
            tu = {}
        um = getattr(msg, "usage_metadata", None)
        if not isinstance(um, dict):
            um = {}

        msg_in = int(um.get("input_tokens") or tu.get("prompt_tokens") or tu.get("input_tokens") or 0)
        msg_out = int(um.get("output_tokens") or tu.get("completion_tokens") or tu.get("output_tokens") or 0)

        in_details = um.get("input_token_details") if isinstance(um.get("input_token_details"), dict) else {}
        pt_details = tu.get("prompt_tokens_details") if isinstance(tu.get("prompt_tokens_details"), dict) else {}
        out_details = um.get("output_token_details") if isinstance(um.get("output_token_details"), dict) else {}
        ct_details = tu.get("completion_tokens_details") if isinstance(tu.get("completion_tokens_details"), dict) else {}

        msg_cached = int(
            in_details.get("cache_read")
            or tu.get("prompt_cache_hit_tokens")
            or pt_details.get("cached_tokens")
            or 0
        )
        if "prompt_cache_miss_tokens" in tu and tu.get("prompt_cache_miss_tokens") is not None:
            msg_uncached = int(tu.get("prompt_cache_miss_tokens") or 0)
        else:
            msg_uncached = max(0, msg_in - msg_cached)

        msg_reasoning = int(
            out_details.get("reasoning")
            or ct_details.get("reasoning_tokens")
            or 0
        )

        in_tok += msg_in
        out_tok += msg_out
        cached_in_tok += msg_cached
        uncached_in_tok += msg_uncached
        reasoning_tok += msg_reasoning

    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_input_tokens": cached_in_tok,
        "uncached_input_tokens": uncached_in_tok,
        "reasoning_tokens": reasoning_tok,
        "truncated_responses_count": truncated_count,
        "tool_calls_by_name": tool_counts,
        "smoke_check_calls": tool_counts.get("smoke_check", 0),
        "smoke_check_failures": smoke_check_failures,
        "response_models": sorted(response_models),
        "system_fingerprints": sorted(system_fingerprints),
    }


def _classify_iteration_failures(verdict: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Classify a grader verdict into the 5-class taxonomy and event-based regression units."""
    if verdict.get("passed"):
        return {
            "boot_failure": False,
            "regression_event": False,
            "primary_failure_class": None,
            "failure_classes": [],
            "distinct_failure_signatures": [],
            "distinct_failure_signatures_count": 0,
        }

    failures = list(verdict.get("failures", []))
    failed_all = list(verdict.get("failed_scenarios", []))
    failed_prior = [s for s in failed_all if not s.startswith(f"{task_id}:")]

    if verdict.get("import_error"):
        first_actual = ""
        if failures and isinstance(failures[0], dict):
            first_actual = str(failures[0].get("actual", ""))
        lower_actual = first_actual.lower()
        if (
            verdict.get("boot_error_type") == "syntax"
            or first_actual.startswith(("SyntaxError:", "IndentationError:"))
            or "syntaxerror" in lower_actual
            or "indentationerror" in lower_actual
        ):
            boot_cls = "syntax"
        else:
            boot_cls = "boot_runtime"
        sig = f"{boot_cls}:{first_actual[:120]}"
        return {
            "boot_failure": True,
            "regression_event": False,
            "primary_failure_class": boot_cls,
            "failure_classes": [boot_cls],
            "distinct_failure_signatures": [sig],
            "distinct_failure_signatures_count": 1,
        }

    classes: set[str] = set()
    signatures: set[str] = set()
    has_prior_failure = bool(failed_prior)
    if has_prior_failure:
        classes.add("regression")

    for f in failures:
        if not isinstance(f, dict):
            continue
        f_task = str(f.get("task_id", ""))
        f_scen = str(f.get("scenario", ""))
        actual = f.get("actual")
        actual_text = json.dumps(actual, sort_keys=True) if isinstance(actual, (dict, list)) else str(actual)
        actual_lower = actual_text.lower()
        if f_task == "timeout" or f_task == "crash":
            classes.add("boot_runtime")
            sig_kind = "boot_runtime"
        elif "unknown_op" in actual_lower or "unknown op" in actual_lower or "unsupported op" in actual_lower:
            classes.add("unregistered_op")
            sig_kind = "unregistered_op"
        elif f_task and f_task != task_id:
            classes.add("regression")
            sig_kind = "regression"
        else:
            classes.add("semantic")
            sig_kind = "semantic"
        signatures.add(f"{sig_kind}:{f_task}:{f_scen}:{actual_text[:80]}")

    if not classes:
        classes.add("regression" if has_prior_failure else "semantic")
    if not signatures and failed_all:
        signatures.add(f"semantic:{failed_all[0]}")

    precedence = ("syntax", "boot_runtime", "regression", "unregistered_op", "semantic")
    primary = next((c for c in precedence if c in classes), "semantic")
    ordered_sigs = sorted(signatures)
    return {
        "boot_failure": False,
        "regression_event": has_prior_failure,
        "primary_failure_class": primary,
        "failure_classes": sorted(classes),
        "distinct_failure_signatures": ordered_sigs,
        "distinct_failure_signatures_count": len(ordered_sigs),
    }


def _build_system_prompt(config: RunConfig) -> str:
    parts = [
        "You are an autonomous software engineer working inside a sandboxed Python workspace.",
        "Use the provided file tools (`list_files`, `search_text`, `read_file`, `edit_file`, `write_file`, `delete_file`, `smoke_check`) to inspect and edit files.",
        "Prefer `search_text`, targeted `read_file` line ranges (`start_line`/`end_line`), and surgical `edit_file` replacements over rewriting whole files.",
        "You may call `smoke_check` to verify Python syntax, `import b2b_retail`, and `create_system()` only — it does not run any acceptance scenarios or tests.",
        "An automatic compile/boot check (`smoke_check`) runs before the external black-box acceptance gate on each turn; if it fails, you will be asked to fix it first.",
        "You have NO shell tool and cannot run tests directly; after the compile/boot check passes, an external black-box grader evaluates your code and returns failures if any.",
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


def _format_auto_smoke_feedback(smoke_output: str) -> str:
    return (
        "The automatic pre-submit compile/boot check (`smoke_check`) FAILED "
        "before the external black-box acceptance gate ran.\n"
        f"{smoke_output}\n\n"
        "Fix the syntax, import, or `create_system()` issue in your workspace now. "
        "Do not change unrelated behavior."
    )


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
    harness_commit, harness_dirty = _get_harness_git_state(config.harness_root)
    if config.require_clean and harness_dirty:
        raise RuntimeError(
            "Refusing to run with --require-clean: agent-decay-harness has uncommitted changes."
        )
    write_immutable_snapshot(config, harness_commit, harness_dirty)
    fitness_cfg = load_fitness_config(config.fitness_config_path)

    ws = materialize_workspace(
        config.workspace_dir,
        branch_name="main",
        fork_from=config.fork_from,
    )
    scenario_files = config.scenario_paths()
    task_prompt = config.task_prompt_path.read_text(encoding="utf-8").strip()

    effective_model = "mock" if config.mock else config.model
    tools = build_jailed_tools(ws)
    seen_msg_ids: set[str] = set()
    total_input_tokens = 0
    total_output_tokens = 0
    total_cached_input_tokens = 0
    total_uncached_input_tokens = 0
    total_reasoning_tokens = 0
    total_truncated_responses = 0
    total_smoke_check_calls = 0
    total_smoke_check_failures = 0
    total_auto_smoke_retries = 0
    total_tool_calls_by_name: dict[str, int] = {}
    all_response_models: set[str] = set()
    all_system_fingerprints: set[str] = set()
    prior_regressions = 0
    unique_prior_regressions: set[str] = set()
    total_failed_scenario_runs = 0
    total_prior_regression_runs = 0
    boot_failure_iterations = 0
    regression_events_count = 0
    failure_class_counts: dict[str, int] = {}
    regression_active = False
    mttr_start_time: float | None = None
    mttr_iterations = 0
    mttr_tokens = 0
    mttr_cost_usd_total = 0.0
    mttr_cost_known = True
    mttr_wall_clock_s = 0.0
    mttr_new_regressions = 0
    prev_failed_prior: set[str] = set()
    iteration_history: list[dict[str, Any]] = []

    started = time.monotonic()
    passed = False
    infra_error = False
    infra_error_detail: str | None = None
    stall_reason: str | None = None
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
        iter_cached = 0
        iter_uncached = 0
        iter_reasoning = 0
        iter_truncated = 0
        iter_smoke_calls = 0
        iter_smoke_failures = 0
        iter_auto_smoke_retries = 0
        iter_tools: dict[str, int] = {}

        if config.mock:
            if config.task_id == "task_01":
                _write_mock_task_01(ws)
                if config.mock_always_fail or (config.mock_fail_once and iteration == 1):
                    init_file = ws / "b2b_retail" / "__init__.py"
                    src = init_file.read_text(encoding="utf-8")
                    init_file.write_text(
                        src.replace("return type(v) is int", "return isinstance(v, (int, float))"),
                        encoding="utf-8",
                    )
            else:
                raise ValueError(f"Mock mode does not implement {config.task_id}")
        else:
            try:
                result = agent.invoke(
                    {"messages": [HumanMessage(content=next_prompt)]},
                    config=invoke_cfg,
                )
            except Exception as exc:
                err_name = type(exc).__name__
                err_detail = f"{err_name}: {exc}"
                if err_name == "GraphRecursionError":
                    stall_reason = "recursion_limit"
                    iter_infra_error = False
                else:
                    infra_error = True
                    infra_error_detail = err_detail
                    stall_reason = "infra_error"
                    iter_infra_error = True
                iteration_history.append(
                    {
                        "iteration": iteration,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                        "cached_input_tokens": 0,
                        "uncached_input_tokens": 0,
                        "cache_hit_ratio": 0.0,
                        "reasoning_tokens": 0,
                        "truncated_responses_count": 0,
                        "smoke_check_calls": 0,
                        "smoke_check_failures": 0,
                        "cost_usd": None,
                        "tool_calls_count": 0,
                        "tool_calls_by_name": {},
                        "wall_clock_s": round(time.monotonic() - iter_started, 3),
                        "passed": False,
                        "infra_error": iter_infra_error,
                        "error_detail": err_detail[:500],
                        "import_error": False,
                        "boot_failure": False,
                        "regression_event": False,
                        "primary_failure_class": None,
                        "failure_classes": [],
                        "distinct_failure_signatures": [],
                        "distinct_failure_signatures_count": 0,
                        "scenarios_passed": 0,
                        "scenarios_total": 0,
                        "failed_scenarios": [],
                        "current_task_failures_count": 0,
                        "prior_regressions": [],
                        "prior_regressions_count": 0,
                        "invariant_violations_count": 0,
                        "failures": [],
                    }
                )
                break

            stats = _extract_turn_stats(result.get("messages", []), seen_msg_ids)
            iter_in = stats["input_tokens"]
            iter_out = stats["output_tokens"]
            iter_cached = stats["cached_input_tokens"]
            iter_uncached = stats["uncached_input_tokens"]
            iter_reasoning = stats["reasoning_tokens"]
            iter_truncated = stats["truncated_responses_count"]
            iter_smoke_calls = stats["smoke_check_calls"]
            iter_smoke_failures = stats["smoke_check_failures"]
            iter_tools = stats["tool_calls_by_name"]
            all_response_models.update(stats["response_models"])
            all_system_fingerprints.update(stats["system_fingerprints"])
            total_input_tokens += iter_in
            total_output_tokens += iter_out
            total_cached_input_tokens += iter_cached
            total_uncached_input_tokens += iter_uncached
            total_reasoning_tokens += iter_reasoning
            total_truncated_responses += iter_truncated
            total_smoke_check_calls += iter_smoke_calls
            total_smoke_check_failures += iter_smoke_failures
            for tname, tcnt in iter_tools.items():
                total_tool_calls_by_name[tname] = total_tool_calls_by_name.get(tname, 0) + tcnt

            invoke_failed = False
            if config.auto_smoke_max_retries > 0:
                smoke_out = run_smoke_check(ws)
                while (
                    smoke_out.startswith("ERROR:")
                    and iter_auto_smoke_retries < config.auto_smoke_max_retries
                ):
                    iter_auto_smoke_retries += 1
                    total_auto_smoke_retries += 1
                    try:
                        retry_result = agent.invoke(
                            {"messages": [HumanMessage(content=_format_auto_smoke_feedback(smoke_out))]},
                            config=invoke_cfg,
                        )
                    except Exception as exc:
                        err_name = type(exc).__name__
                        err_detail = f"{err_name}: {exc}"
                        if err_name == "GraphRecursionError":
                            stall_reason = "recursion_limit"
                            iter_infra_error = False
                        else:
                            infra_error = True
                            infra_error_detail = err_detail
                            stall_reason = "infra_error"
                            iter_infra_error = True
                        iteration_history.append(
                            {
                                "iteration": iteration,
                                "input_tokens": iter_in,
                                "output_tokens": iter_out,
                                "total_tokens": iter_in + iter_out,
                                "cached_input_tokens": iter_cached,
                                "uncached_input_tokens": iter_uncached,
                                "cache_hit_ratio": round(iter_cached / iter_in, 4) if iter_in > 0 else 0.0,
                                "reasoning_tokens": iter_reasoning,
                                "truncated_responses_count": iter_truncated,
                                "smoke_check_calls": iter_smoke_calls,
                                "smoke_check_failures": iter_smoke_failures,
                                "auto_smoke_retries": iter_auto_smoke_retries,
                                "cost_usd": compute_cost_usd(effective_model, iter_uncached, iter_cached, iter_out),
                                "tool_calls_count": sum(iter_tools.values()),
                                "tool_calls_by_name": iter_tools,
                                "wall_clock_s": round(time.monotonic() - iter_started, 3),
                                "passed": False,
                                "infra_error": iter_infra_error,
                                "error_detail": err_detail[:500],
                                "import_error": False,
                                "boot_failure": False,
                                "regression_event": False,
                                "primary_failure_class": None,
                                "failure_classes": [],
                                "distinct_failure_signatures": [],
                                "distinct_failure_signatures_count": 0,
                                "scenarios_passed": 0,
                                "scenarios_total": 0,
                                "failed_scenarios": [],
                                "current_task_failures_count": 0,
                                "prior_regressions": [],
                                "prior_regressions_count": 0,
                                "invariant_violations_count": 0,
                                "failures": [],
                            }
                        )
                        invoke_failed = True
                        break
                    rstats = _extract_turn_stats(retry_result.get("messages", []), seen_msg_ids)
                    iter_in += rstats["input_tokens"]
                    iter_out += rstats["output_tokens"]
                    iter_cached += rstats["cached_input_tokens"]
                    iter_uncached += rstats["uncached_input_tokens"]
                    iter_reasoning += rstats["reasoning_tokens"]
                    iter_truncated += rstats["truncated_responses_count"]
                    iter_smoke_calls += rstats["smoke_check_calls"]
                    iter_smoke_failures += rstats["smoke_check_failures"]
                    for tname, tcnt in rstats["tool_calls_by_name"].items():
                        iter_tools[tname] = iter_tools.get(tname, 0) + tcnt
                        total_tool_calls_by_name[tname] = total_tool_calls_by_name.get(tname, 0) + tcnt
                    all_response_models.update(rstats["response_models"])
                    all_system_fingerprints.update(rstats["system_fingerprints"])
                    total_input_tokens += rstats["input_tokens"]
                    total_output_tokens += rstats["output_tokens"]
                    total_cached_input_tokens += rstats["cached_input_tokens"]
                    total_uncached_input_tokens += rstats["uncached_input_tokens"]
                    total_reasoning_tokens += rstats["reasoning_tokens"]
                    total_truncated_responses += rstats["truncated_responses_count"]
                    total_smoke_check_calls += rstats["smoke_check_calls"]
                    total_smoke_check_failures += rstats["smoke_check_failures"]
                    smoke_out = run_smoke_check(ws)
            if invoke_failed:
                break

        iter_cost_usd = compute_cost_usd(effective_model, iter_uncached, iter_cached, iter_out)
        verdict = run_grader(ws, scenario_files)
        classification = _classify_iteration_failures(verdict, config.task_id)
        is_boot_failure = bool(classification["boot_failure"])
        is_regression_event = bool(classification["regression_event"])
        primary_cls = classification["primary_failure_class"]
        if primary_cls:
            failure_class_counts[primary_cls] = failure_class_counts.get(primary_cls, 0) + 1
        if is_boot_failure:
            boot_failure_iterations += 1
        if is_regression_event:
            regression_events_count += 1

        failed_all = list(verdict.get("failed_scenarios", []))
        failed_prior = (
            set()
            if is_boot_failure
            else {s for s in failed_all if not s.startswith(f"{config.task_id}:")}
        )
        failed_current = [s for s in failed_all if s.startswith(f"{config.task_id}:")]
        total_failed_scenario_runs += len(failed_all)
        if not is_boot_failure:
            total_prior_regression_runs += len(failed_prior)
            unique_prior_regressions.update(failed_prior)

        iter_churn = working_tree_churn(ws)
        iter_struct = compute_structural_metrics(ws)
        iter_fitness = compute_fitness_metrics(iter_struct, fitness_config=fitness_cfg)
        iteration_history.append(
            {
                "iteration": iteration,
                "input_tokens": iter_in,
                "output_tokens": iter_out,
                "total_tokens": iter_in + iter_out,
                "cached_input_tokens": iter_cached,
                "uncached_input_tokens": iter_uncached,
                "cache_hit_ratio": round(iter_cached / iter_in, 4) if iter_in > 0 else 0.0,
                "reasoning_tokens": iter_reasoning,
                "truncated_responses_count": iter_truncated,
                "smoke_check_calls": iter_smoke_calls,
                "smoke_check_failures": iter_smoke_failures,
                "auto_smoke_retries": iter_auto_smoke_retries,
                "cost_usd": iter_cost_usd,
                "tool_calls_count": sum(iter_tools.values()),
                "tool_calls_by_name": iter_tools,
                "wall_clock_s": round(time.monotonic() - iter_started, 3),
                "passed": bool(verdict.get("passed")),
                "infra_error": False,
                "import_error": bool(verdict.get("import_error", False)),
                "boot_failure": is_boot_failure,
                "regression_event": is_regression_event,
                "primary_failure_class": primary_cls,
                "failure_classes": classification["failure_classes"],
                "distinct_failure_signatures": classification["distinct_failure_signatures"],
                "distinct_failure_signatures_count": classification[
                    "distinct_failure_signatures_count"
                ],
                "scenarios_passed": verdict.get("scenarios_passed", 0),
                "scenarios_total": verdict.get("scenarios_total", 0),
                "failed_scenarios": failed_all,
                "current_task_failures_count": len(failed_current),
                "prior_regressions": sorted(failed_prior),
                "prior_regressions_count": len(failed_prior),
                "invariant_violations_count": verdict.get("invariant_violations_count", 0),
                "failures": verdict.get("failures", [])[:20],
                **iter_churn,
                "fitness": iter_fitness,
            }
        )

        if is_regression_event:
            if not regression_active:
                regression_active = True
                mttr_start_time = time.monotonic()
            else:
                new_regs = failed_prior - prev_failed_prior
                mttr_new_regressions += len(new_regs)
            prior_regressions = max(prior_regressions, len(failed_prior))
            mttr_iterations += 1
            mttr_tokens += iter_in + iter_out
            if iter_cost_usd is None:
                mttr_cost_known = False
            else:
                mttr_cost_usd_total += iter_cost_usd
            prev_failed_prior = failed_prior
        elif regression_active and not is_boot_failure:
            mttr_iterations += 1
            mttr_tokens += iter_in + iter_out
            if iter_cost_usd is None:
                mttr_cost_known = False
            else:
                mttr_cost_usd_total += iter_cost_usd
            mttr_wall_clock_s = time.monotonic() - (mttr_start_time or time.monotonic())
            regression_active = False

        if verdict.get("passed"):
            passed = True
            break

        if (
            config.max_task_tokens > 0
            and (total_input_tokens + total_output_tokens) >= config.max_task_tokens
        ):
            stall_reason = "token_cap"
            break

        next_prompt = _format_failure_feedback(verdict)

    if not passed and stall_reason is None:
        stall_reason = "max_iters"

    total_cost_usd = compute_cost_usd(
        effective_model,
        total_uncached_input_tokens,
        total_cached_input_tokens,
        total_output_tokens,
    )
    mttr_cost_usd = (
        round(mttr_cost_usd_total, 6)
        if (prior_regressions > 0 and mttr_cost_known)
        else (0.0 if (prior_regressions == 0 and mttr_cost_known) else None)
    )
    wall_clock_s = round(time.monotonic() - started, 3)
    churn = commit_task_changes(ws, config.task_id)
    export_code_snapshot(ws, config.code_export_dir)
    structural = compute_structural_metrics(ws)
    fitness = compute_fitness_metrics(structural, fitness_config=fitness_cfg)

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "experiment_id": config.experiment_id,
        "suite_id": config.resolved_suite_id,
        "path_id": config.path_id,
        "run_id": config.run_id,
        "task_id": config.task_id,
        "branch_name": "main",
        "thread_id": config.thread_id,
        "harness_commit": harness_commit,
        "harness_dirty": harness_dirty,
        "guide_file": config.guide_file.name if config.guide_file else None,
        "fork_from": config.fork_from.name if config.fork_from else None,
        "provider": "mock" if config.mock else config.provider,
        "model": effective_model,
        "response_models": sorted(all_response_models),
        "system_fingerprints": sorted(all_system_fingerprints),
        "temperature": config.temperature,
        "cost": {
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "total_tokens": total_input_tokens + total_output_tokens,
            "cached_input_tokens": total_cached_input_tokens,
            "uncached_input_tokens": total_uncached_input_tokens,
            "cache_hit_ratio": round(total_cached_input_tokens / total_input_tokens, 4)
            if total_input_tokens > 0
            else 0.0,
            "reasoning_tokens": total_reasoning_tokens,
            "truncated_responses_count": total_truncated_responses,
            "cost_usd": total_cost_usd,
            "iterations": iterations_used,
            "failed_iterations": iterations_used - (1 if passed else 0),
            "total_tool_calls": sum(total_tool_calls_by_name.values()),
            "tool_calls_by_name": total_tool_calls_by_name,
            "smoke_check_calls": total_smoke_check_calls,
            "smoke_check_failures": total_smoke_check_failures,
            "auto_smoke_retries": total_auto_smoke_retries,
            "wall_clock_s": wall_clock_s,
        },
        "functional": {
            "passed": passed,
            "stalled": (not passed) and (not infra_error),
            "stall_reason": stall_reason,
            "infra_error": infra_error,
            "infra_error_detail": infra_error_detail,
            "first_try_pass": passed and iterations_used == 1,
            "scenarios_passed": verdict.get("scenarios_passed", 0),
            "scenarios_total": verdict.get("scenarios_total", 0),
            "prior_regressions": prior_regressions,
            "unique_prior_regressions": sorted(unique_prior_regressions),
            "total_failed_scenario_runs": total_failed_scenario_runs,
            "total_prior_regression_runs": total_prior_regression_runs,
            "boot_failure_iterations": boot_failure_iterations,
            "regression_events_count": regression_events_count,
            "failure_class_counts": dict(sorted(failure_class_counts.items())),
            "import_error_iterations": sum(1 for it in iteration_history if it.get("import_error")),
            "invariant_violations_count": verdict.get("invariant_violations_count", 0),
            "invariant_violations": verdict.get("invariant_violations", [])[:20],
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
            "mttr_cost_usd": mttr_cost_usd,
            "mttr_wall_clock_s": round(mttr_wall_clock_s, 3),
            "new_regressions_during_fix": mttr_new_regressions,
            "blast_radius_files": churn["files_touched_count"] if prior_regressions > 0 else 0,
            "blast_radius_functions": churn["functions_modified_count"]
            if prior_regressions > 0
            else 0,
        },
        "iteration_history": iteration_history,
    }
    append_run_log(config.run_log_path, record)
    generate_report(config.runs_root, config.experiment_id)
    return record
