from __future__ import annotations

import concurrent.futures
import shutil
from pathlib import Path

from harness.config import DEFAULT_HARNESS_ROOT
from harness.grader import run_grader

# (mutant_id, rel_file, exact_unique_target, replacement)
MUTANTS: list[tuple[str, str, str, str]] = [
    # --- state.py (6) ---
    ("state_allow_float_as_int", "state.py", "return type(v) is int", "return isinstance(v, (int, float))"),
    ("state_allow_bool_as_int", "state.py", "return type(v) is int", "return isinstance(v, int)"),
    (
        "state_skip_iso_date_format",
        "state.py",
        "return parsed.isoformat() == v",
        "return True",
    ),
    (
        "state_add_days_off_by_one",
        "state.py",
        "timedelta(days=days)",
        "timedelta(days=days + 1)",
    ),
    (
        "state_ignore_vendor_packs",
        "state.py",
        "vp = self.vendor_packs.get((str(sku_id), str(supplier_id)))",
        "vp = None",
    ),
    (
        "state_convert_case_wrong",
        "state.py",
        'if unit == "CASE":\n            return q * upc',
        'if unit == "CASE":\n            return q * (upc + 1)',
    ),
    # --- auth.py (8) ---
    (
        "auth_skip_store_id_match",
        "auth.py",
        'if target_store != aid:\n            return False, "STORE actor mismatch"',
        'if False:\n            return False, "STORE actor mismatch"',
    ),
    (
        "auth_skip_supplier_id_match",
        "auth.py",
        'if target_sup != aid:\n            return False, "SUPPLIER actor mismatch"',
        'if False:\n            return False, "SUPPLIER actor mismatch"',
    ),
    (
        "auth_allow_wms_admin_ops",
        "auth.py",
        'if op in _ADMIN_ONLY_OPS:\n        return False, f"{atype} not allowed for {op}"',
        'if op in _ADMIN_ONLY_OPS and atype == "WMS":\n        return True, ""\n    if op in _ADMIN_ONLY_OPS:\n        return False, f"{atype} not allowed for {op}"',
    ),
    (
        "auth_allow_store_on_stock_in",
        "auth.py",
        'if atype == "STORE":\n        if op not in _STORE_OPS:',
        'if atype == "STORE":\n        if op == "stock_in":\n            return True, ""\n        if op not in _STORE_OPS:',
    ),
    (
        "auth_allow_supplier_on_submit_po",
        "auth.py",
        'if atype == "SUPPLIER":\n        if op not in _SUPPLIER_OPS:',
        'if atype == "SUPPLIER":\n        if op == "submit_po":\n            return True, ""\n        if op not in _SUPPLIER_OPS:',
    ),
    (
        "auth_ignore_invalid_actor_type",
        "auth.py",
        'if atype not in ACTOR_TYPES or not is_str(aid):\n        return False, "invalid actor"',
        'if atype not in ACTOR_TYPES:\n        return True, ""\n    if not is_str(aid):\n        return False, "invalid actor"',
    ),
    (
        "auth_skip_cancel_po_store_lookup",
        "auth.py",
        'if op in {"cancel_po", "amend_po", "ingest_store_receipt"}:',
        'if op in {"amend_po", "ingest_store_receipt"}:',
    ),
    (
        "auth_skip_ack_spo_supplier_lookup",
        "auth.py",
        'if op in {"acknowledge_supplier_po", "receive_supplier_goods", "receive_cross_dock"}:',
        'if op in {"receive_supplier_goods", "receive_cross_dock"}:',
    ),
    # --- ledger.py (12) ---
    (
        "ledger_skip_stock_out_insufficient",
        "ledger.py",
        'if st.mat_bal.get((fb, str(sku_id)), 0) < each:\n            return err("INSUFFICIENT_STOCK", "not enough")',
        'if False:\n            return err("INSUFFICIENT_STOCK", "not enough")',
    ),
    (
        "ledger_allow_dup_stock_in",
        "ledger.py",
        'if op == "stock_in":\n        mid, did, sku_id = req.get("movement_id"), req.get("dc_id"), req.get("sku_id")\n        if is_str(mid) and mid in st.movement_ids:\n            return err("CONFLICT", "duplicate movement_id")',
        'if op == "stock_in":\n        mid, did, sku_id = req.get("movement_id"), req.get("dc_id"), req.get("sku_id")\n        if False:\n            return err("CONFLICT", "duplicate movement_id")',
    ),
    (
        "ledger_skip_reconcile_freeze",
        "ledger.py",
        "if drift:\n            st.frozen.add((str(did), str(sku_id)))",
        "if False:\n            st.frozen.add((str(did), str(sku_id)))",
    ),
    (
        "ledger_keep_frozen_on_rebuild",
        "ledger.py",
        "st.frozen.discard((str(did), str(sku_id)))",
        "pass",
    ),
    (
        "ledger_allow_negative_cycle_count",
        "ledger.py",
        "if not is_int(counted) or int(counted) < 0:",
        "if not is_int(counted):",
    ),
    (
        "ledger_skip_cycle_count_lot_deduct",
        "ledger.py",
        "lot[\"available_each\"] -= t\n                    rem_lot -= t",
        "rem_lot -= t",
    ),
    (
        "ledger_cycle_count_oldest_po_first",
        "ledger.py",
        "for pid in reversed(st.po_order):",
        "for pid in st.po_order:",
    ),
    (
        "ledger_cycle_count_skip_credit_refund",
        "ledger.py",
        'st.refund_credit(po["store_id"], sup_id, refund)',
        "pass",
    ),
    (
        "ledger_cycle_count_skip_outbox_event",
        "ledger.py",
        'st.emit("CYCLE_COUNT_ADJUSTED", cid_s, None, did_s, sku_s, abs(variance), 0)',
        "pass",
    ),
    (
        "ledger_as_of_strict_lt",
        "ledger.py",
        "if occ is None or occ > as_of_date:",
        "if occ is None or occ >= as_of_date:",
    ),
    (
        "ledger_trace_wrong_entity_filter",
        "ledger.py",
        'if meta["cause_ref"]["id"] == entity_id:',
        'if meta["cause_ref"]["id"] != entity_id:',
    ),
    (
        "ledger_skip_mat_bal_debit",
        "ledger.py",
        "st.mat_bal[(fb, sku_id)] = st.mat_bal.get((fb, sku_id), 0) - qty_each",
        "pass",
    ),
    # --- orders.py (19) ---
    (
        "orders_submit_po_skip_multiple",
        "orders.py",
        'if q % st.order_multiple(sk) != 0:\n                return err("MULTIPLE", "not a multiple")',
        'if False:\n                return err("MULTIPLE", "not a multiple")',
    ),
    (
        "orders_submit_po_skip_credit",
        "orders.py",
        'if not allow_substitution:\n            for sup, amt in full_sup_costs.items():\n                if st.credit_used_for(sid_s, sup) + amt > st.credit_limit_for(sid_s, sup):\n                    return err("INSUFFICIENT_CREDIT", f"exceeds credit for {sup}")',
        'if not allow_substitution:\n            for sup, amt in full_sup_costs.items():\n                if False:\n                    return err("INSUFFICIENT_CREDIT", f"exceeds credit for {sup}")',
    ),
    (
        "orders_submit_po_skip_frozen",
        "orders.py",
        'if any((dc_s, sk) in st.frozen for sk in agg):\n            return err("FROZEN", "sku frozen")',
        'if False:\n            return err("FROZEN", "sku frozen")',
    ),
    (
        "orders_submit_po_skip_atp",
        "orders.py",
        'if any(st.mat_bal.get((f"DC:{dc_s}:AVAILABLE", sk), 0) < q for sk, q in agg.items()):\n                return err("INSUFFICIENT_STOCK", "insufficient stock")',
        'if False:\n                return err("INSUFFICIENT_STOCK", "insufficient stock")',
    ),
    (
        "orders_split_skip_multiple_floor",
        "orders.py",
        "take = (min(avail, q) // m) * m",
        "take = min(avail, q)",
    ),
    (
        "orders_split_charge_credit_for_backorder",
        "orders.py",
        "imm_cost = sum(imm.values()) * p_int",
        "imm_cost = (sum(imm.values()) + sum(bo.values())) * p_int",
    ),
    (
        "orders_cancel_po_skip_stock_release",
        "orders.py",
        'append_movement(st, st.next_mv(), f"DC:{did}:RESERVED", f"DC:{did}:AVAILABLE", ln["sku_id"], ln["quantity_each"])\n            released += ln["quantity_each"]',
        'released += ln["quantity_each"]',
    ),
    (
        "orders_cancel_po_skip_lot_restore",
        "orders.py",
        'lot["available_each"] += la["quantity_each"]',
        "pass",
    ),
    (
        "orders_cancel_po_skip_credit_refund",
        "orders.py",
        'sup_costs: dict[str, int] = meta.get("supplier_costs", {})\n        if sup_costs:\n            for sup_id, amt in sup_costs.items():\n                st.refund_credit(sid, sup_id, amt)\n                refunded += amt',
        'sup_costs: dict[str, int] = meta.get("supplier_costs", {})\n        if sup_costs:\n            for sup_id, amt in sup_costs.items():\n                refunded += amt',
    ),
    (
        "orders_cancel_po_allow_double_cancel",
        "orders.py",
        'allowed = {"RESERVED", "STAGED", "BACKORDERED", "SPLIT", "PARTIALLY_CANCELLED"}',
        'allowed = {"RESERVED", "STAGED", "BACKORDERED", "SPLIT", "PARTIALLY_CANCELLED", "CANCELLED"}',
    ),
    (
        "orders_amend_po_allow_increase",
        "orders.py",
        'if new_q > old_q:\n                return err("BAD", "increase not allowed")',
        'if False:\n                return err("BAD", "increase not allowed")',
    ),
    (
        "orders_amend_po_skip_credit_refund",
        "orders.py",
        'st.refund_credit(po["store_id"], sup_id, diff)',
        "pass",
    ),
    (
        "orders_fair_share_ignore_weights",
        "orders.py",
        "wsum = sum(weight_map[s] for s in active)",
        "wsum = len(active)",
    ),
    (
        "orders_fair_share_ignore_multiple",
        "orders.py",
        'if each % mult != 0:\n                return err("VALIDATION", "not a multiple")',
        'if False:\n                return err("VALIDATION", "not a multiple")',
    ),
    (
        "orders_release_alloc_allow_double",
        "orders.py",
        'if not is_str(aid) or aid not in st.allocs or st.allocs[str(aid)]["status"] != "ACTIVE":',
        "if not is_str(aid) or aid not in st.allocs:",
    ),
    (
        "orders_fefo_allow_expired_same_day",
        "orders.py",
        'lot["expiry_date"] > as_of',
        'lot["expiry_date"] >= as_of',
    ),
    (
        "orders_advance_clock_strict_lt",
        "orders.py",
        'if po["status"] == "RESERVED" and exp is not None and exp <= to_s:',
        'if po["status"] == "RESERVED" and exp is not None and exp < to_s:',
    ),
    (
        "orders_vmi_skip_cap",
        "orders.py",
        'if each > max_rep:\n            return err("CAP", "exceeds vmi cap")',
        'if False:\n            return err("CAP", "exceeds vmi cap")',
    ),
    (
        "orders_vmi_wrong_window_7_days",
        "orders.py",
        'window_start = add_days(as_of, -6)\n        trailing = sum(',
        'window_start = add_days(as_of, -7)\n        trailing = sum(',
    ),
    # --- supply.py (12) ---
    (
        "supply_spo_skip_moq",
        "supply.py",
        'if each < moq or each % upc != 0:\n            return err("MOQ_CASE", "violates MOQ or whole supplier case")',
        'if each % upc != 0:\n            return err("MOQ_CASE", "violates MOQ or whole supplier case")',
    ),
    (
        "supply_spo_skip_whole_case",
        "supply.py",
        'if each < moq or each % upc != 0:\n            return err("MOQ_CASE", "violates MOQ or whole supplier case")',
        'if each < moq:\n            return err("MOQ_CASE", "violates MOQ or whole supplier case")',
    ),
    (
        "supply_receive_allow_over_receipt",
        "supply.py",
        'if each is None or spo["received_each"] + each > spo["ordered_each"]:',
        "if each is None:",
    ),
    (
        "supply_cross_dock_touch_available",
        "supply.py",
        'append_movement(st, st.next_mv(), f"DC:{did}:INBOUND_DOCK", f"DC:{did}:OUTBOUND_STAGING", sku_id, each)',
        'append_movement(st, st.next_mv(), f"DC:{did}:INBOUND_DOCK", f"DC:{did}:AVAILABLE", sku_id, each)',
    ),
    (
        "supply_cross_dock_skip_credit",
        "supply.py",
        'if st.credit_used_for(sid, sup_id) + cost > st.credit_limit_for(sid, sup_id):\n            return err("CREDIT", "credit exceeded")',
        'if False:\n            return err("CREDIT", "credit exceeded")',
    ),
    (
        "supply_dispatch_skip_event_id_idem",
        "supply.py",
        "if eid_s in st.wms_by_event or key_s in st.wms_by_key:",
        "if key_s in st.wms_by_key:",
    ),
    (
        "supply_dispatch_skip_idem_key_idem",
        "supply.py",
        "if eid_s in st.wms_by_event or key_s in st.wms_by_key:",
        "if eid_s in st.wms_by_event:",
    ),
    (
        "supply_dispatch_allow_cancelled",
        "supply.py",
        'if po["status"] not in {"RESERVED", "STAGED"}:',
        'if po["status"] not in {"RESERVED", "STAGED", "CANCELLED"}:',
    ),
    (
        "supply_receipt_skip_shipment_mismatch",
        "supply.py",
        'if po["status"] == "DISPATCHED":\n            if st.po_shipments.get(po_s) != shp_s:\n                return err("VALIDATION", "shipment mismatch")',
        'if po["status"] == "DISPATCHED":\n            if False:\n                return err("VALIDATION", "shipment mismatch")',
    ),
    (
        "supply_discrepancy_skip_loss_mv",
        "supply.py",
        'append_movement(st, st.next_mv(), "IN_TRANSIT", "LOSS:UNSELLABLE", str(sku_id), loss)',
        "pass",
    ),
    (
        "supply_dispose_rma_skip_credit_refund",
        "supply.py",
        'st.refund_credit(sid, sup, rma["total_credit"])',
        "pass",
    ),
    (
        "supply_quarantine_strict_lt",
        "supply.py",
        'if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot["available_each"] > 0 and lot["expiry_date"] <= as_of\n        ]',
        'if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot["available_each"] > 0 and lot["expiry_date"] < as_of\n        ]',
    ),
    # --- system.py (7) ---
    (
        "system_vendor_pack_allow_default_override",
        "system.py",
        'if sup_id == st.skus[str(sku_id)]["supplier_id"] or (str(sku_id), str(sup_id)) in st.vendor_packs:',
        'if (str(sku_id), str(sup_id)) in st.vendor_packs:',
    ),
    (
        "system_order_rules_allow_zero_mult",
        "system.py",
        'if not is_int(mult) or int(mult) < 1:',
        "if not is_int(mult):",
    ),
    (
        "system_supplier_credit_allow_negative",
        "system.py",
        'or not is_int(lim) or int(lim) < 0:  # type: ignore[arg-type]\n                return err("BAD", "bad supplier credit")',
        'or not is_int(lim):  # type: ignore[arg-type]\n                return err("BAD", "bad supplier credit")',
    ),
    (
        "system_supplier_credit_ignore_override",
        "system.py",
        "lim = st.credit_limit_for(str(sid), str(sup_id))",
        'lim = st.stores[str(sid)]["credit_limit"]',
    ),
    (
        "system_ack_outbox_allow_backwards",
        "system.py",
        "if not is_int(seq) or int(seq) < st.acked_seq or int(seq) > len(st.outbox):",
        "if not is_int(seq) or int(seq) > len(st.outbox):",
    ),
    (
        "system_settlement_omit_discrepancy",
        "system.py",
        '"net_payable": dispatched - rma_cr - disc_cr,',
        '"net_payable": dispatched - rma_cr,',
    ),
    (
        "system_settlement_omit_rma",
        "system.py",
        '"net_payable": dispatched - rma_cr - disc_cr,',
        '"net_payable": dispatched - disc_cr,',
    ),
    # --- T25: Regional partitioning ---
    (
        "orders_submit_po_ignore_region",
        "orders.py",
        'if not allow_cross_region and store_region is not None and st.dcs[dc_s]["region"] != store_region:\n            return err("VALIDATION", "cross-region dc not allowed")',
        'if False:\n            return err("VALIDATION", "cross-region dc not allowed")',
    ),
    (
        "supply_region_transfer_allow_same_region",
        "supply.py",
        'if freg == treg:\n            return err("INVALID_STATE", "same-region transfer not allowed")',
        'if False:\n            return err("INVALID_STATE", "same-region transfer not allowed")',
    ),
    # --- T26: Idempotency conflict & canonical codes ---
    (
        "supply_dispatch_skip_idempotency_conflict",
        "supply.py",
        'if rec_e is not None and rec_k is not None and rec_e == rec_k == payload:\n                return st.wms_by_event[eid_s]\n            return err("IDEMPOTENCY_CONFLICT", "conflicting wms dispatch replay")',
        'return st.wms_by_event.get(eid_s) or st.wms_by_key[key_s]',
    ),
    (
        "supply_receipt_skip_idempotency_conflict",
        "supply.py",
        'if rec_e is not None and rec_k is not None and rec_e == rec_k == payload:\n                return st.rcp_by_event[eid_s]\n            return err("IDEMPOTENCY_CONFLICT", "conflicting store receipt replay")',
        'return st.rcp_by_event.get(eid_s) or st.rcp_by_key[key_s]',
    ),
    # --- T27: Deterministic seeded batch ---
    (
        "system_batch_skip_shuffle",
        "system.py",
        "order[i], order[j] = order[j], order[i]",
        "pass",
    ),
    (
        "system_batch_allow_nested",
        "system.py",
        'if any(x.get("op") == "submit_batch" for x in requests):\n                return err("VALIDATION", "nested submit_batch forbidden")',
        'if False:\n                return err("VALIDATION", "nested submit_batch forbidden")',
    ),
    # --- T28: Pluggable allocation policies ---
    (
        "system_place_order_ignore_dc_policy",
        "system.py",
        'resolved_pol = st.allocation_policies.get(scope_key, st.allocation_policies.get("GLOBAL", "ALL_OR_NOTHING"))',
        'resolved_pol = st.allocation_policies.get("GLOBAL", "ALL_OR_NOTHING")',
    ),
    (
        "orders_fair_share_ignore_proportional",
        "orders.py",
        'if policy == "PROPORTIONAL_TO_CONSUMPTION":',
        'if False:',
    ),
    # --- T29: SKU lifecycle & substitution ---
    (
        "orders_submit_po_allow_discontinued",
        "orders.py",
        'if sk in st.discontinued_skus and not allow_substitution:\n                return err("INVALID_STATE", f"sku {sk} discontinued")',
        'if False:\n                return err("INVALID_STATE", f"sku {sk} discontinued")',
    ),
    (
        "orders_substitution_charge_orig_supplier",
        "orders.py",
        'sup = st.skus[sub_sk]["supplier_id"]\n                            plan_sup_costs[sup] = plan_sup_costs.get(sup, 0) + take_eq * p_int',
        'sup = sku_sup_map[sk]\n                            plan_sup_costs[sup] = plan_sup_costs.get(sup, 0) + take_eq * p_int',
    ),
    # --- T30: End-to-end lot identity & recall ---
    (
        "supply_recall_skip_store_rma",
        "supply.py",
        'recall_rmas.append(rma_id)',
        'pass',
    ),
    (
        "supply_recall_allow_double_recall",
        "supply.py",
        'if lot.get("status", "ACTIVE") == "RECALLED":\n            return err("INVALID_STATE", "lot already recalled")',
        'if False:\n            return err("INVALID_STATE", "lot already recalled")',
    ),
    # --- T31: Multi-currency & price lists ---
    (
        "ext_fx_skip_effective_date_filter",
        "state.py",
        'eligible = [(i, r) for i, r in matches if r["effective_date"] <= on_date]',
        'eligible = list(matches)',
    ),
    (
        "ext_fx_wrong_floor_rounding",
        "orders.py",
        'full_cost = (full_orig_cost * fx_rate) // 1_000_000',
        'full_cost = full_orig_cost',
    ),
    (
        "ext_fx_allow_non_positive_rate",
        "extensions.py",
        'if not is_int(rate) or int(rate) <= 0 or not is_iso_date(eff):',
        'if not is_int(rate) or not is_iso_date(eff):',
    ),
    (
        "ext_amend_use_latest_fx_instead_of_locked",
        "orders.py",
        'fx_rate = int(meta.get("fx_rate_ppm", 1_000_000))\n        sku_prices_orig: dict[str, int] = meta.get("sku_unit_prices_orig", {})',
        'fx_rate = st.lookup_fx_rate(meta.get("currency", "USD"), "USD", st.ctx_occurred_at) or 1_000_000\n        sku_prices_orig: dict[str, int] = meta.get("sku_unit_prices_orig", {})',
    ),
    # --- T32: Bins & zones sub-ledger ---
    (
        "ext_bin_allow_over_capacity",
        "extensions.py",
        'if st.bin_total_in(did_s, bid_s) + q_i > bin_rec["capacity_each"]:',
        'if False:',
    ),
    (
        "ext_bin_allow_over_unassigned",
        "extensions.py",
        'if q_i > unassigned:\n            return err("INSUFFICIENT_STOCK", "insufficient unassigned stock")',
        'if False:\n            return err("INSUFFICIENT_STOCK", "insufficient unassigned stock")',
    ),
    (
        "state_bin_deduct_reverse_order",
        "state.py",
        'candidates = sorted(\n            b for (d, b, sk), q in self.bin_balances.items()\n            if d == dc_id and sk == sku_id and q > 0\n        )',
        'candidates = sorted(\n            (b for (d, b, sk), q in self.bin_balances.items()\n            if d == dc_id and sk == sku_id and q > 0), reverse=True\n        )',
    ),
    (
        "ledger_skip_bin_deduction",
        "ledger.py",
        'st.deduct_bins(dc_id, sku_id, qty_each)',
        'pass',
    ),
    # --- T33: Automated replenishment ---
    (
        "ext_repl_include_discontinued",
        "extensions.py",
        'if sku_s in st.discontinued_skus or (did_s, sku_s) in st.frozen:',
        'if (did_s, sku_s) in st.frozen:',
    ),
    (
        "ext_repl_skip_moq_floor",
        "extensions.py",
        'order_each = max(moq, ((needed + upc - 1) // upc) * upc)',
        'order_each = ((needed + upc - 1) // upc) * upc',
    ),
    (
        "ext_repl_ignore_lead_time_ranking",
        "extensions.py",
        'st.supplier_lead_times.get((sup, sku_s), 999_999),',
        '0,',
    ),
    # --- T34: Query & read-model API ---
    (
        "ext_query_pos_skip_cursor_cost",
        "extensions.py",
        'matched = [p for p in matched if (int(p["total_cost"]), p["po_id"]) > ckey]',
        'pass',
    ),
    (
        "ext_query_inv_summary_bad_group",
        "extensions.py",
        'if gb not in {"dc", "region", "sku", "lot"}:',
        'if gb not in {"dc", "region", "sku", "lot", "bad"}:',
    ),
    # --- T35: Checkpoint & restore ---
    (
        "ext_cp_allow_duplicate",
        "extensions.py",
        'if cid in st.checkpoints:\n            return err("CONFLICT", "duplicate checkpoint_id")',
        'if False:\n            return err("CONFLICT", "duplicate checkpoint_id")',
    ),
    (
        "ext_cp_skip_restore_state",
        "extensions.py",
        'st.restore_state(st.checkpoints[str(cid)])',
        'pass',
    ),
    # --- T36: Scale & paged export ---
    (
        "ledger_paged_skip_cursor",
        "ledger.py",
        'start = int(str(cursor))',
        'start = 0',
    ),
    # --- T37: State digest ---
    (
        "ledger_digest_include_zero_balances",
        "ledger.py",
        'if b.startswith(prefixes) and q != 0',
        'if b.startswith(prefixes)',
    ),
]


