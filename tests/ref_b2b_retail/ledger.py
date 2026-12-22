from __future__ import annotations

from typing import Any

from .state import RefState, err, is_int, is_iso_date, is_str, ok


def append_movement(st: RefState, mid: str, fb: str, tb: str, sku_id: str, qty_each: int) -> dict[str, Any]:
    mv = {
        "movement_id": mid,
        "from_bucket": fb,
        "to_bucket": tb,
        "sku_id": sku_id,
        "quantity_each": qty_each,
    }
    idx = len(st.movements)
    st.movements.append(mv)
    st.movement_ids.add(mid)
    st.mv_index.setdefault((fb, sku_id), []).append(idx)
    if tb != fb:
        st.mv_index.setdefault((tb, sku_id), []).append(idx)
    st.movement_meta[mid] = {
        "movement_id": mid,
        "from_bucket": fb,
        "to_bucket": tb,
        "sku_id": sku_id,
        "quantity_each": qty_each,
        "occurred_at": st.ctx_occurred_at,
        "cause_ref": {"op": st.ctx_op, "id": st.ctx_cause_id or mid},
    }
    st.mat_bal[(fb, sku_id)] = st.mat_bal.get((fb, sku_id), 0) - qty_each
    st.mat_bal[(tb, sku_id)] = st.mat_bal.get((tb, sku_id), 0) + qty_each
    if fb.startswith("DC:") and fb.endswith(":AVAILABLE"):
        dc_id = fb[3:-10]
        st.deduct_bins(dc_id, sku_id, qty_each)
    return dict(mv)


def replay_balance(st: RefState, bucket: str, sku_id: str, *, as_of_date: str | None = None) -> int:
    total = 0
    indices = st.mv_index.get((bucket, sku_id), [])
    for idx in indices:
        mv = st.movements[idx]
        if as_of_date is not None:
            occ = st.movement_meta.get(mv["movement_id"], {}).get("occurred_at")
            if occ is None or occ > as_of_date:
                continue
        if mv["to_bucket"] == bucket:
            total += mv["quantity_each"]
        if mv["from_bucket"] == bucket:
            total -= mv["quantity_each"]
    return total


