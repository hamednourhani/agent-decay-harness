from __future__ import annotations

from typing import Any

from .ledger import append_movement
from .state import TIERS, RefState, add_days, err, is_int, is_str, ok


def release_po(st: RefState, po_id: str, new_status: str) -> tuple[int, int]:
    """Release stock, lot allocations, and per-supplier credit for a leaf PO."""
    po = st.pos[po_id]
    meta = st.po_meta.get(po_id, {})
    status = po["status"]
    did = po["dc_id"]
    sid = po["store_id"]
    released = 0
    refunded = 0
    st.ctx_cause_id = po_id

    if status == "RESERVED":
        for ln in po["lines"]:
            append_movement(st, st.next_mv(), f"DC:{did}:RESERVED", f"DC:{did}:AVAILABLE", ln["sku_id"], ln["quantity_each"])
            released += ln["quantity_each"]
        for la in meta.get("lot_allocations", []):
            lot = st.lots[la["lot_id"]]
            lot["reserved_each"] -= la["quantity_each"]
            lot["available_each"] += la["quantity_each"]
        sup_costs: dict[str, int] = meta.get("supplier_costs", {})
        if sup_costs:
            for sup_id, amt in sup_costs.items():
                st.refund_credit(sid, sup_id, amt)
                refunded += amt
        else:
            refunded = po["total_cost"]
            for ln in po["lines"]:
                sup_id = st.skus[ln["sku_id"]]["supplier_id"]
                st.refund_credit(sid, sup_id, ln["quantity_each"] * int(meta.get("unit_price", 0)))
    elif status == "STAGED":
        for ln in po["lines"]:
            append_movement(st, st.next_mv(), f"DC:{did}:OUTBOUND_STAGING", f"DC:{did}:AVAILABLE", ln["sku_id"], ln["quantity_each"])
            released += ln["quantity_each"]
        sup_costs = meta.get("supplier_costs", {})
        if sup_costs:
            for sup_id, amt in sup_costs.items():
                st.refund_credit(sid, sup_id, amt)
                refunded += amt
        else:
            refunded = po["total_cost"]
            for ln in po["lines"]:
                sup_id = st.skus[ln["sku_id"]]["supplier_id"]
                st.refund_credit(sid, sup_id, ln["quantity_each"] * int(meta.get("unit_price", 0)))
    elif status == "BACKORDERED":
        released = 0
        refunded = 0

    po["status"] = new_status
    meta["expires_at"] = None
    _update_parent_status(st, meta.get("parent_id"))
    sku_ev = po["lines"][0]["sku_id"] if len(po["lines"]) == 1 else None
    ev_type = "PO_EXPIRED" if new_status == "EXPIRED" else "PO_CANCELLED"
    st.emit(ev_type, po_id, sid, did, sku_ev, released, refunded)
    return released, refunded


def _update_parent_status(st: RefState, parent_id: str | None) -> None:
    if not parent_id or parent_id not in st.pos:
        return
    parent = st.pos[parent_id]
    statuses = {st.pos[cid]["status"] for cid in parent.get("children", [])}
    if statuses == {"CANCELLED"}:
        parent["status"] = "CANCELLED"
    elif statuses == {"EXPIRED"}:
        parent["status"] = "EXPIRED"
    elif statuses <= {"CANCELLED", "EXPIRED"}:
        parent["status"] = "CANCELLED"
    else:
        parent["status"] = "PARTIALLY_CANCELLED"


def release_allocation_record(st: RefState, alloc_id: str, new_status: str) -> int:
    rec = st.allocs[alloc_id]
    did = rec["dc_id"]
    sku_id = rec["sku_id"]
    released = 0
    st.ctx_cause_id = alloc_id
    for item in rec["allocations"]:
        q = item["allocated_each"]
        if q > 0:
            append_movement(st, st.next_mv(), f"DC:{did}:RESERVED", f"DC:{did}:AVAILABLE", sku_id, q)
            released += q
    rec["status"] = new_status
    rec["expires_at"] = None
    return released


