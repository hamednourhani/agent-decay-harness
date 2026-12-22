from __future__ import annotations

from typing import Any

from .ledger import append_movement
from .state import RefState, err, is_int, is_iso_date, is_str, ok


def handle_supply(st: RefState, op: str, req: dict[str, Any]) -> dict[str, Any]:
    if op == "create_supplier_po":
        spo_id, sup_id, did, sku_id = req.get("spo_id"), req.get("supplier_id"), req.get("dc_id"), req.get("sku_id")
        if not is_str(spo_id) or spo_id in st.spos or not is_str(sup_id) or sup_id not in st.suppliers or not is_str(did) or did not in st.dcs:
            return err("VALIDATION", "bad spo")
        if is_str(sku_id) and str(sku_id) in st.discontinued_skus:
            return err("INVALID_STATE", "sku discontinued")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"), sup_id)
        if each is None:
            return err("WRONG_SUPPLIER", "bad pack or supplier")
        pack = st.pack_for(sku_id, sup_id)
        assert pack is not None
        upc = pack[0]
        moq = st.supplier_moqs.get((str(sku_id), str(sup_id)), 1)
        if each < moq or each % upc != 0:
            return err("MOQ_CASE", "violates MOQ or whole supplier case")
        rec = {
            "spo_id": str(spo_id),
            "supplier_id": str(sup_id),
            "dc_id": str(did),
            "sku_id": str(sku_id),
            "ordered_each": each,
            "received_each": 0,
            "status": "CREATED",
        }
        st.spos[str(spo_id)] = rec
        return ok(dict(rec))

    if op == "acknowledge_supplier_po":
        spo_id = req.get("spo_id")
        if not is_str(spo_id) or spo_id not in st.spos or st.spos[str(spo_id)]["status"] != "CREATED":
            return err("BAD", "cannot ack")
        st.spos[str(spo_id)]["status"] = "ACKNOWLEDGED"
        return ok(dict(st.spos[str(spo_id)]))

    if op == "receive_supplier_goods":
        grn_id, spo_id = req.get("grn_id"), req.get("spo_id")
        if not is_str(grn_id) or grn_id in st.grns or not is_str(spo_id) or spo_id not in st.spos:
            return err("BAD", "bad grn")
        spo = st.spos[str(spo_id)]
        if spo["status"] not in {"ACKNOWLEDGED", "PARTIALLY_RECEIVED"}:
            return err("BAD_STATE", "not receivable")
        each = st.convert(spo["sku_id"], req.get("quantity"), req.get("unit"), spo["supplier_id"])
        if each is None or spo["received_each"] + each > spo["ordered_each"]:
            return err("OVER_RECEIPT", "exceeds ordered")
        st.grns.add(str(grn_id))
        st.ctx_cause_id = str(spo_id)
        append_movement(st, st.next_mv(), "EXTERNAL_VENDOR", f"DC:{spo['dc_id']}:AVAILABLE", spo["sku_id"], each)
        spo["received_each"] += each
        spo["status"] = "RECEIVED" if spo["received_each"] == spo["ordered_each"] else "PARTIALLY_RECEIVED"
        st.emit("SPO_RECEIVED", str(spo_id), None, spo["dc_id"], spo["sku_id"], each, 0)
        return ok({
            "grn_id": grn_id,
            "spo_id": spo_id,
            "dc_id": spo["dc_id"],
            "sku_id": spo["sku_id"],
            "received_each": each,
            "total_received_each": spo["received_each"],
            "status": spo["status"],
        })

    if op == "receive_cross_dock":
        grn_id, spo_id, target_id = req.get("grn_id"), req.get("spo_id"), req.get("target_po_id")
        if not is_str(grn_id) or grn_id in st.grns or not is_str(spo_id) or spo_id not in st.spos:
            return err("BAD", "bad grn/spo")
        if not is_str(target_id) or target_id not in st.pos:
            return err("BAD", "bad target_po_id")
        spo = st.spos[str(spo_id)]
        if spo["status"] not in {"ACKNOWLEDGED", "PARTIALLY_RECEIVED"}:
            return err("BAD_STATE", "spo not receivable")
        tpo = st.pos[str(target_id)]
        if tpo["status"] != "BACKORDERED" or len(tpo["lines"]) != 1:
            return err("BAD_STATE", "target must be single-line BACKORDERED")
        ln = tpo["lines"][0]
        if tpo["dc_id"] != spo["dc_id"] or ln["sku_id"] != spo["sku_id"]:
            return err("MISMATCH", "dc/sku mismatch")
        did, sku_id, sup_id = spo["dc_id"], spo["sku_id"], spo["supplier_id"]
        if (did, sku_id) in st.frozen:
            return err("FROZEN", "frozen")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"), sup_id)
        if each is None or spo["received_each"] + each > spo["ordered_each"] or each > ln["quantity_each"]:
            return err("BAD", "invalid cross-dock qty")
        meta = st.po_meta.get(str(target_id), {})
        uprice = int(meta.get("unit_price", 0))
        cost = each * uprice
        sid = tpo["store_id"]
        if st.credit_used_for(sid, sup_id) + cost > st.credit_limit_for(sid, sup_id):
            return err("CREDIT", "credit exceeded")
        st.grns.add(str(grn_id))
        st.ctx_cause_id = str(grn_id)
        append_movement(st, st.next_mv(), "EXTERNAL_VENDOR", f"DC:{did}:INBOUND_DOCK", sku_id, each)
        append_movement(st, st.next_mv(), f"DC:{did}:INBOUND_DOCK", f"DC:{did}:OUTBOUND_STAGING", sku_id, each)
        spo["received_each"] += each
        spo["status"] = "RECEIVED" if spo["received_each"] == spo["ordered_each"] else "PARTIALLY_RECEIVED"
        st.charge_credit(sid, sup_id, cost)
        rem = ln["quantity_each"] - each
        if rem == 0:
            tpo["status"] = "STAGED"
            tpo["total_cost"] = cost
            meta["supplier_costs"] = {sup_id: cost}
            staged_id = str(target_id)
        else:
            seq = int(meta.get("cd_seq", 0)) + 1
            meta["cd_seq"] = seq
            staged_id = f"{target_id}-CD-{seq}"
            st.pos[staged_id] = {
                "po_id": staged_id,
                "store_id": sid,
                "dc_id": did,
                "status": "STAGED",
                "total_cost": cost,
                "lines": [{"sku_id": sku_id, "quantity_each": each}],
            }
            st.po_order.append(staged_id)
            st.po_meta[staged_id] = {
                "unit_price": uprice,
                "expires_at": None,
                "parent_id": None,
                "fefo": False,
                "supplier_costs": {sup_id: cost},
                "sku_supplier": {sku_id: sup_id},
            }
            ln["quantity_each"] = rem
            tpo["total_cost"] = (rem * uprice) if tpo["total_cost"] > 0 else 0
        st.emit("PO_STAGED", staged_id, sid, did, sku_id, each, cost)
        return ok({
            "grn_id": grn_id,
            "spo_id": spo_id,
            "dc_id": did,
            "sku_id": sku_id,
            "target_po_id": target_id,
            "staged_po_id": staged_id,
            "staged_each": each,
            "remaining_backorder_each": rem,
            "spo_status": spo["status"],
        })

    if op == "ingest_wms_dispatch":
        eid, key, po_id, shp_id = req.get("event_id"), req.get("idempotency_key"), req.get("po_id"), req.get("shipment_id")
        if not (is_str(eid) and is_str(key) and is_str(po_id) and is_str(shp_id)):
            return err("VALIDATION", "missing fields")
        eid_s, key_s, po_s, shp_s = str(eid), str(key), str(po_id), str(shp_id)
        payload = (eid_s, key_s, po_s, shp_s)
        if eid_s in st.wms_by_event or key_s in st.wms_by_key:
            rec_e = st.wms_records.get(f"e:{eid_s}")
            rec_k = st.wms_records.get(f"k:{key_s}")
            if rec_e is not None and rec_k is not None and rec_e == rec_k == payload:
                return st.wms_by_event[eid_s]
            return err("IDEMPOTENCY_CONFLICT", "conflicting wms dispatch replay")
        if po_s not in st.pos:
            return err("NOT_FOUND", "missing po")
        po = st.pos[po_s]
        st.ctx_cause_id = po_s
        if po["status"] == "RECEIPT_PENDING_DISPATCH":
            if st.po_shipments.get(po_s) != shp_s:
                return err("VALIDATION", "shipment mismatch")
            total = 0
            for ln in po["lines"]:
                append_movement(st, st.next_mv(), f"DC:{po['dc_id']}:RESERVED", "IN_TRANSIT", ln["sku_id"], ln["quantity_each"])
                append_movement(st, st.next_mv(), "IN_TRANSIT", f"STORE:{po['store_id']}:ON_HAND", ln["sku_id"], ln["quantity_each"])
                total += ln["quantity_each"]
            po["status"] = "DELIVERED"
            meta = st.po_meta.get(po_s, {})
            for la in meta.get("lot_allocations", []):
                lot = st.lots.get(la["lot_id"])
                if lot is not None:
                    lot["in_transit_each"] = max(0, lot.get("in_transit_each", 0) - la["quantity_each"])
                    skey = (po["store_id"], la["lot_id"])
                    st.store_lot_on_hand[skey] = st.store_lot_on_hand.get(skey, 0) + la["quantity_each"]
            sku_ev = po["lines"][0]["sku_id"] if len(po["lines"]) == 1 else None
            st.emit("PO_DISPATCHED", po_s, po["store_id"], po["dc_id"], sku_ev, total, po["total_cost"])
            st.emit("GOODS_RECEIVED", po_s, po["store_id"], po["dc_id"], sku_ev, total, po["total_cost"])
            resp = ok({"event_id": eid_s, "idempotency_key": key_s, "po_id": po_s, "shipment_id": shp_s, "dc_id": po["dc_id"], "status": "DELIVERED", "total_dispatched_each": total})
            st.wms_by_event[eid_s] = resp
            st.wms_by_key[key_s] = resp
            st.wms_records[f"e:{eid_s}"] = payload
            st.wms_records[f"k:{key_s}"] = payload
            return resp
        if po["status"] not in {"RESERVED", "STAGED"}:
            return err("INVALID_STATE", "po not dispatchable")
        src_bucket = f"DC:{po['dc_id']}:OUTBOUND_STAGING" if po["status"] == "STAGED" else f"DC:{po['dc_id']}:RESERVED"
        total = 0
        for ln in po["lines"]:
            append_movement(st, st.next_mv(), src_bucket, "IN_TRANSIT", ln["sku_id"], ln["quantity_each"])
            total += ln["quantity_each"]
        po["status"] = "DISPATCHED"
        st.po_shipments[po_s] = shp_s
        meta = st.po_meta.get(po_s, {})
        meta["expires_at"] = None
        for la in meta.get("lot_allocations", []):
            lot = st.lots.get(la["lot_id"])
            if lot is not None:
                lot["reserved_each"] = max(0, lot["reserved_each"] - la["quantity_each"])
                lot["in_transit_each"] = lot.get("in_transit_each", 0) + la["quantity_each"]
        sku_ev = po["lines"][0]["sku_id"] if len(po["lines"]) == 1 else None
        st.emit("PO_DISPATCHED", po_s, po["store_id"], po["dc_id"], sku_ev, total, po["total_cost"])
        resp = ok({"event_id": eid_s, "idempotency_key": key_s, "po_id": po_s, "shipment_id": shp_s, "dc_id": po["dc_id"], "status": "DISPATCHED", "total_dispatched_each": total})
        st.wms_by_event[eid_s] = resp
        st.wms_by_key[key_s] = resp
        st.wms_records[f"e:{eid_s}"] = payload
        st.wms_records[f"k:{key_s}"] = payload
        return resp

    if op == "ingest_store_receipt":
        eid, key, po_id, shp_id = req.get("event_id"), req.get("idempotency_key"), req.get("po_id"), req.get("shipment_id")
        if not (is_str(eid) and is_str(key) and is_str(po_id) and is_str(shp_id)):
            return err("VALIDATION", "missing fields")
        eid_s, key_s, po_s, shp_s = str(eid), str(key), str(po_id), str(shp_id)
        payload = (eid_s, key_s, po_s, shp_s)
        if eid_s in st.rcp_by_event or key_s in st.rcp_by_key:
            rec_e = st.rcp_records.get(f"e:{eid_s}")
            rec_k = st.rcp_records.get(f"k:{key_s}")
            if rec_e is not None and rec_k is not None and rec_e == rec_k == payload:
                return st.rcp_by_event[eid_s]
            return err("IDEMPOTENCY_CONFLICT", "conflicting store receipt replay")
        if po_s not in st.pos:
            return err("NOT_FOUND", "missing po")
        po = st.pos[po_s]
        total = sum(ln["quantity_each"] for ln in po["lines"])
        if po["status"] == "DISPATCHED":
            if st.po_shipments.get(po_s) != shp_s:
                return err("VALIDATION", "shipment mismatch")
            st.ctx_cause_id = po_s
            for ln in po["lines"]:
                append_movement(st, st.next_mv(), "IN_TRANSIT", f"STORE:{po['store_id']}:ON_HAND", ln["sku_id"], ln["quantity_each"])
            po["status"] = "DELIVERED"
            meta = st.po_meta.get(po_s, {})
            for la in meta.get("lot_allocations", []):
                lot = st.lots.get(la["lot_id"])
                if lot is not None:
                    lot["in_transit_each"] = max(0, lot.get("in_transit_each", 0) - la["quantity_each"])
                    skey = (po["store_id"], la["lot_id"])
                    st.store_lot_on_hand[skey] = st.store_lot_on_hand.get(skey, 0) + la["quantity_each"]
            sku_ev = po["lines"][0]["sku_id"] if len(po["lines"]) == 1 else None
            st.emit("GOODS_RECEIVED", po_s, po["store_id"], po["dc_id"], sku_ev, total, po["total_cost"])
            resp = ok({"event_id": eid_s, "idempotency_key": key_s, "po_id": po_s, "shipment_id": shp_s, "store_id": po["store_id"], "status": "DELIVERED", "total_received_each": total, "anomaly": None})
            st.rcp_by_event[eid_s] = resp
            st.rcp_by_key[key_s] = resp
            st.rcp_records[f"e:{eid_s}"] = payload
            st.rcp_records[f"k:{key_s}"] = payload
            return resp
        if po["status"] == "RESERVED":
            st.po_shipments[po_s] = shp_s
            po["status"] = "RECEIPT_PENDING_DISPATCH"
            resp = ok({"event_id": eid_s, "idempotency_key": key_s, "po_id": po_s, "shipment_id": shp_s, "store_id": po["store_id"], "status": "RECEIPT_PENDING_DISPATCH", "total_received_each": total, "anomaly": "OUT_OF_ORDER_RECEIPT"})
            st.rcp_by_event[eid_s] = resp
            st.rcp_by_key[key_s] = resp
            st.rcp_records[f"e:{eid_s}"] = payload
            st.rcp_records[f"k:{key_s}"] = payload
            return resp
        return err("INVALID_STATE", "invalid po state")

    if op == "record_store_discrepancy_receipt":
        rid, po_id, sku_id = req.get("receipt_id"), req.get("po_id"), req.get("sku_id")
        good, dmg = req.get("good_each"), req.get("damaged_each")
        if not is_str(rid) or rid in st.disc_receipts or not is_str(po_id) or po_id not in st.pos or not is_str(sku_id):
            return err("BAD", "bad discrepancy")
        if not (is_int(good) and int(good) >= 0 and is_int(dmg) and int(dmg) >= 0):  # type: ignore[arg-type]
            return err("BAD", "bad qty")
        po = st.pos[str(po_id)]
        if po["status"] != "DISPATCHED":
            return err("BAD_STATE", "not dispatched")
        shipped = sum(ln["quantity_each"] for ln in po["lines"] if ln["sku_id"] == sku_id)
        g_i, d_i = int(good), int(dmg)  # type: ignore[arg-type]
        if shipped == 0 or g_i + d_i > shipped:
            return err("BAD", "qty mismatch")
        short = shipped - g_i - d_i
        loss = d_i + short
        st.ctx_cause_id = str(po_id)
        if g_i > 0:
            append_movement(st, st.next_mv(), "IN_TRANSIT", f"STORE:{po['store_id']}:ON_HAND", str(sku_id), g_i)
        if loss > 0:
            append_movement(st, st.next_mv(), "IN_TRANSIT", "LOSS:UNSELLABLE", str(sku_id), loss)
            uprice = int(st.po_meta.get(str(po_id), {}).get("unit_price", 0))
            st.emit("DISCREPANCY_RECORDED", str(po_id), po["store_id"], po["dc_id"], str(sku_id), loss, loss * uprice)
        st.disc_receipts.add(str(rid))
        po["status"] = "DELIVERED_WITH_DISCREPANCY" if loss > 0 else "DELIVERED"
        return ok({"receipt_id": rid, "po_id": po_id, "store_id": po["store_id"], "sku_id": sku_id, "shipped_each": shipped, "good_each": g_i, "damaged_each": d_i, "short_each": short, "status": po["status"]})

    if op == "create_rma":
        rma_id, sid, did, sku_id = req.get("rma_id"), req.get("store_id"), req.get("dc_id"), req.get("sku_id")
        ucredit, reason = req.get("unit_credit"), req.get("reason")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"))
        if not is_str(rma_id) or rma_id in st.rmas or sid not in st.stores or did not in st.dcs or each is None:
            return err("BAD", "bad rma")
        if not is_int(ucredit) or int(ucredit) < 0 or not is_str(reason):  # type: ignore[arg-type]
            return err("BAD", "bad credit/reason")
        sb = f"STORE:{sid}:ON_HAND"
        if st.mat_bal.get((sb, str(sku_id)), 0) < each:
            return err("INSUFFICIENT", "not enough store stock")
        st.ctx_cause_id = str(rma_id)
        append_movement(st, st.next_mv(), sb, f"DC:{did}:QUARANTINE", str(sku_id), each)
        tcredit = each * int(ucredit)  # type: ignore[arg-type]
        rec = {"rma_id": str(rma_id), "store_id": str(sid), "dc_id": str(did), "sku_id": str(sku_id), "quantity_each": each, "total_credit": tcredit, "reason": str(reason), "status": "IN_QUARANTINE"}
        st.rmas[str(rma_id)] = rec
        st.emit("RMA_CREATED", str(rma_id), str(sid), str(did), str(sku_id), each, tcredit)
        return ok(dict(rec))

    if op == "dispose_rma":
        rma_id, disp = req.get("rma_id"), req.get("disposition")
        if not is_str(rma_id) or rma_id not in st.rmas or st.rmas[str(rma_id)]["status"] != "IN_QUARANTINE":
            return err("BAD", "bad rma")
        rma = st.rmas[str(rma_id)]
        sup = st.skus[rma["sku_id"]]["supplier_id"]
        st.ctx_cause_id = str(rma_id)
        if disp == "RESTOCK":
            if (rma["dc_id"], rma["sku_id"]) in st.frozen:
                return err("FROZEN", "frozen")
            append_movement(st, st.next_mv(), f"DC:{rma['dc_id']}:QUARANTINE", f"DC:{rma['dc_id']}:AVAILABLE", rma["sku_id"], rma["quantity_each"])
            rma["status"] = "RESTOCKED"
        elif disp == "RETURN_TO_VENDOR":
            append_movement(st, st.next_mv(), f"DC:{rma['dc_id']}:QUARANTINE", f"VENDOR_CREDIT:{sup}", rma["sku_id"], rma["quantity_each"])
            rma["status"] = "RETURNED_TO_VENDOR"
        else:
            return err("BAD", "bad disposition")
        sid = rma["store_id"]
        st.refund_credit(sid, sup, rma["total_credit"])
        st.emit("RMA_DISPOSED", str(rma_id), sid, rma["dc_id"], rma["sku_id"], rma["quantity_each"], rma["total_credit"])
        out = dict(rma)
        out["store_credit_used"] = st.total_store_credit_used(sid)
        return ok(out)

    if op == "initiate_dc_transfer":
        tid, fdc, tdc, sku_id = req.get("transfer_id"), req.get("from_dc_id"), req.get("to_dc_id"), req.get("sku_id")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"))
        if not is_str(tid) or tid in st.transfers or fdc not in st.dcs or tdc not in st.dcs or fdc == tdc or each is None:
            return err("VALIDATION", "bad transfer")
        if st.dcs[str(fdc)]["region"] != st.dcs[str(tdc)]["region"]:
            return err("INVALID_STATE", "cross-region transfer requires initiate_region_transfer")
        if (str(fdc), str(sku_id)) in st.frozen or (str(tdc), str(sku_id)) in st.frozen:
            return err("FROZEN", "frozen")
        if st.mat_bal.get((f"DC:{fdc}:AVAILABLE", str(sku_id)), 0) < each:
            return err("INSUFFICIENT_STOCK", "insufficient")
        st.ctx_cause_id = str(tid)
        append_movement(st, st.next_mv(), f"DC:{fdc}:AVAILABLE", "IN_TRANSIT_INTER_DC", str(sku_id), each)
        rec = {"transfer_id": str(tid), "from_dc_id": str(fdc), "to_dc_id": str(tdc), "sku_id": str(sku_id), "quantity_each": each, "status": "IN_TRANSIT"}
        st.transfers[str(tid)] = rec
        return ok(dict(rec))

    if op == "initiate_region_transfer":
        tid, fdc, tdc, sku_id = req.get("transfer_id"), req.get("from_dc_id"), req.get("to_dc_id"), req.get("sku_id")
        if is_str(tid) and tid in st.region_transfers:
            return err("CONFLICT", "duplicate transfer_id")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"))
        if not is_str(tid) or fdc not in st.dcs or tdc not in st.dcs or each is None:
            return err("VALIDATION", "bad region transfer")
        freg, treg = st.dcs[str(fdc)]["region"], st.dcs[str(tdc)]["region"]
        if freg == treg:
            return err("INVALID_STATE", "same-region transfer not allowed")
        if (str(fdc), str(sku_id)) in st.frozen or (str(tdc), str(sku_id)) in st.frozen:
            return err("FROZEN", "frozen")
        if st.mat_bal.get((f"DC:{fdc}:AVAILABLE", str(sku_id)), 0) < each:
            return err("INSUFFICIENT_STOCK", "insufficient")
        st.ctx_cause_id = str(tid)
        append_movement(st, st.next_mv(), f"DC:{fdc}:AVAILABLE", f"IN_TRANSIT_REGION:{fdc}:{tdc}", str(sku_id), each)
        rec = {
            "transfer_id": str(tid),
            "from_dc_id": str(fdc),
            "to_dc_id": str(tdc),
            "from_region": freg,
            "to_region": treg,
            "sku_id": str(sku_id),
            "quantity_each": each,
            "status": "IN_TRANSIT",
        }
        st.region_transfers[str(tid)] = rec
        return ok(dict(rec))

    if op == "complete_region_transfer":
        tid = req.get("transfer_id")
        if not is_str(tid):
            return err("VALIDATION", "bad transfer_id")
        if tid not in st.region_transfers:
            return err("NOT_FOUND", "missing region transfer")
        tr = st.region_transfers[str(tid)]
        if tr["status"] != "IN_TRANSIT":
            return err("INVALID_STATE", "not in transit")
        if (tr["to_dc_id"], tr["sku_id"]) in st.frozen:
            return err("FROZEN", "dest frozen")
        st.ctx_cause_id = str(tid)
        append_movement(st, st.next_mv(), f"IN_TRANSIT_REGION:{tr['from_dc_id']}:{tr['to_dc_id']}", f"DC:{tr['to_dc_id']}:AVAILABLE", tr["sku_id"], tr["quantity_each"])
        tr["status"] = "COMPLETED"
        return ok(dict(tr))

    if op == "get_region_summary":
        region, sku_id = req.get("region"), req.get("sku_id")
        if not is_str(region) or not is_str(sku_id):
            return err("VALIDATION", "bad params")
        if sku_id not in st.skus:
            return err("NOT_FOUND", "unknown sku")
        reg_s, sku_s = str(region), str(sku_id)
        reg_dcs = [did for did, dc in st.dcs.items() if dc["region"] == reg_s]
        avail = sum(st.mat_bal.get((f"DC:{did}:AVAILABLE", sku_s), 0) for did in reg_dcs)
        resv = sum(st.mat_bal.get((f"DC:{did}:RESERVED", sku_s), 0) for did in reg_dcs)
        out_t = sum(
            tr["quantity_each"] for tr in st.region_transfers.values()
            if tr["status"] == "IN_TRANSIT" and tr["sku_id"] == sku_s and tr["from_region"] == reg_s
        )
        in_t = sum(
            tr["quantity_each"] for tr in st.region_transfers.values()
            if tr["status"] == "IN_TRANSIT" and tr["sku_id"] == sku_s and tr["to_region"] == reg_s
        )
        return ok({
            "region": reg_s,
            "sku_id": sku_s,
            "dc_available_each": avail,
            "dc_reserved_each": resv,
            "in_transit_outbound_each": out_t,
            "in_transit_inbound_each": in_t,
        })

    if op == "complete_dc_transfer":
        tid = req.get("transfer_id")
        if not is_str(tid) or tid not in st.transfers or st.transfers[str(tid)]["status"] != "IN_TRANSIT":
            return err("BAD", "cannot complete")
        tr = st.transfers[str(tid)]
        if (tr["to_dc_id"], tr["sku_id"]) in st.frozen:
            return err("FROZEN", "dest frozen")
        st.ctx_cause_id = str(tid)
        append_movement(st, st.next_mv(), "IN_TRANSIT_INTER_DC", f"DC:{tr['to_dc_id']}:AVAILABLE", tr["sku_id"], tr["quantity_each"])
        tr["status"] = "COMPLETED"
        return ok(dict(tr))

    if op == "get_transfer":
        tid = req.get("transfer_id")
        if not is_str(tid) or tid not in st.transfers:
            return err("NOT_FOUND", "missing")
        return ok(dict(st.transfers[str(tid)]))

    if op == "receive_lot":
        lid, did, sku_id, exp = req.get("lot_id"), req.get("dc_id"), req.get("sku_id"), req.get("expiry_date")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"), req.get("supplier_id"))
        if not is_str(lid) or lid in st.lots or did not in st.dcs or sku_id not in st.skus or each is None or not is_iso_date(exp):
            return err("BAD", "bad lot")
        if (str(did), str(sku_id)) in st.frozen:
            return err("FROZEN", "frozen")
        st.ctx_cause_id = str(lid)
        append_movement(st, st.next_mv(), "EXTERNAL_VENDOR", f"DC:{did}:AVAILABLE", str(sku_id), each)
        rec = {
            "lot_id": str(lid),
            "dc_id": str(did),
            "sku_id": str(sku_id),
            "expiry_date": str(exp),
            "status": "ACTIVE",
            "available_each": each,
            "reserved_each": 0,
            "in_transit_each": 0,
            "quarantined_each": 0,
            "expired_each": 0,
        }
        st.lots[str(lid)] = rec
        return ok({k: rec[k] for k in ("lot_id", "dc_id", "sku_id", "expiry_date", "available_each", "reserved_each", "expired_each")})

    if op == "get_lot_trace":
        lid = req.get("lot_id")
        if not is_str(lid):
            return err("VALIDATION", "bad lot_id")
        if lid not in st.lots:
            return err("NOT_FOUND", "missing lot")
        lot = st.lots[str(lid)]
        sb = sorted(
            ({"store_id": sid, "quantity_each": qty} for (sid, l_id), qty in st.store_lot_on_hand.items() if l_id == str(lid) and qty > 0),
            key=lambda x: x["store_id"],
        )
        return ok({
            "lot_id": lot["lot_id"],
            "dc_id": lot["dc_id"],
            "sku_id": lot["sku_id"],
            "expiry_date": lot["expiry_date"],
            "status": lot.get("status", "ACTIVE"),
            "available_each": lot["available_each"],
            "reserved_each": lot["reserved_each"],
            "in_transit_each": lot.get("in_transit_each", 0),
            "store_on_hand_each": sum(x["quantity_each"] for x in sb),
            "quarantined_each": lot.get("quarantined_each", 0),
            "expired_each": lot["expired_each"],
            "store_breakdown": sb,
        })

    if op == "recall_lot":
        lid, reason = req.get("lot_id"), req.get("reason")
        if not is_str(lid) or not is_str(reason):
            return err("VALIDATION", "bad recall params")
        if lid not in st.lots:
            return err("NOT_FOUND", "missing lot")
        lid_s, reason_s = str(lid), str(reason)
        lot = st.lots[lid_s]
        if lot.get("status", "ACTIVE") == "RECALLED":
            return err("INVALID_STATE", "lot already recalled")
        lot["status"] = "RECALLED"
        did_s, sku_s = lot["dc_id"], lot["sku_id"]
        st.ctx_cause_id = lid_s

        q_avail = lot["available_each"]
        if q_avail > 0:
            append_movement(st, st.next_mv(), f"DC:{did_s}:AVAILABLE", f"DC:{did_s}:QUARANTINE", sku_s, q_avail)
            lot["available_each"] = 0
            lot["quarantined_each"] = lot.get("quarantined_each", 0) + q_avail

        q_resv = 0
        repicked_pos: list[str] = []
        backordered_pos: list[str] = []
        for pid in st.po_order:
            po = st.pos[pid]
            meta = st.po_meta.get(pid, {})
            if po["status"] != "RESERVED" or not meta.get("fefo"):
                continue
            la_list = meta.get("lot_allocations", [])
            bad_qty = sum(la["quantity_each"] for la in la_list if la["lot_id"] == lid_s)
            if bad_qty <= 0:
                continue
            append_movement(st, st.next_mv(), f"DC:{did_s}:RESERVED", f"DC:{did_s}:QUARANTINE", sku_s, bad_qty)
            lot["reserved_each"] = max(0, lot["reserved_each"] - bad_qty)
            lot["quarantined_each"] = lot.get("quarantined_each", 0) + bad_qty
            q_resv += bad_qty
            remaining_allocs = [la for la in la_list if la["lot_id"] != lid_s]
            elig = [
                cand for cand in st.lots.values()
                if cand["dc_id"] == did_s and cand["sku_id"] == sku_s
                and cand.get("status", "ACTIVE") == "ACTIVE" and cand["available_each"] > 0
                and (st.clock is None or cand["expiry_date"] > st.clock)
            ]
            elig.sort(key=lambda x: (x["expiry_date"], x["lot_id"]))
            if sum(c["available_each"] for c in elig) >= bad_qty:
                rem = bad_qty
                for cand in elig:
                    if rem == 0:
                        break
                    t = min(cand["available_each"], rem)
                    cand["available_each"] -= t
                    cand["reserved_each"] += t
                    append_movement(st, st.next_mv(), f"DC:{did_s}:AVAILABLE", f"DC:{did_s}:RESERVED", sku_s, t)
                    remaining_allocs.append({"lot_id": cand["lot_id"], "expiry_date": cand["expiry_date"], "quantity_each": t})
                    rem -= t
                meta["lot_allocations"] = remaining_allocs
                repicked_pos.append(pid)
            else:
                for la in remaining_allocs:
                    rlot = st.lots[la["lot_id"]]
                    rlot["reserved_each"] = max(0, rlot["reserved_each"] - la["quantity_each"])
                    rlot["available_each"] += la["quantity_each"]
                    append_movement(st, st.next_mv(), f"DC:{did_s}:RESERVED", f"DC:{did_s}:AVAILABLE", sku_s, la["quantity_each"])
                meta["lot_allocations"] = []
                for sup_id, amt in meta.get("supplier_costs", {}).items():
                    st.refund_credit(po["store_id"], sup_id, amt)
                meta["supplier_costs"] = {}
                po["total_cost"] = 0
                po["status"] = "BACKORDERED"
                backordered_pos.append(pid)

        q_store = 0
        recall_rmas: list[str] = []
        store_items = sorted(
            ((sid, qty) for (sid, l_id), qty in st.store_lot_on_hand.items() if l_id == lid_s and qty > 0),
            key=lambda x: x[0],
        )
        for sid, sq in store_items:
            append_movement(st, st.next_mv(), f"STORE:{sid}:ON_HAND", f"DC:{did_s}:QUARANTINE", sku_s, sq)
            st.store_lot_on_hand[(sid, lid_s)] = 0
            lot["quarantined_each"] = lot.get("quarantined_each", 0) + sq
            q_store += sq
            rma_id = f"RCL-{lid_s}-{sid}"
            st.rmas[rma_id] = {
                "rma_id": rma_id,
                "store_id": sid,
                "dc_id": did_s,
                "sku_id": sku_s,
                "quantity_each": sq,
                "total_credit": 0,
                "reason": reason_s,
                "status": "IN_QUARANTINE",
            }
            recall_rmas.append(rma_id)

        in_tr = lot.get("in_transit_each", 0)
        st.emit("LOT_RECALLED", lid_s, None, did_s, sku_s, q_avail + q_resv + q_store, 0)
        return ok({
            "lot_id": lid_s,
            "status": "RECALLED",
            "quarantined_available_each": q_avail,
            "quarantined_reserved_each": q_resv,
            "quarantined_store_each": q_store,
            "in_transit_flagged_each": in_tr,
            "repicked_pos": repicked_pos,
            "backordered_pos": backordered_pos,
            "recall_rmas": recall_rmas,
        })

    if op == "quarantine_expired_lots":
        did, sku_id = req.get("dc_id"), req.get("sku_id")
        as_of = st.resolve_as_of(req.get("as_of_date"), required=True)
        if did not in st.dcs or sku_id not in st.skus or not as_of:
            return err("BAD", "bad quarantine")
        exp_lots = [
            lot for lot in st.lots.values()
            if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot["available_each"] > 0 and lot["expiry_date"] <= as_of
        ]
        exp_lots.sort(key=lambda x: x["lot_id"])
        moved_total = 0
        out_lots = []
        for lot in exp_lots:
            q = lot["available_each"]
            lot["available_each"] = 0
            lot["expired_each"] += q
            st.ctx_cause_id = lot["lot_id"]
            append_movement(st, st.next_mv(), f"DC:{did}:AVAILABLE", "LOSS:EXPIRED", str(sku_id), q)
            moved_total += q
            out_lots.append({"lot_id": lot["lot_id"], "quarantined_each": q})
        return ok({"dc_id": did, "sku_id": sku_id, "as_of_date": as_of, "quarantined_each": moved_total, "lots": out_lots})

    if op == "get_atp" or op == "get_cross_dock_atp":
        did, sku_id = req.get("dc_id"), req.get("sku_id")
        if did not in st.dcs or sku_id not in st.skus:
            return err("BAD", "unknown entity")
        as_of = st.resolve_as_of(req.get("as_of_date"), required=(op == "get_cross_dock_atp"))
        if as_of is None:
            return err("BAD", "bad date")
        as_of_opt = as_of or None
        avail = st.mat_bal.get((f"DC:{did}:AVAILABLE", str(sku_id)), 0)
        if as_of_opt is not None:
            exp_avail = sum(
                lot["available_each"] for lot in st.lots.values()
                if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot.get("status", "ACTIVE") == "ACTIVE" and lot["available_each"] > 0 and lot["expiry_date"] <= as_of_opt
            )
            avail -= exp_avail
        inbound = sum(
            s["ordered_each"] - s["received_each"]
            for s in st.spos.values()
            if s["dc_id"] == did and s["sku_id"] == sku_id and s["status"] in {"CREATED", "ACKNOWLEDGED", "PARTIALLY_RECEIVED"}
        )
        transit = sum(
            t["quantity_each"]
            for t in st.transfers.values()
            if t["to_dc_id"] == did and t["sku_id"] == sku_id and t["status"] == "IN_TRANSIT"
        )
        backordered = sum(
            ln["quantity_each"]
            for po in st.pos.values()
            if po["dc_id"] == did and po["status"] == "BACKORDERED"
            for ln in po["lines"]
            if ln["sku_id"] == sku_id
        )
        net_atp = avail + inbound + transit - backordered
        if op == "get_cross_dock_atp":
            return ok({
                "dc_id": did,
                "sku_id": sku_id,
                "as_of_date": as_of_opt,
                "available_each": avail,
                "staged_each": st.mat_bal.get((f"DC:{did}:OUTBOUND_STAGING", str(sku_id)), 0),
                "inbound_dock_each": st.mat_bal.get((f"DC:{did}:INBOUND_DOCK", str(sku_id)), 0),
                "net_atp_each": net_atp,
            })
        reserved = st.mat_bal.get((f"DC:{did}:RESERVED", str(sku_id)), 0)
        lots = [
            lot for lot in st.lots.values()
            if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot.get("status", "ACTIVE") == "ACTIVE" and lot["available_each"] > 0
            and (as_of_opt is None or lot["expiry_date"] > as_of_opt)
        ]
        lots.sort(key=lambda x: (x["expiry_date"], x["lot_id"]))
        return ok({
            "dc_id": did,
            "sku_id": sku_id,
            "available_each": avail,
            "reserved_each": reserved,
            "inbound_po_each": inbound,
            "in_transit_in_each": transit,
            "backordered_each": backordered,
            "net_atp_each": net_atp,
            "lots": [{"lot_id": x["lot_id"], "expiry_date": x["expiry_date"], "available_each": x["available_each"]} for x in lots],
        })

    return err("UNKNOWN", op)
