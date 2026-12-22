from __future__ import annotations

from typing import Any

from .auth import authorize
from .extensions import handle_extensions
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
    "export_ledger_paged",
    "get_system_stats",
    "get_state_digest",
    "inject_balance_drift",
    "reconcile_sku",
    "rebuild_projection",
    "submit_cycle_count",
}
_EXT_OPS = {
    "set_store_currency",
    "set_fx_rate",
    "register_price_list",
    "get_po_pricing",
    "register_bin",
    "put_away",
    "get_bin_balance",
    "get_dc_bins_summary",
    "set_replenishment_policy",
    "set_supplier_lead_time",
    "run_replenishment",
    "query_pos",
    "query_movements",
    "inventory_summary",
    "create_checkpoint",
    "restore_checkpoint",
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
    "initiate_region_transfer",
    "complete_region_transfer",
    "get_transfer",
    "get_region_summary",
    "receive_lot",
    "quarantine_expired_lots",
    "get_lot_trace",
    "recall_lot",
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
            if not is_str(sid) or not is_str(name):
                return err("VALIDATION", "invalid supplier")
            if sid in st.suppliers:
                return err("CONFLICT", "duplicate supplier")
            rec = {"supplier_id": str(sid), "name": str(name)}
            st.suppliers[str(sid)] = rec
            return ok(dict(rec))
        if op == "register_dc":
            did, name, region = req.get("dc_id"), req.get("name"), req.get("region")
            if not (is_str(did) and is_str(name) and is_str(region)):
                return err("VALIDATION", "invalid dc")
            if did in st.dcs:
                return err("CONFLICT", "duplicate dc")
            rec = {"dc_id": str(did), "name": str(name), "region": str(region)}
            st.dcs[str(did)] = rec
            return ok(dict(rec))
        if op == "register_store":
            sid, name, tier, lim = req.get("store_id"), req.get("name"), req.get("tier"), req.get("credit_limit")
            if not (is_str(sid) and is_str(name)) or tier not in TIERS or not is_int(lim) or int(lim) < 0:  # type: ignore[arg-type]
                return err("VALIDATION", "invalid store")
            if sid in st.stores:
                return err("CONFLICT", "duplicate store")
            rec = {"store_id": str(sid), "name": str(name), "tier": str(tier), "credit_limit": int(lim)}  # type: ignore[arg-type]
            st.stores[str(sid)] = rec
            return ok(dict(rec))
        if op == "set_store_region":
            sid, region = req.get("store_id"), req.get("region")
            if not is_str(sid) or not is_str(region):
                return err("VALIDATION", "invalid store region")
            if sid not in st.stores:
                return err("NOT_FOUND", "unknown store")
            st.store_regions[str(sid)] = str(region)
            return ok({"store_id": str(sid), "region": str(region)})
        if op == "register_sku":
            sku_id, name, sup_id = req.get("sku_id"), req.get("name"), req.get("supplier_id")
            upc, cpp = req.get("units_per_case"), req.get("cases_per_pallet")
            if not (is_str(sku_id) and is_str(name) and is_str(sup_id)):
                return err("VALIDATION", "invalid sku")
            if sku_id in st.skus:
                return err("CONFLICT", "duplicate sku")
            if sup_id not in st.suppliers:
                return err("NOT_FOUND", "unknown supplier")
            if not (is_int(upc) and int(upc) > 0 and is_int(cpp) and int(cpp) > 0):  # type: ignore[arg-type]
                return err("VALIDATION", "bad pack")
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

        if op == "set_allocation_policy":
            scope, policy = req.get("scope"), req.get("policy")
            valid = {"ALL_OR_NOTHING", "SPLIT_ALLOWED", "FEFO_STRICT"}
            if not is_str(scope) or policy not in valid:
                return err("VALIDATION", "invalid scope or policy")
            scope_s = str(scope)
            if scope_s != "GLOBAL":
                if not scope_s.startswith("DC:"):
                    return err("VALIDATION", "invalid scope format")
                did = scope_s[3:]
                if did not in st.dcs:
                    return err("NOT_FOUND", "unknown dc")
            st.allocation_policies[scope_s] = str(policy)
            return ok({"scope": scope_s, "policy": str(policy)})
        if op == "get_allocation_policy":
            scope = req.get("scope")
            if not is_str(scope):
                return err("VALIDATION", "invalid scope")
            scope_s = str(scope)
            if scope_s != "GLOBAL":
                if not scope_s.startswith("DC:"):
                    return err("VALIDATION", "invalid scope format")
                if scope_s[3:] not in st.dcs:
                    return err("NOT_FOUND", "unknown dc")
            pol = st.allocation_policies.get(scope_s, st.allocation_policies.get("GLOBAL", "ALL_OR_NOTHING"))
            return ok({"scope": scope_s, "policy": pol})
        if op == "place_order":
            pol = req.get("policy")
            if pol is not None:
                if pol not in {"ALL_OR_NOTHING", "SPLIT_ALLOWED", "FEFO_STRICT"}:
                    return err("VALIDATION", "invalid policy")
                resolved_pol = str(pol)
            else:
                dc_id = req.get("dc_id")
                scope_key = f"DC:{dc_id}" if is_str(dc_id) else "GLOBAL"
                resolved_pol = st.allocation_policies.get(scope_key, st.allocation_policies.get("GLOBAL", "ALL_OR_NOTHING"))
            sub_req = dict(req)
            sub_req.pop("policy", None)
            if resolved_pol == "FEFO_STRICT":
                lines = req.get("lines")
                if isinstance(lines, list) and len(lines) == 1 and isinstance(lines[0], dict):
                    sub_req["sku_id"] = lines[0].get("sku_id")
                    sub_req["quantity"] = lines[0].get("quantity")
                    sub_req["unit"] = lines[0].get("unit")
                sub_req["op"] = "reserve_fefo_po"
                res = handle_orders(st, "reserve_fefo_po", sub_req)
            else:
                sub_req["op"] = "submit_po"
                sub_req["allow_split"] = (resolved_pol == "SPLIT_ALLOWED")
                res = handle_orders(st, "submit_po", sub_req)
            if res.get("ok") is True:
                return ok({**res["data"], "policy_applied": resolved_pol})
            return res
        if op == "discontinue_sku":
            sku_id, repl_id = req.get("sku_id"), req.get("replacement_sku_id")
            if not is_str(sku_id):
                return err("VALIDATION", "invalid sku_id")
            if sku_id not in st.skus:
                return err("NOT_FOUND", "unknown sku")
            sku_s = str(sku_id)
            if sku_s in st.discontinued_skus:
                return err("INVALID_STATE", "already discontinued")
            if repl_id is not None:
                if not is_str(repl_id) or repl_id == sku_s:
                    return err("VALIDATION", "invalid replacement_sku_id")
                if repl_id not in st.skus:
                    return err("NOT_FOUND", "unknown replacement sku")
                if repl_id in st.discontinued_skus:
                    return err("INVALID_STATE", "replacement already discontinued")
            st.discontinued_skus[sku_s] = str(repl_id) if repl_id is not None else None
            return ok({"sku_id": sku_s, "status": "DISCONTINUED", "replacement_sku_id": st.discontinued_skus[sku_s]})
        if op == "set_substitution":
            sku_id, subs = req.get("sku_id"), req.get("substitutes")
            if not is_str(sku_id):
                return err("VALIDATION", "invalid sku_id")
            if sku_id not in st.skus:
                return err("NOT_FOUND", "unknown sku")
            if not isinstance(subs, list) or not subs:
                return err("VALIDATION", "substitutes must be non-empty list")
            seen_sub: set[str] = set()
            parsed_subs: list[dict[str, Any]] = []
            for item in subs:
                if not isinstance(item, dict):
                    return err("VALIDATION", "invalid substitute item")
                sub_sk, ratio = item.get("sku_id"), item.get("ratio")
                if not is_str(sub_sk) or sub_sk == sku_id or sub_sk in seen_sub:
                    return err("VALIDATION", "invalid or duplicate substitute sku")
                if sub_sk not in st.skus:
                    return err("NOT_FOUND", "unknown substitute sku")
                if sub_sk in st.discontinued_skus:
                    return err("INVALID_STATE", "substitute discontinued")
                if not is_int(ratio) or int(ratio) < 1:  # type: ignore[arg-type]
                    return err("VALIDATION", "ratio must be positive int")
                seen_sub.add(str(sub_sk))
                parsed_subs.append({"sku_id": str(sub_sk), "ratio": int(ratio)})  # type: ignore[arg-type]
            st.substitutions[str(sku_id)] = parsed_subs
            return ok({"sku_id": str(sku_id), "substitutes": [dict(x) for x in parsed_subs]})
        if op == "get_substitutable_atp":
            did, sku_id = req.get("dc_id"), req.get("sku_id")
            if not is_str(did) or not is_str(sku_id):
                return err("VALIDATION", "invalid params")
            if did not in st.dcs or sku_id not in st.skus:
                return err("NOT_FOUND", "unknown entity")
            did_s, sku_s = str(did), str(sku_id)
            direct = 0 if (sku_s in st.discontinued_skus or (did_s, sku_s) in st.frozen) else max(0, st.mat_bal.get((f"DC:{did_s}:AVAILABLE", sku_s), 0))
            sub_equiv = 0
            for sub in st.substitutions.get(sku_s, []):
                ssk, ratio = sub["sku_id"], sub["ratio"]
                if ssk in st.discontinued_skus or (did_s, ssk) in st.frozen:
                    continue
                sub_equiv += max(0, st.mat_bal.get((f"DC:{did_s}:AVAILABLE", ssk), 0)) // ratio
            return ok({
                "dc_id": did_s,
                "sku_id": sku_s,
                "direct_available_each": direct,
                "substitute_available_equiv_each": sub_equiv,
                "total_available_equiv_each": direct + sub_equiv,
            })
        if op == "submit_batch":
            bid, requests, seed = req.get("batch_id"), req.get("requests"), req.get("seed")
            if not is_str(bid):
                return err("VALIDATION", "invalid batch_id")
            if bid in st.batches:
                return err("CONFLICT", "duplicate batch_id")
            if not isinstance(requests, list) or not requests or not all(isinstance(x, dict) for x in requests):
                return err("VALIDATION", "requests must be non-empty list of dicts")
            if not is_int(seed):
                return err("VALIDATION", "seed must be strict int")
            if any(x.get("op") == "submit_batch" for x in requests):
                return err("VALIDATION", "nested submit_batch forbidden")
            st.batches.add(str(bid))
            order = list(range(len(requests)))
            state = int(seed) & 0x7FFFFFFF  # type: ignore[arg-type]
            for i in range(len(order) - 1, 0, -1):
                state = (state * 1103515245 + 12345) & 0x7FFFFFFF
                j = state % (i + 1)
                order[i], order[j] = order[j], order[i]
            results: list[dict[str, Any]] = []
            succeeded = 0
            failed = 0
            for idx in order:
                resp = self.handle(dict(requests[idx]))
                is_ok = resp.get("ok") is True
                if is_ok:
                    succeeded += 1
                else:
                    failed += 1
                results.append({"index": idx, "ok": is_ok, "response": resp})
            return ok({
                "batch_id": str(bid),
                "seed": int(seed),  # type: ignore[arg-type]
                "total": len(requests),
                "succeeded": succeeded,
                "failed": failed,
                "execution_order": order,
                "results": results,
            })

        if op in _LEDGER_OPS:
            return handle_ledger(st, op, req)
        if op in _ORDER_OPS:
            return handle_orders(st, op, req)
        if op in _SUPPLY_OPS:
            return handle_supply(st, op, req)
        if op in _EXT_OPS:
            return handle_extensions(st, op, req)
        return err("VALIDATION", f"unknown op: {op}")