def handle_orders(st: RefState, op: str, req: dict[str, Any]) -> dict[str, Any]:
    if op == "set_store_dc_affinity":
        sid, prio = req.get("store_id"), req.get("dc_priority")
        if not is_str(sid) or sid not in st.stores or not isinstance(prio, list) or not prio:
            return err("BAD", "bad affinity")
        if len(set(prio)) != len(prio) or any(not is_str(d) or d not in st.dcs for d in prio):
            return err("BAD", "bad dc list")
        st.affinities[str(sid)] = list(prio)
        return ok({"store_id": sid, "dc_priority": list(prio)})

    if op == "submit_po":
        po_id, sid, dc_id = req.get("po_id"), req.get("store_id"), req.get("dc_id")
        price, lines = req.get("unit_price"), req.get("lines")
        allow_split = req.get("allow_split", False)
        ttl_days = req.get("ttl_days")
        if type(allow_split) is not bool:
            return err("BAD", "allow_split must be bool")
        if ttl_days is not None and (not is_int(ttl_days) or int(ttl_days) < 1 or st.clock is None):
            return err("BAD", "invalid ttl_days or unset clock")
        if not is_str(po_id) or po_id in st.pos or not is_str(sid) or sid not in st.stores:
            return err("BAD", "bad po")
        if not is_int(price) or int(price) < 0 or not isinstance(lines, list) or not lines:  # type: ignore[arg-type]
            return err("BAD", "bad price/lines")
        p_int = int(price)  # type: ignore[arg-type]
        sid_s = str(sid)
        po_s = str(po_id)

        agg: dict[str, int] = {}
        full_sup_costs: dict[str, int] = {}
        sku_sup_map: dict[str, str] = {}
        for ln in lines:
            if not isinstance(ln, dict):
                return err("BAD", "bad line")
            each = st.convert(ln.get("sku_id"), ln.get("quantity"), ln.get("unit"), ln.get("supplier_id"))
            if each is None:
                return err("BAD", "bad line qty")
            sk = str(ln["sku_id"])
            sup = str(ln["supplier_id"]) if is_str(ln.get("supplier_id")) else st.skus[sk]["supplier_id"]
            agg[sk] = agg.get(sk, 0) + each
            full_sup_costs[sup] = full_sup_costs.get(sup, 0) + each * p_int
            sku_sup_map.setdefault(sk, sup)
        for sk, q in agg.items():
            if q % st.order_multiple(sk) != 0:
                return err("MULTIPLE", "not a multiple")
        for sup, amt in full_sup_costs.items():
            if st.credit_used_for(sid_s, sup) + amt > st.credit_limit_for(sid_s, sup):
                return err("CREDIT", f"exceeds credit for {sup}")

        if dc_id is None:
            prio = st.affinities.get(sid_s)
            if not prio:
                return err("NO_AFFINITY", "no affinity")
            chosen = None
            if allow_split:
                best_fulfill = -1
                for cand in prio:
                    if any((cand, sk) in st.frozen for sk in agg):
                        continue
                    fulfill = 0
                    for sk, q in agg.items():
                        m = st.order_multiple(sk)
                        avail = max(0, st.mat_bal.get((f"DC:{cand}:AVAILABLE", sk), 0))
                        fulfill += (min(avail, q) // m) * m
                    if fulfill > best_fulfill:
                        best_fulfill = fulfill
                        chosen = cand
            else:
                for cand in prio:
                    if any((cand, sk) in st.frozen for sk in agg):
                        continue
                    if all(st.mat_bal.get((f"DC:{cand}:AVAILABLE", sk), 0) >= q for sk, q in agg.items()):
                        chosen = cand
                        break
            if chosen is None:
                return err("NO_DC", "no eligible dc")
            dc_id = chosen
        elif not is_str(dc_id) or dc_id not in st.dcs:
            return err("BAD", "bad dc")
        dc_s = str(dc_id)
        if any((dc_s, sk) in st.frozen for sk in agg):
            return err("FROZEN", "sku frozen")
        expires_at = add_days(st.clock, int(ttl_days)) if (ttl_days is not None and st.clock) else None
        full_cost = sum(agg.values()) * p_int
        st.ctx_cause_id = po_s

        if not allow_split:
            if any(st.mat_bal.get((f"DC:{dc_s}:AVAILABLE", sk), 0) < q for sk, q in agg.items()):
                return err("ATP", "insufficient stock")
            for sk, q in agg.items():
                append_movement(st, st.next_mv(), f"DC:{dc_s}:AVAILABLE", f"DC:{dc_s}:RESERVED", sk, q)
            for sup, amt in full_sup_costs.items():
                st.charge_credit(sid_s, sup, amt)
            rec = {
                "po_id": po_s,
                "store_id": sid_s,
                "dc_id": dc_s,
                "status": "RESERVED",
                "total_cost": full_cost,
                "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
            }
            st.pos[po_s] = rec
            st.po_order.append(po_s)
            st.po_meta[po_s] = {
                "unit_price": p_int,
                "expires_at": expires_at,
                "parent_id": None,
                "fefo": False,
                "supplier_costs": dict(full_sup_costs),
                "sku_supplier": dict(sku_sup_map),
            }
            sku_ev = next(iter(agg)) if len(agg) == 1 else None
            st.emit("PO_RESERVED", po_s, sid_s, dc_s, sku_ev, sum(agg.values()), full_cost)
            return ok(dict(rec))

        imm: dict[str, int] = {}
        bo: dict[str, int] = {}
        for sk, q in agg.items():
            m = st.order_multiple(sk)
            avail = max(0, st.mat_bal.get((f"DC:{dc_s}:AVAILABLE", sk), 0))
            take = (min(avail, q) // m) * m
            if take > 0:
                imm[sk] = take
            if q - take > 0:
                bo[sk] = q - take
        if not bo:
            for sk, q in agg.items():
                append_movement(st, st.next_mv(), f"DC:{dc_s}:AVAILABLE", f"DC:{dc_s}:RESERVED", sk, q)
            for sup, amt in full_sup_costs.items():
                st.charge_credit(sid_s, sup, amt)
            rec = {
                "po_id": po_s,
                "store_id": sid_s,
                "dc_id": dc_s,
                "status": "RESERVED",
                "total_cost": full_cost,
                "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
            }
            st.pos[po_s] = rec
            st.po_order.append(po_s)
            st.po_meta[po_s] = {
                "unit_price": p_int,
                "expires_at": expires_at,
                "parent_id": None,
                "fefo": False,
                "supplier_costs": dict(full_sup_costs),
                "sku_supplier": dict(sku_sup_map),
            }
            sku_ev = next(iter(agg)) if len(agg) == 1 else None
            st.emit("PO_RESERVED", po_s, sid_s, dc_s, sku_ev, sum(agg.values()), full_cost)
            return ok(dict(rec))
        if not imm:
            rec = {
                "po_id": po_s,
                "store_id": sid_s,
                "dc_id": dc_s,
                "status": "BACKORDERED",
                "total_cost": 0,
                "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
            }
            st.pos[po_s] = rec
            st.po_order.append(po_s)
            st.po_meta[po_s] = {
                "unit_price": p_int,
                "expires_at": None,
                "parent_id": None,
                "fefo": False,
                "cd_seq": 0,
                "supplier_costs": {},
                "sku_supplier": dict(sku_sup_map),
            }
            return ok(dict(rec))

        imm_cost = sum(imm.values()) * p_int
        bo_cost = sum(bo.values()) * p_int
        imm_sup_costs: dict[str, int] = {}
        for sk, q in imm.items():
            append_movement(st, st.next_mv(), f"DC:{dc_s}:AVAILABLE", f"DC:{dc_s}:RESERVED", sk, q)
            sup = sku_sup_map[sk]
            imm_sup_costs[sup] = imm_sup_costs.get(sup, 0) + q * p_int
        for sup, amt in imm_sup_costs.items():
            st.charge_credit(sid_s, sup, amt)
        cid_a, cid_b = f"{po_s}-A", f"{po_s}-B"
        st.pos[cid_a] = {
            "po_id": cid_a,
            "store_id": sid_s,
            "dc_id": dc_s,
            "status": "RESERVED",
            "total_cost": imm_cost,
            "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in imm.items()],
        }
        st.po_order.append(cid_a)
        st.po_meta[cid_a] = {
            "unit_price": p_int,
            "expires_at": expires_at,
            "parent_id": po_s,
            "fefo": False,
            "supplier_costs": imm_sup_costs,
            "sku_supplier": dict(sku_sup_map),
        }
        st.pos[cid_b] = {
            "po_id": cid_b,
            "store_id": sid_s,
            "dc_id": dc_s,
            "status": "BACKORDERED",
            "total_cost": bo_cost,
            "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in bo.items()],
        }
        st.po_order.append(cid_b)
        st.po_meta[cid_b] = {
            "unit_price": p_int,
            "expires_at": None,
            "parent_id": po_s,
            "fefo": False,
            "cd_seq": 0,
            "supplier_costs": {},
            "sku_supplier": dict(sku_sup_map),
        }
        root = {
            "po_id": po_s,
            "store_id": sid_s,
            "dc_id": dc_s,
            "status": "SPLIT",
            "total_cost": imm_cost,
            "children": [cid_a, cid_b],
            "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
        }
        st.pos[po_s] = root
        st.po_order.append(po_s)
        st.po_meta[po_s] = {
            "unit_price": p_int,
            "expires_at": None,
            "parent_id": None,
            "fefo": False,
            "supplier_costs": {},
            "sku_supplier": dict(sku_sup_map),
        }
        sku_ev = next(iter(imm)) if len(imm) == 1 else None
        st.emit("PO_RESERVED", cid_a, sid_s, dc_s, sku_ev, sum(imm.values()), imm_cost)
        return ok(dict(root))

    if op == "get_po":
        po_id = req.get("po_id")
        if not is_str(po_id) or po_id not in st.pos:
            return err("NOT_FOUND", "missing po")
        return ok(dict(st.pos[str(po_id)]))

    if op == "cancel_po":
        po_id, reason = req.get("po_id"), req.get("reason")
        if not is_str(po_id) or not is_str(reason) or po_id not in st.pos:
            return err("BAD", "bad cancel")
        po_s = str(po_id)
        po = st.pos[po_s]
        allowed = {"RESERVED", "STAGED", "BACKORDERED", "SPLIT", "PARTIALLY_CANCELLED"}
        if po["status"] not in allowed:
            return err("BAD_STATE", "cannot cancel")
        if po["status"] in {"SPLIT", "PARTIALLY_CANCELLED"}:
            children = po.get("children", [])
            for cid in children:
                cst = st.pos[cid]["status"]
                if cst not in {"RESERVED", "STAGED", "BACKORDERED", "CANCELLED", "EXPIRED"}:
                    return err("BAD_STATE", f"child {cid} cannot be cancelled")
            total_rel = 0
            total_ref = 0
            for cid in children:
                if st.pos[cid]["status"] in {"RESERVED", "STAGED", "BACKORDERED"}:
                    rel, ref = release_po(st, cid, "CANCELLED")
                    total_rel += rel
                    total_ref += ref
            po["status"] = "CANCELLED"
            return ok({"po_id": po_s, "status": "CANCELLED", "released_each": total_rel, "refunded_credit": total_ref})
        rel, ref = release_po(st, po_s, "CANCELLED")
        return ok({"po_id": po_s, "status": "CANCELLED", "released_each": rel, "refunded_credit": ref})

    if op == "amend_po":
        po_id, lines = req.get("po_id"), req.get("lines")
        if not is_str(po_id) or po_id not in st.pos or not isinstance(lines, list) or not lines:
            return err("BAD", "bad amend")
        po_s = str(po_id)
        po = st.pos[po_s]
        meta = st.po_meta.get(po_s, {})
        if po["status"] != "RESERVED" or meta.get("fefo"):
            return err("BAD_STATE", "cannot amend")
        old_map = {ln["sku_id"]: ln["quantity_each"] for ln in po["lines"]}
        new_agg: dict[str, int] = {}
        for ln in lines:
            if not isinstance(ln, dict):
                return err("BAD", "bad line")
            each = st.convert(ln.get("sku_id"), ln.get("quantity"), ln.get("unit"), ln.get("supplier_id"))
            if each is None:
                return err("BAD", "bad line qty")
            sk = str(ln["sku_id"])
            if sk not in old_map:
                return err("BAD", "new sku not allowed")
            new_agg[sk] = new_agg.get(sk, 0) + each
        if not new_agg or sum(new_agg.values()) <= 0:
            return err("BAD", "empty amend")
        released = 0
        for sk, old_q in old_map.items():
            new_q = new_agg.get(sk, 0)
            if new_q > old_q:
                return err("BAD", "increase not allowed")
            if new_q > 0 and new_q % st.order_multiple(sk) != 0:
                return err("MULTIPLE", "violates order multiple")
            released += old_q - new_q
        if released <= 0:
            return err("BAD", "no reduction")
        did = po["dc_id"]
        uprice = int(meta.get("unit_price", 0))
        st.ctx_cause_id = po_s
        for sk, old_q in old_map.items():
            delta = old_q - new_agg.get(sk, 0)
            if delta > 0:
                append_movement(st, st.next_mv(), f"DC:{did}:RESERVED", f"DC:{did}:AVAILABLE", sk, delta)
                sup_id = meta.get("sku_supplier", {}).get(sk, st.skus[sk]["supplier_id"])
                st.refund_credit(po["store_id"], sup_id, delta * uprice)
                if sup_id in meta.get("supplier_costs", {}):
                    meta["supplier_costs"][sup_id] = max(0, meta["supplier_costs"][sup_id] - delta * uprice)
        refunded = released * uprice
        new_lines = [{"sku_id": sk, "quantity_each": new_agg[sk]} for sk in old_map if new_agg.get(sk, 0) > 0]
        po["lines"] = new_lines
        po["total_cost"] = sum(ln["quantity_each"] for ln in new_lines) * uprice
        sku_ev = new_lines[0]["sku_id"] if len(new_lines) == 1 else None
        st.emit("PO_AMENDED", po_s, po["store_id"], did, sku_ev, released, refunded)
        return ok({
            "po_id": po_s,
            "status": "RESERVED",
            "released_each": released,
            "refunded_credit": refunded,
            "total_cost": po["total_cost"],
            "lines": [dict(ln) for ln in new_lines],
        })

    if op == "allocate_fair_share":
        aid, did, sku_id, reqs = req.get("allocation_id"), req.get("dc_id"), req.get("sku_id"), req.get("requests")
        ttl_days = req.get("ttl_days")
        if ttl_days is not None and (not is_int(ttl_days) or int(ttl_days) < 1 or st.clock is None):
            return err("BAD", "invalid ttl_days or unset clock")
        if not is_str(aid) or aid in st.allocs or did not in st.dcs or sku_id not in st.skus or not isinstance(reqs, list) or not reqs:
            return err("BAD", "bad alloc")
        did_s, sku_s, aid_s = str(did), str(sku_id), str(aid)
        if (did_s, sku_s) in st.frozen:
            return err("FROZEN", "frozen")
        mult = st.order_multiple(sku_s)
        parsed = []
        seen_stores = set()
        for r in reqs:
            if not isinstance(r, dict):
                return err("BAD", "bad req")
            sid = r.get("store_id")
            each = st.convert(sku_s, r.get("quantity"), r.get("unit"))
            if not is_str(sid) or sid not in st.stores or sid in seen_stores or each is None:
                return err("BAD", "bad req item")
            if each % mult != 0:
                return err("MULTIPLE", "not a multiple")
            seen_stores.add(str(sid))
            parsed.append((str(sid), st.stores[str(sid)]["tier"], each))
        avail = max(0, st.mat_bal.get((f"DC:{did_s}:AVAILABLE", sku_s), 0))
        pool_units = avail // mult
        req_units = {sid: q // mult for sid, _, q in parsed}
        tier_map = {sid: t for sid, t, _ in parsed}
        alloc_units = {sid: 0 for sid, _, _ in parsed}
        if sum(req_units.values()) <= pool_units:
            alloc_units = dict(req_units)
        else:
            rem = pool_units
            while rem > 0:
                active = [sid for sid, _, _ in parsed if alloc_units[sid] < req_units[sid]]
                if not active:
                    break
                wsum = sum(TIERS[tier_map[s]] for s in active)
                adds = {s: min(req_units[s] - alloc_units[s], (rem * TIERS[tier_map[s]]) // wsum) for s in active}
                sadd = sum(adds.values())
                if sadd == 0:
                    break
                for s, a in adds.items():
                    alloc_units[s] += a
                rem -= sadd
            while rem > 0:
                active = [sid for sid, _, _ in parsed if alloc_units[sid] < req_units[sid]]
                if not active:
                    break
                active.sort(key=lambda s: (-TIERS[tier_map[s]], s))
                for s in active:
                    if rem == 0:
                        break
                    alloc_units[s] += 1
                    rem -= 1
        out_allocs = []
        st.ctx_cause_id = aid_s
        for sid, tier, q in parsed:
            ae = alloc_units[sid] * mult
            if ae > 0:
                append_movement(st, st.next_mv(), f"DC:{did_s}:AVAILABLE", f"DC:{did_s}:RESERVED", sku_s, ae)
            out_allocs.append({"store_id": sid, "tier": tier, "requested_each": q, "allocated_each": ae})
        expires_at = add_days(st.clock, int(ttl_days)) if (ttl_days is not None and st.clock) else None
        st.allocs[aid_s] = {
            "allocation_id": aid_s,
            "dc_id": did_s,
            "sku_id": sku_s,
            "status": "ACTIVE",
            "expires_at": expires_at,
            "allocations": out_allocs,
        }
        return ok({
            "allocation_id": aid_s,
            "dc_id": did_s,
            "sku_id": sku_s,
            "total_allocated_each": sum(x["allocated_each"] for x in out_allocs),
            "allocations": [dict(x) for x in out_allocs],
        })

    if op == "release_allocation":
        aid = req.get("allocation_id")
        if not is_str(aid) or aid not in st.allocs or st.allocs[str(aid)]["status"] != "ACTIVE":
            return err("BAD", "cannot release")
        aid_s = str(aid)
        rec = st.allocs[aid_s]
        released = release_allocation_record(st, aid_s, "RELEASED")
        return ok({
            "allocation_id": aid_s,
            "dc_id": rec["dc_id"],
            "sku_id": rec["sku_id"],
            "released_each": released,
            "status": "RELEASED",
        })

    if op == "reserve_fefo_po":
        po_id, sid, did, sku_id = req.get("po_id"), req.get("store_id"), req.get("dc_id"), req.get("sku_id")
        price = req.get("unit_price")
        ttl_days = req.get("ttl_days")
        as_of = st.resolve_as_of(req.get("as_of_date"), required=True)
        if ttl_days is not None and (not is_int(ttl_days) or int(ttl_days) < 1 or st.clock is None):
            return err("BAD", "invalid ttl_days or unset clock")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"))
        if not is_str(po_id) or po_id in st.pos or sid not in st.stores or did not in st.dcs or each is None or not is_int(price) or int(price) < 0 or not as_of:  # type: ignore[arg-type]
            return err("BAD", "bad fefo po")
        did_s, sku_s, sid_s, po_s = str(did), str(sku_id), str(sid), str(po_id)
        if each % st.order_multiple(sku_s) != 0:
            return err("MULTIPLE", "not a multiple")
        if (did_s, sku_s) in st.frozen:
            return err("FROZEN", "frozen")
        p_int = int(price)  # type: ignore[arg-type]
        total_cost = each * p_int
        sup_id = st.skus[sku_s]["supplier_id"]
        if st.credit_used_for(sid_s, sup_id) + total_cost > st.credit_limit_for(sid_s, sup_id):
            return err("CREDIT", "credit exceeded")
        elig = [
            lot for lot in st.lots.values()
            if lot["dc_id"] == did_s and lot["sku_id"] == sku_s and lot["available_each"] > 0 and lot["expiry_date"] > as_of
        ]
        elig.sort(key=lambda x: (x["expiry_date"], x["lot_id"]))
        if sum(x["available_each"] for x in elig) < each:
            return err("ATP", "insufficient eligible lots")
        rem = each
        allocs = []
        st.ctx_cause_id = po_s
        for lot in elig:
            if rem == 0:
                break
            take = min(lot["available_each"], rem)
            lot["available_each"] -= take
            lot["reserved_each"] += take
            append_movement(st, st.next_mv(), f"DC:{did_s}:AVAILABLE", f"DC:{did_s}:RESERVED", sku_s, take)
            allocs.append({"lot_id": lot["lot_id"], "expiry_date": lot["expiry_date"], "quantity_each": take})
            rem -= take
        st.charge_credit(sid_s, sup_id, total_cost)
        expires_at = add_days(st.clock, int(ttl_days)) if (ttl_days is not None and st.clock) else None
        st.pos[po_s] = {
            "po_id": po_s,
            "store_id": sid_s,
            "dc_id": did_s,
            "status": "RESERVED",
            "total_cost": total_cost,
            "lines": [{"sku_id": sku_s, "quantity_each": each}],
        }
        st.po_order.append(po_s)
        st.po_meta[po_s] = {
            "unit_price": p_int,
            "expires_at": expires_at,
            "parent_id": None,
            "fefo": True,
            "lot_allocations": allocs,
            "supplier_costs": {sup_id: total_cost},
            "sku_supplier": {sku_s: sup_id},
        }
        st.emit("PO_RESERVED", po_s, sid_s, did_s, sku_s, each, total_cost)
        return ok({
            "po_id": po_s,
            "store_id": sid_s,
            "dc_id": did_s,
            "sku_id": sku_s,
            "status": "RESERVED",
            "total_cost": total_cost,
            "quantity_each": each,
            "lot_allocations": allocs,
        })

    if op == "set_clock":
        from .state import is_iso_date

        now = req.get("now")
        if not is_iso_date(now):
            return err("BAD", "invalid date")
        now_s = str(now)
        if st.clock is not None and now_s < st.clock:
            return err("BAD", "cannot move clock backwards")
        st.clock = now_s
        return ok({"now": now_s})

    if op == "get_clock":
        return ok({"now": st.clock})

    if op == "advance_clock":
        from .state import is_iso_date

        to = req.get("to")
        if st.clock is None or not is_iso_date(to) or str(to) < st.clock:
            return err("BAD", "invalid advance_clock")
        to_s = str(to)
        st.clock = to_s
        due: list[tuple[str, str, str]] = []
        for pid, po in st.pos.items():
            exp = st.po_meta.get(pid, {}).get("expires_at")
            if po["status"] == "RESERVED" and exp is not None and exp <= to_s:
                due.append((exp, pid, "PO"))
        for aid, al in st.allocs.items():
            exp = al.get("expires_at")
            if al["status"] == "ACTIVE" and exp is not None and exp <= to_s:
                due.append((exp, aid, "ALLOC"))
        due.sort(key=lambda x: (x[0], x[1]))
        expired_ids: list[str] = []
        total_rel = 0
        total_ref = 0
        for _, eid, kind in due:
            if kind == "PO":
                rel, ref = release_po(st, eid, "EXPIRED")
                total_rel += rel
                total_ref += ref
            else:
                total_rel += release_allocation_record(st, eid, "EXPIRED")
            expired_ids.append(eid)
        return ok({"now": to_s, "expired_ids": expired_ids, "released_each": total_rel, "refunded_credit": total_ref})

    if op == "set_vmi_config":
        sup_id, sid, sku_id, did = req.get("supplier_id"), req.get("store_id"), req.get("sku_id"), req.get("dc_id")
        cover, uprice = req.get("cover_days"), req.get("unit_price")
        if st.pack_for(sku_id, sup_id) is None or sid not in st.stores or did not in st.dcs:
            return err("BAD", "invalid vmi entities")
        if not is_int(cover) or int(cover) < 1 or not is_int(uprice) or int(uprice) < 0:  # type: ignore[arg-type]
            return err("BAD", "invalid cover_days/unit_price")
        rec = {
            "supplier_id": str(sup_id),
            "store_id": str(sid),
            "sku_id": str(sku_id),
            "dc_id": str(did),
            "cover_days": int(cover),  # type: ignore[arg-type]
            "unit_price": int(uprice),  # type: ignore[arg-type]
        }
        st.vmi_configs[(str(sup_id), str(sid), str(sku_id))] = rec
        return ok(dict(rec))

    if op == "report_store_consumption":
        from .state import is_iso_date

        sid, sku_id, qty, day = req.get("store_id"), req.get("sku_id"), req.get("consumed_each"), req.get("day")
        if sid not in st.stores or sku_id not in st.skus or not is_int(qty) or int(qty) <= 0 or not is_iso_date(day):  # type: ignore[arg-type]
            return err("BAD", "bad consumption")
        key = (str(sid), str(sku_id), str(day))
        st.consumption[key] = st.consumption.get(key, 0) + int(qty)  # type: ignore[arg-type]
        return ok({"store_id": sid, "sku_id": sku_id, "day": day, "total_consumed_day_each": st.consumption[key]})

    if op == "vmi_replenish":
        po_id, sup_id, sid, sku_id = req.get("po_id"), req.get("supplier_id"), req.get("store_id"), req.get("sku_id")
        if not is_str(po_id) or po_id in st.pos:
            return err("BAD", "bad po_id")
        cfg = st.vmi_configs.get((str(sup_id), str(sid), str(sku_id)))
        if cfg is None:
            return err("NOT_FOUND", "missing vmi config")
        as_of = st.resolve_as_of(req.get("as_of_date"), required=True)
        if not as_of:
            return err("BAD", "missing as_of_date")
        each = st.convert(sku_id, req.get("quantity"), req.get("unit"), sup_id)
        if each is None:
            return err("BAD", "bad quantity")
        sku_s, sid_s, did_s, po_s, sup_s = str(sku_id), str(sid), cfg["dc_id"], str(po_id), str(sup_id)
        if each % st.order_multiple(sku_s) != 0:
            return err("MULTIPLE", "not a multiple")
        window_start = add_days(as_of, -6)
        trailing = sum(
            q for (cs, ck, cd), q in st.consumption.items()
            if cs == sid_s and ck == sku_s and window_start <= cd <= as_of
        )
        max_rep = (trailing * cfg["cover_days"]) // 7
        if each > max_rep:
            return err("CAP", "exceeds vmi cap")
        if (did_s, sku_s) in st.frozen:
            return err("FROZEN", "frozen")
        if st.mat_bal.get((f"DC:{did_s}:AVAILABLE", sku_s), 0) < each:
            return err("ATP", "insufficient stock")
        total_cost = each * cfg["unit_price"]
        if st.credit_used_for(sid_s, sup_s) + total_cost > st.credit_limit_for(sid_s, sup_s):
            return err("CREDIT", "exceeds credit")
        st.ctx_cause_id = po_s
        append_movement(st, st.next_mv(), f"DC:{did_s}:AVAILABLE", f"DC:{did_s}:RESERVED", sku_s, each)
        st.charge_credit(sid_s, sup_s, total_cost)
        st.pos[po_s] = {
            "po_id": po_s,
            "store_id": sid_s,
            "dc_id": did_s,
            "status": "RESERVED",
            "total_cost": total_cost,
            "lines": [{"sku_id": sku_s, "quantity_each": each}],
        }
        st.po_order.append(po_s)
        st.po_meta[po_s] = {
            "unit_price": cfg["unit_price"],
            "expires_at": None,
            "parent_id": None,
            "fefo": False,
            "supplier_costs": {sup_s: total_cost},
            "sku_supplier": {sku_s: sup_s},
        }
        st.emit("PO_RESERVED", po_s, sid_s, did_s, sku_s, each, total_cost)
        return ok({
            "po_id": po_s,
            "supplier_id": sup_id,
            "store_id": sid_s,
            "dc_id": did_s,
            "sku_id": sku_s,
            "quantity_each": each,
            "total_cost": total_cost,
            "max_replenish_each": max_rep,
            "status": "RESERVED",
        })

    return err("UNKNOWN", op)