def handle_ledger(st: RefState, op: str, req: dict[str, Any]) -> dict[str, Any]:
    if op == "stock_in":
        mid, did, sku_id = req.get("movement_id"), req.get("dc_id"), req.get("sku_id")
        if is_str(mid) and mid in st.movement_ids:
            return err("CONFLICT", "duplicate movement_id")
        if is_str(did) and did not in st.dcs:
            return err("NOT_FOUND", "unknown dc")
        if is_str(sku_id) and sku_id not in st.skus:
            return err("NOT_FOUND", "unknown sku")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"))
        if not is_str(mid) or not is_str(did) or each is None:
            return err("VALIDATION", "stock_in invalid")
        st.ctx_cause_id = str(mid)
        return ok(append_movement(st, str(mid), "EXTERNAL_VENDOR", f"DC:{did}:AVAILABLE", str(sku_id), each))

    if op == "stock_out":
        mid, did, sku_id = req.get("movement_id"), req.get("dc_id"), req.get("sku_id")
        if is_str(mid) and mid in st.movement_ids:
            return err("CONFLICT", "duplicate movement_id")
        if is_str(did) and did not in st.dcs:
            return err("NOT_FOUND", "unknown dc")
        if is_str(sku_id) and sku_id not in st.skus:
            return err("NOT_FOUND", "unknown sku")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"))
        if not is_str(mid) or not is_str(did) or each is None:
            return err("VALIDATION", "stock_out invalid")
        fb = f"DC:{did}:AVAILABLE"
        if st.mat_bal.get((fb, str(sku_id)), 0) < each:
            return err("INSUFFICIENT_STOCK", "not enough")
        st.ctx_cause_id = str(mid)
        return ok(append_movement(st, str(mid), fb, "OUTBOUND_CONSUMED", str(sku_id), each))

    if op == "get_balance":
        b, sku_id = req.get("bucket"), req.get("sku_id")
        if not is_str(b) or not is_str(sku_id) or sku_id not in st.skus:
            return err("BAD", "bad balance query")
        return ok({"bucket": b, "sku_id": sku_id, "quantity_each": st.mat_bal.get((str(b), str(sku_id)), 0)})

    if op == "get_balance_as_of":
        b, sku_id, as_of = req.get("bucket"), req.get("sku_id"), req.get("as_of_date")
        if not is_str(b) or not is_str(sku_id) or sku_id not in st.skus or not is_iso_date(as_of):
            return err("BAD", "bad as-of query")
        return ok({
            "bucket": b,
            "sku_id": sku_id,
            "as_of_date": as_of,
            "quantity_each": replay_balance(st, str(b), str(sku_id), as_of_date=str(as_of)),
        })

    if op == "get_movement_meta":
        mid = req.get("movement_id")
        if not is_str(mid) or mid not in st.movement_meta:
            return err("NOT_FOUND", "missing movement")
        m = st.movement_meta[str(mid)]
        return ok({**m, "cause_ref": dict(m["cause_ref"])})

    if op == "trace_movement":
        mid = req.get("movement_id")
        if not is_str(mid) or mid not in st.movement_meta:
            return err("NOT_FOUND", "missing movement")
        mid_s = str(mid)
        entity_id = st.movement_meta[mid_s]["cause_ref"]["id"]
        chain = []
        for mv in st.movements:
            meta = st.movement_meta[mv["movement_id"]]
            if meta["cause_ref"]["id"] == entity_id:
                chain.append({
                    "movement_id": mv["movement_id"],
                    "op": meta["cause_ref"]["op"],
                    "from_bucket": mv["from_bucket"],
                    "to_bucket": mv["to_bucket"],
                    "quantity_each": mv["quantity_each"],
                    "occurred_at": meta["occurred_at"],
                })
            if mv["movement_id"] == mid_s:
                break
        return ok({"movement_id": mid_s, "entity_id": entity_id, "chain": chain})

    if op == "export_ledger":
        return ok({"movements": [dict(m) for m in st.movements]})

    if op == "export_ledger_paged":
        limit = req.get("limit")
        cursor = req.get("cursor")
        if not is_int(limit) or int(limit) < 1:  # type: ignore[arg-type]
            return err("VALIDATION", "limit must be positive int")
        start = 0
        if cursor is not None:
            if not is_str(cursor) or not str(cursor).isdigit():
                return err("VALIDATION", "invalid cursor")
            start = int(str(cursor))
        lim_i = int(limit)  # type: ignore[arg-type]
        total = len(st.movements)
        chunk = [dict(m) for m in st.movements[start : start + lim_i]]
        end = start + len(chunk)
        next_cur = str(end) if end < total else None
        return ok({"movements": chunk, "next_cursor": next_cur, "total_movements": total})

    if op == "get_system_stats":
        return ok({
            "stores_count": len(st.stores),
            "dcs_count": len(st.dcs),
            "skus_count": len(st.skus),
            "pos_count": len(st.pos),
            "movements_count": len(st.movements),
            "outbox_count": len(st.outbox),
        })

    if op == "get_state_digest":
        prefixes = ("DC:", "IN_TRANSIT", "STORE:")
        bals = {
            f"{b}|{sk}": q
            for (b, sk), q in sorted(st.mat_bal.items())
            if b.startswith(prefixes) and q != 0
        }
        creds = {
            f"{sid}|{sup}": amt
            for (sid, sup), amt in sorted(st.credit_used.items())
            if amt != 0
        }
        statuses = {pid: st.pos[pid]["status"] for pid in sorted(st.pos)}
        return ok({
            "balances": bals,
            "credit_used": creds,
            "po_statuses": statuses,
            "outbox_count": len(st.outbox),
            "movement_count": len(st.movements),
        })

    if op == "inject_balance_drift":
        b, sku_id, delta = req.get("bucket"), req.get("sku_id"), req.get("delta_each")
        if not is_str(b) or not is_str(sku_id) or sku_id not in st.skus or not is_int(delta) or delta == 0:
            return err("BAD", "bad drift")
        key = (str(b), str(sku_id))
        st.mat_bal[key] = st.mat_bal.get(key, 0) + int(delta)  # type: ignore[arg-type]
        return ok({"bucket": b, "sku_id": sku_id, "materialized_each": st.mat_bal[key]})

    if op == "reconcile_sku":
        did, sku_id = req.get("dc_id"), req.get("sku_id")
        if not is_str(did) or did not in st.dcs or not is_str(sku_id) or sku_id not in st.skus:
            return err("BAD", "bad reconcile")
        ab, rb = f"DC:{did}:AVAILABLE", f"DC:{did}:RESERVED"
        am, ar = st.mat_bal.get((ab, str(sku_id)), 0), replay_balance(st, ab, str(sku_id))
        rm, rr = st.mat_bal.get((rb, str(sku_id)), 0), replay_balance(st, rb, str(sku_id))
        drift = (am != ar) or (rm != rr)
        if drift:
            st.frozen.add((str(did), str(sku_id)))
        return ok({
            "dc_id": did,
            "sku_id": sku_id,
            "drift_detected": drift,
            "frozen": (str(did), str(sku_id)) in st.frozen,
            "available_materialized": am,
            "available_replayed": ar,
            "reserved_materialized": rm,
            "reserved_replayed": rr,
        })

    if op == "rebuild_projection":
        did, sku_id = req.get("dc_id"), req.get("sku_id")
        if not is_str(did) or did not in st.dcs or not is_str(sku_id) or sku_id not in st.skus:
            return err("BAD", "bad rebuild")
        ab, rb = f"DC:{did}:AVAILABLE", f"DC:{did}:RESERVED"
        ar, rr = replay_balance(st, ab, str(sku_id)), replay_balance(st, rb, str(sku_id))
        st.mat_bal[(ab, str(sku_id))] = ar
        st.mat_bal[(rb, str(sku_id))] = rr
        st.frozen.discard((str(did), str(sku_id)))
        return ok({"dc_id": did, "sku_id": sku_id, "frozen": False, "available_each": ar, "reserved_each": rr})

    if op == "submit_cycle_count":
        cid, did, sku_id, counted = req.get("count_id"), req.get("dc_id"), req.get("sku_id"), req.get("counted_each")
        if is_str(cid) and cid in st.cycle_counts:
            return err("CONFLICT", "duplicate count_id")
        if is_str(did) and did not in st.dcs:
            return err("NOT_FOUND", "unknown dc")
        if is_str(sku_id) and sku_id not in st.skus:
            return err("NOT_FOUND", "unknown sku")
        if not is_str(cid) or not is_str(did) or not is_str(sku_id):
            return err("VALIDATION", "bad cycle count")
        if not is_int(counted) or int(counted) < 0:  # type: ignore[arg-type]
            return err("BAD", "bad counted_each")
        cid_s, did_s, sku_s = str(cid), str(did), str(sku_id)
        cnt_i = int(counted)  # type: ignore[arg-type]
        st.cycle_counts.add(cid_s)
        ab, rb = f"DC:{did_s}:AVAILABLE", f"DC:{did_s}:RESERVED"
        avail = max(0, st.mat_bal.get((ab, sku_s), 0))
        resv = max(0, st.mat_bal.get((rb, sku_s), 0))
        expected = avail + resv
        variance = cnt_i - expected
        short_picked: list[dict[str, Any]] = []
        st.ctx_cause_id = cid_s

        if variance > 0:
            append_movement(st, st.next_mv(), "EXTERNAL_ADJUSTMENT", ab, sku_s, variance)
        elif variance < 0:
            loss = -variance
            take_avail = min(avail, loss)
            if take_avail > 0:
                append_movement(st, st.next_mv(), ab, "EXTERNAL_ADJUSTMENT", sku_s, take_avail)
                rem_lot = take_avail
                lots = [
                    lot for lot in st.lots.values()
                    if lot["dc_id"] == did_s and lot["sku_id"] == sku_s and lot["available_each"] > 0
                ]
                lots.sort(key=lambda x: (x["expiry_date"], x["lot_id"]))
                for lot in lots:
                    if rem_lot == 0:
                        break
                    t = min(lot["available_each"], rem_lot)
                    lot["available_each"] -= t
                    rem_lot -= t
            rem_loss = loss - take_avail
            if rem_loss > 0:
                append_movement(st, st.next_mv(), rb, "EXTERNAL_ADJUSTMENT", sku_s, rem_loss)
                for pid in reversed(st.po_order):
                    if rem_loss == 0:
                        break
                    po = st.pos[pid]
                    if po["status"] != "RESERVED" or po["dc_id"] != did_s:
                        continue
                    ln = next((x for x in po["lines"] if x["sku_id"] == sku_s and x["quantity_each"] > 0), None)
                    if ln is None:
                        continue
                    shorted = min(ln["quantity_each"], rem_loss)
                    ln["quantity_each"] -= shorted
                    meta = st.po_meta.get(pid, {})
                    uprice = int(meta.get("unit_price", 0))
                    refund = shorted * uprice
                    sup_id = meta.get("sku_supplier", {}).get(sku_s, st.skus[sku_s]["supplier_id"])
                    st.refund_credit(po["store_id"], sup_id, refund)
                    sup_costs = meta.setdefault("supplier_costs", {})
                    if sup_id in sup_costs:
                        sup_costs[sup_id] = max(0, sup_costs[sup_id] - refund)
                    po["total_cost"] = max(0, po["total_cost"] - refund)
                    if meta.get("lot_allocations"):
                        r_lot = shorted
                        for la in reversed(meta["lot_allocations"]):
                            if r_lot == 0:
                                break
                            t = min(la["quantity_each"], r_lot)
                            la["quantity_each"] -= t
                            st.lots[la["lot_id"]]["reserved_each"] = max(0, st.lots[la["lot_id"]]["reserved_each"] - t)
                            r_lot -= t
                    po["status"] = "SHORT_PICKED"
                    short_picked.append({"po_id": pid, "shorted_each": shorted, "refunded_credit": refund})
                    rem_loss -= shorted

        if variance != 0:
            st.emit("CYCLE_COUNT_ADJUSTED", cid_s, None, did_s, sku_s, abs(variance), 0)

        return ok({
            "count_id": cid_s,
            "dc_id": did_s,
            "sku_id": sku_s,
            "expected_each": expected,
            "counted_each": cnt_i,
            "variance_each": variance,
            "short_picked_pos": short_picked,
        })

    return err("UNKNOWN", op)
