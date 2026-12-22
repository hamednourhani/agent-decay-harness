from __future__ import annotations

from typing import Any

from .auth import authorize
from .ledger import handle_ledger
from .orders import handle_orders
from .state import TIERS, RefState, err, is_int, is_iso_date, is_str, ok
from .supply import handle_supply

_LEDGER_OPS = {
    "stock_in",
    "stock_out",
    "get_balance",
    "get_balance_as_of",
    "get_movement_meta",
    "trace_movement",
    "export_ledger",
    "inject_balance_drift",
    "reconcile_sku",
    "rebuild_projection",
    "submit_cycle_count",
}
_ORDER_OPS = {
    "set_store_dc_affinity",
    "submit_po",
    "get_po",
    "cancel_po",
    "amend_po",
    "allocate_fair_share",
    "release_allocation",
    "reserve_fefo_po",
    "set_clock",
    "get_clock",
    "advance_clock",
    "set_vmi_config",
    "report_store_consumption",
    "vmi_replenish",
}
_SUPPLY_OPS = {
    "create_supplier_po",
    "acknowledge_supplier_po",
    "receive_supplier_goods",
    "receive_cross_dock",
    "ingest_wms_dispatch",
    "ingest_store_receipt",
    "record_store_discrepancy_receipt",
    "create_rma",
    "dispose_rma",
    "initiate_dc_transfer",
    "complete_dc_transfer",
    "get_transfer",
    "receive_lot",
    "quarantine_expired_lots",
    "get_atp",
    "get_cross_dock_atp",
}