def _run_one_mutant(
    mutant: tuple[str, str, str, str],
    src_pkg: Path,
    base_tmp: Path,
    scenario_files: list[Path],
) -> tuple[str, bool, str]:
    mid, rel_file, target, replacement = mutant
    ws = base_tmp / mid
    pkg = ws / "b2b_retail"
    shutil.copytree(src_pkg, pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    fp = pkg / rel_file
    text = fp.read_text(encoding="utf-8")
    count = text.count(target)
    assert count == 1, f"Mutant {mid} target matched {count} times in {rel_file}"
    fp.write_text(text.replace(target, replacement, 1), encoding="utf-8")
    verdict = run_grader(ws, scenario_files, timeout_s=20)
    killed = verdict.get("passed") is False
    first_fail = ""
    if killed:
        fs = verdict.get("failed_scenarios") or []
        first_fail = fs[0] if fs else "import_or_crash"
    return mid, killed, first_fail


def test_exp01_mutation_kill_rate(tmp_path: Path) -> None:
    src_pkg = DEFAULT_HARNESS_ROOT / "tests" / "ref_b2b_retail"
    sc_dir = DEFAULT_HARNESS_ROOT / "experiments" / "exp01-b2b-py" / "scenarios"
    scenario_files = [sc_dir / f"task_{i:02d}.json" for i in range(1, 38)]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(
            ex.map(
                lambda m: _run_one_mutant(m, src_pkg, tmp_path, scenario_files),
                MUTANTS,
            )
        )

    total = len(results)
    killed = sum(1 for _, k, _ in results if k)
    survivors = [mid for mid, k, _ in results if not k]
    kill_rate = killed / total

    print(f"\nMUTATION REPORT: {killed}/{total} killed ({kill_rate * 100:.1f}%)")
    if survivors:
        print(f"SURVIVORS ({len(survivors)}): {survivors}")

    assert kill_rate >= 0.95, f"Kill rate {kill_rate:.1%} below 95%; survivors={survivors}"
