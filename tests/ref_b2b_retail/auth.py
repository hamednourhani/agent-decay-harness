from __future__ import annotations

from typing import Any

from .state import ACTOR_TYPES, RefState, is_str

_ADMIN_ONLY_OPS = {
    "register_supplier",
    "register_dc",
    "register_store",
    "register_sku",
    "register_vendor_pack",
    "set_sku_order_rules",
    "set_store_dc_affinity",
    "allocate_fair_share",
    "release_allocation",
    "inject_balance_drift",
    "reconcile_sku",
    "rebuild_projection",
    "dispose_rma",
    "set_clock",
    "advance_clock",
    "set_vmi_config",
    "record_store_discrepancy_receipt",
    "set_supplier_credit",
    "ack_outbox",
    "set_store_region",
    "submit_batch",
    "set_allocation_policy",
    "discontinue_sku",
    "set_substitution",
    "recall_lot",
    "set_store_currency",
    "set_fx_rate",
    "register_price_list",
    "register_bin",
    "set_replenishment_policy",
    "set_supplier_lead_time",
    "run_replenishment",
    "create_checkpoint",
    "restore_checkpoint",
}

_WMS_OPS = {
    "ingest_wms_dispatch",
    "ingest_store_receipt",
    "stock_in",
    "stock_out",
    "receive_lot",
    "quarantine_expired_lots",
    "initiate_dc_transfer",
    "complete_dc_transfer",
    "initiate_region_transfer",
    "complete_region_transfer",
    "submit_cycle_count",
    "put_away",
}

_STORE_OPS = {
    "submit_po",
    "reserve_fefo_po",
    "place_order",
    "cancel_po",
    "amend_po",
    "ingest_store_receipt",
    "create_rma",
    "report_store_consumption",
}

_SUPPLIER_OPS = {
    "create_supplier_po",
    "acknowledge_supplier_po",
    "receive_supplier_goods",
    "receive_cross_dock",
    "vmi_replenish",
}

_READ_OPS = {
    "get_entity",
    "convert_uom",
    "get_balance",
    "export_ledger",
    "get_po",
    "get_transfer",
    "get_atp",
    "get_cross_dock_atp",
    "get_clock",
    "get_supplier_credit",
    "get_outbox",
    "get_settlement",
    "get_movement_meta",
    "get_balance_as_of",
    "trace_movement",
    "get_region_summary",
    "get_allocation_policy",
    "get_substitutable_atp",
    "get_lot_trace",
    "get_po_pricing",
    "get_bin_balance",
    "get_dc_bins_summary",
    "query_pos",
    "query_movements",
    "inventory_summary",
    "get_system_stats",
    "export_ledger_paged",
    "get_state_digest",
}


def authorize(st: RefState, op: str, req: dict[str, Any]) -> tuple[bool, str]:
    raw = req.get("actor")
    if raw is None:
        return True, ""
    if not isinstance(raw, dict):
        return False, "actor must be a dict"
    atype, aid = raw.get("type"), raw.get("id")
    if atype not in ACTOR_TYPES or not is_str(aid):
        return False, "invalid actor"
    if op in _READ_OPS or atype in {"SYSTEM", "ADMIN"}:
        return True, ""
    if op in _ADMIN_ONLY_OPS:
        return False, f"{atype} not allowed for {op}"
    if atype == "WMS":
        return (op in _WMS_OPS), f"WMS not allowed for {op}"
    if atype == "STORE":
        if op not in _STORE_OPS:
            return False, f"STORE not allowed for {op}"
        target_store = req.get("store_id")
        if op in {"cancel_po", "amend_po", "ingest_store_receipt"}:
            po_id = req.get("po_id")
            if is_str(po_id) and str(po_id) in st.pos:
                target_store = st.pos[str(po_id)]["store_id"]
            else:
                return True, ""
        if target_store != aid:
            return False, "STORE actor mismatch"
        return True, ""
    if atype == "SUPPLIER":
        if op not in _SUPPLIER_OPS:
            return False, f"SUPPLIER not allowed for {op}"
        target_sup = req.get("supplier_id")
        if op in {"acknowledge_supplier_po", "receive_supplier_goods", "receive_cross_dock"}:
            spo_id = req.get("spo_id")
            if is_str(spo_id) and str(spo_id) in st.spos:
                target_sup = st.spos[str(spo_id)]["supplier_id"]
            else:
                return True, ""
        if target_sup != aid:
            return False, "SUPPLIER actor mismatch"
        return True, ""
    return False, "unauthorized"