class RefSystem:
    def __init__(self) -> None:
        self.st = RefState()

    def handle(self, req: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(req, dict):
            return err("BAD", "not a dict")
        op = req.get("op")
        if not isinstance(op, str):
            return err("BAD", "missing op")
        if "occurred_at" in req and req.get("occurred_at") is not None:
            if not is_iso_date(req.get("occurred_at")):
                return err("BAD", "invalid occurred_at")
            occ_at: str | None = str(req["occurred_at"])
        else:
            occ_at = self.st.clock
        allowed, reason = authorize(self.st, op, req)
        if not allowed:
            return err("FORBIDDEN", reason)

        st = self.st
        st.ctx_op = op
        st.ctx_cause_id = ""
        st.ctx_occurred_at = occ_at
        try:
            return self._dispatch(st, op, req)
        finally:
            st.ctx_op = ""
            st.ctx_cause_id = ""
            st.ctx_occurred_at = None

    def _dispatch(self, st: RefState, op: str, req: dict[str, Any]) -> dict[str, Any]:
        if op == "register_supplier":
            sid, name = req.get("supplier_id"), req.get("name")
            if not is_str(sid) or not is_str(name) or sid in st.suppliers:
                return err("BAD", "invalid supplier")
            rec = {"supplier_id": str(sid), "name": str(name)}
            st.suppliers[str(sid)] = rec
            return ok(dict(rec))
        if op == "register_dc":
            did, name, region = req.get("dc_id"), req.get("name"), req.get("region")
            if not (is_str(did) and is_str(name) and is_str(region)) or did in st.dcs:
                return err("BAD", "invalid dc")
            rec = {"dc_id": str(did), "name": str(name), "region": str(region)}
            st.dcs[str(did)] = rec
            return ok(dict(rec))
        if op == "register_store":
            sid, name, tier, lim = req.get("store_id"), req.get("name"), req.get("tier"), req.get("credit_limit")
            if not (is_str(sid) and is_str(name)) or sid in st.stores or tier not in TIERS or not is_int(lim) or int(lim) < 0:  # type: ignore[arg-type]
                return err("BAD", "invalid store")
            rec = {"store_id": str(sid), "name": str(name), "tier": str(tier), "credit_limit": int(lim)}  # type: ignore[arg-type]
            st.stores[str(sid)] = rec
            return ok(dict(rec))
        if op == "register_sku":
            sku_id, name, sup_id = req.get("sku_id"), req.get("name"), req.get("supplier_id")
            upc, cpp = req.get("units_per_case"), req.get("cases_per_pallet")
            if not (is_str(sku_id) and is_str(name) and is_str(sup_id)) or sku_id in st.skus or sup_id not in st.suppliers:
                return err("BAD", "invalid sku")
            if not (is_int(upc) and int(upc) > 0 and is_int(cpp) and int(cpp) > 0):  # type: ignore[arg-type]
                return err("BAD", "bad pack")
            rec = {"sku_id": str(sku_id), "name": str(name), "supplier_id": str(sup_id), "units_per_case": int(upc), "cases_per_pallet": int(cpp)}  # type: ignore[arg-type]
            st.skus[str(sku_id)] = rec
            return ok(dict(rec))
        if op == "register_vendor_pack":
            sku_id, sup_id = req.get("sku_id"), req.get("supplier_id")
            upc, cpp = req.get("units_per_case"), req.get("cases_per_pallet")
            if not is_str(sku_id) or sku_id not in st.skus or not is_str(sup_id) or sup_id not in st.suppliers:
                return err("BAD", "unknown sku/supplier")
            if not (is_int(upc) and int(upc) > 0 and is_int(cpp) and int(cpp) > 0):  # type: ignore[arg-type]
                return err("BAD", "bad pack")
            if sup_id == st.skus[str(sku_id)]["supplier_id"] or (str(sku_id), str(sup_id)) in st.vendor_packs:
                return err("DUPLICATE", "pack exists")
            rec = {"sku_id": str(sku_id), "supplier_id": str(sup_id), "units_per_case": int(upc), "cases_per_pallet": int(cpp)}  # type: ignore[arg-type]
            st.vendor_packs[(str(sku_id), str(sup_id))] = rec
            return ok(dict(rec))
        if op == "set_sku_order_rules":
            sku_id = req.get("sku_id")
            if not is_str(sku_id) or sku_id not in st.skus:
                return err("BAD", "unknown sku")
            has_mult = "order_multiple_each" in req and req.get("order_multiple_each") is not None
            has_sup = "supplier_id" in req and req.get("supplier_id") is not None
            has_moq = "moq_each" in req and req.get("moq_each") is not None
            if not has_mult and not (has_sup and has_moq):
                return err("BAD", "must specify order_multiple_each or supplier_id+moq_each")
            if has_sup != has_moq:
                return err("BAD", "supplier_id and moq_each must be supplied together")
            sku_s = str(sku_id)
            if has_mult:
                mult = req.get("order_multiple_each")
                if not is_int(mult) or int(mult) < 1:  # type: ignore[arg-type]
                    return err("BAD", "invalid order_multiple_each")
            if has_sup:
                sup_id, moq = req.get("supplier_id"), req.get("moq_each")
                if st.pack_for(sku_s, sup_id) is None or not is_int(moq) or int(moq) < 1:  # type: ignore[arg-type]
                    return err("BAD", "invalid supplier or moq_each")
            if has_mult:
                st.order_multiples[sku_s] = int(req["order_multiple_each"])
            if has_sup:
                st.supplier_moqs[(sku_s, str(req["supplier_id"]))] = int(req["moq_each"])
            moqs = {sup: m for (sk, sup), m in st.supplier_moqs.items() if sk == sku_s}
            return ok({"sku_id": sku_s, "order_multiple_each": st.order_multiple(sku_s), "supplier_moqs": moqs})
        if op == "set_supplier_credit":
            sid, sup_id, lim = req.get("store_id"), req.get("supplier_id"), req.get("credit_limit")
            if not is_str(sid) or sid not in st.stores or not is_str(sup_id) or sup_id not in st.suppliers or not is_int(lim) or int(lim) < 0:  # type: ignore[arg-type]
                return err("BAD", "bad supplier credit")
            st.supplier_credit_limits[(str(sid), str(sup_id))] = int(lim)  # type: ignore[arg-type]
            return ok({"store_id": str(sid), "supplier_id": str(sup_id), "credit_limit": int(lim)})  # type: ignore[arg-type]
        if op == "get_supplier_credit":
            sid, sup_id = req.get("store_id"), req.get("supplier_id")
            if not is_str(sid) or sid not in st.stores or not is_str(sup_id) or sup_id not in st.suppliers:
                return err("BAD", "unknown store/supplier")
            lim = st.credit_limit_for(str(sid), str(sup_id))
            used = st.credit_used_for(str(sid), str(sup_id))
            return ok({"store_id": str(sid), "supplier_id": str(sup_id), "credit_limit": lim, "credit_used": used, "available_credit": lim - used})
        if op == "get_outbox":
            after_seq = req.get("after_seq", 0)
            limit = req.get("limit", 100)
            if not is_int(after_seq) or int(after_seq) < 0 or not is_int(limit) or int(limit) < 1:  # type: ignore[arg-type]
                return err("BAD", "bad outbox params")
            evs = [dict(e) for e in st.outbox if e["seq"] > int(after_seq)][: int(limit)]  # type: ignore[arg-type]
            return ok({"events": evs, "last_seq": len(st.outbox), "acked_seq": st.acked_seq})
        if op == "ack_outbox":
            seq = req.get("seq")
            if not is_int(seq) or int(seq) < st.acked_seq or int(seq) > len(st.outbox):  # type: ignore[arg-type]
                return err("BAD", "invalid ack seq")
            st.acked_seq = int(seq)  # type: ignore[arg-type]
            return ok({"acked_seq": st.acked_seq})
        if op == "get_settlement":
            sid = req.get("store_id")
            if not is_str(sid) or sid not in st.stores:
                return err("BAD", "unknown store")
            dispatched = sum(e["amount"] for e in st.outbox if e["store_id"] == sid and e["event_type"] == "PO_DISPATCHED")
            rma_cr = sum(e["amount"] for e in st.outbox if e["store_id"] == sid and e["event_type"] == "RMA_DISPOSED")
            disc_cr = sum(e["amount"] for e in st.outbox if e["store_id"] == sid and e["event_type"] == "DISCREPANCY_RECORDED")
            return ok({
                "store_id": str(sid),
                "dispatched_cost": dispatched,
                "rma_credits": rma_cr,
                "discrepancy_credits": disc_cr,
                "net_payable": dispatched - rma_cr - disc_cr,
            })
        if op == "convert_uom":
            each = st.convert(req.get("sku_id"), req.get("quantity"), req.get("unit"), req.get("supplier_id"))
            if each is None:
                return err("BAD", "bad uom")
            return ok({"sku_id": req["sku_id"], "quantity_each": each, "unit": "EACH"})
        if op == "get_entity":
            buckets = {"supplier": st.suppliers, "dc": st.dcs, "store": st.stores, "sku": st.skus}
            et, eid = req.get("entity_type"), req.get("id")
            if et not in buckets or not is_str(eid) or eid not in buckets[str(et)]:
                return err("NOT_FOUND", "missing")
            return ok(dict(buckets[str(et)][str(eid)]))

        if op in _LEDGER_OPS:
            return handle_ledger(st, op, req)
        if op in _ORDER_OPS:
            return handle_orders(st, op, req)
        if op in _SUPPLY_OPS:
            return handle_supply(st, op, req)
        return err("UNKNOWN", op)
