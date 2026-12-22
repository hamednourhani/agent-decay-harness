from __future__ import annotations

from typing import Any

from .state import RefState, err, is_int, is_iso_date, is_str, ok


def handle_extensions(st: RefState, op: str, req: dict[str, Any]) -> dict[str, Any]:
    # --- T31 Multi-currency & Price Lists ---
    if op == "set_store_currency":
        sid, ccy = req.get("store_id"), req.get("currency")
        if not is_str(sid) or not is_str(ccy) or str(ccy) != str(ccy).upper():
            return err("VALIDATION", "invalid store or currency")
        if sid not in st.stores:
            return err("NOT_FOUND", "unknown store")
        st.store_currencies[str(sid)] = str(ccy)
        return ok({"store_id": str(sid), "currency": str(ccy)})

    if op == "set_fx_rate":
        fc, tc, rate, eff = (
            req.get("from_currency"),
            req.get("to_currency"),
            req.get("rate_ppm"),
            req.get("effective_date"),
        )
        if not is_str(fc) or not is_str(tc) or str(fc) != str(fc).upper() or str(tc) != str(tc).upper():
            return err("VALIDATION", "invalid currency")
        if not is_int(rate) or int(rate) <= 0 or not is_iso_date(eff):  # type: ignore[arg-type]
            return err("VALIDATION", "invalid rate_ppm or effective_date")
        rec = {
            "from_currency": str(fc),
            "to_currency": str(tc),
            "rate_ppm": int(rate),  # type: ignore[arg-type]
            "effective_date": str(eff),
        }
        st.fx_rates.append(rec)
        return ok(dict(rec))

    if op == "register_price_list":
        sku_id, sup_id, ccy, price = (
            req.get("sku_id"),
            req.get("supplier_id"),
            req.get("currency"),
            req.get("unit_price"),
        )
        if not is_str(sku_id) or not is_str(sup_id) or not is_str(ccy) or str(ccy) != str(ccy).upper():
            return err("VALIDATION", "invalid price list params")
        if not is_int(price) or int(price) < 0:  # type: ignore[arg-type]
            return err("VALIDATION", "invalid unit_price")
        if sku_id not in st.skus or sup_id not in st.suppliers:
            return err("NOT_FOUND", "unknown sku or supplier")
        st.price_lists[(str(sku_id), str(sup_id), str(ccy))] = int(price)  # type: ignore[arg-type]
        return ok({
            "sku_id": str(sku_id),
            "supplier_id": str(sup_id),
            "currency": str(ccy),
            "unit_price": int(price),  # type: ignore[arg-type]
        })

    if op == "get_po_pricing":
        po_id = req.get("po_id")
        if not is_str(po_id):
            return err("VALIDATION", "invalid po_id")
        if po_id not in st.pos:
            return err("NOT_FOUND", "unknown po")
        po = st.pos[str(po_id)]
        meta = st.po_meta.get(str(po_id), {})
        ccy = meta.get("currency", "USD")
        rate = int(meta.get("fx_rate_ppm", 1_000_000))
        base_total = int(po["total_cost"])
        orig_total = int(meta.get("original_total_cost", base_total))
        return ok({
            "po_id": str(po_id),
            "currency": ccy,
            "original_total_cost": orig_total,
            "base_currency": "USD",
            "base_total_cost": base_total,
            "fx_rate_ppm": rate,
        })

    # --- T32 Bins & Zones Sub-Ledger ---
    if op == "register_bin":
        did, bid, zone, cap = req.get("dc_id"), req.get("bin_id"), req.get("zone"), req.get("capacity_each")
        if not is_str(did) or not is_str(bid) or not is_str(zone) or not is_int(cap) or int(cap) <= 0:  # type: ignore[arg-type]
            return err("VALIDATION", "invalid bin params")
        if did not in st.dcs:
            return err("NOT_FOUND", "unknown dc")
        key = (str(did), str(bid))
        if key in st.bins:
            return err("CONFLICT", "duplicate bin_id")
        rec = {"dc_id": str(did), "bin_id": str(bid), "zone": str(zone), "capacity_each": int(cap)}  # type: ignore[arg-type]
        st.bins[key] = rec
        return ok(dict(rec))

    if op == "put_away":
        did, bid, sku_id, qty, lot_id = (
            req.get("dc_id"),
            req.get("bin_id"),
            req.get("sku_id"),
            req.get("quantity_each"),
            req.get("lot_id"),
        )
        if not is_str(did) or not is_str(bid) or not is_str(sku_id) or not is_int(qty) or int(qty) <= 0:  # type: ignore[arg-type]
            return err("VALIDATION", "invalid put_away params")
        did_s, bid_s, sku_s, q_i = str(did), str(bid), str(sku_id), int(qty)  # type: ignore[arg-type]
        if did_s not in st.dcs or (did_s, bid_s) not in st.bins or sku_s not in st.skus:
            return err("NOT_FOUND", "unknown dc/bin/sku")
        if lot_id is not None:
            if not is_str(lot_id) or lot_id not in st.lots:
                return err("NOT_FOUND", "unknown lot")
            lot = st.lots[str(lot_id)]
            if lot["dc_id"] != did_s or lot["sku_id"] != sku_s:
                return err("NOT_FOUND", "lot mismatch")
        bin_rec = st.bins[(did_s, bid_s)]
        if st.bin_total_in(did_s, bid_s) + q_i > bin_rec["capacity_each"]:
            return err("VALIDATION", "exceeds bin capacity")
        total_avail = st.mat_bal.get((f"DC:{did_s}:AVAILABLE", sku_s), 0)
        unassigned = total_avail - st.bin_assigned_for(did_s, sku_s)
        if q_i > unassigned:
            return err("INSUFFICIENT_STOCK", "insufficient unassigned stock")
        bkey = (did_s, bid_s, sku_s)
        st.bin_balances[bkey] = st.bin_balances.get(bkey, 0) + q_i
        return ok({
            "dc_id": did_s,
            "bin_id": bid_s,
            "sku_id": sku_s,
            "quantity_each": q_i,
            "bin_total_each": st.bin_balances[bkey],
            "unassigned_each": unassigned - q_i,
        })

    if op == "get_bin_balance":
        did, bid, sku_id = req.get("dc_id"), req.get("bin_id"), req.get("sku_id")
        if not is_str(did) or not is_str(bid) or not is_str(sku_id):
            return err("VALIDATION", "invalid params")
        did_s, bid_s, sku_s = str(did), str(bid), str(sku_id)
        if did_s not in st.dcs or (did_s, bid_s) not in st.bins or sku_s not in st.skus:
            return err("NOT_FOUND", "unknown dc/bin/sku")
        cap = st.bins[(did_s, bid_s)]["capacity_each"]
        used_all = st.bin_total_in(did_s, bid_s)
        return ok({
            "dc_id": did_s,
            "bin_id": bid_s,
            "sku_id": sku_s,
            "quantity_each": st.bin_balances.get((did_s, bid_s, sku_s), 0),
            "capacity_each": cap,
            "available_capacity_each": cap - used_all,
        })

    if op == "get_dc_bins_summary":
        did, sku_id = req.get("dc_id"), req.get("sku_id")
        if not is_str(did) or not is_str(sku_id):
            return err("VALIDATION", "invalid params")
        did_s, sku_s = str(did), str(sku_id)
        if did_s not in st.dcs or sku_s not in st.skus:
            return err("NOT_FOUND", "unknown dc/sku")
        total_avail = st.mat_bal.get((f"DC:{did_s}:AVAILABLE", sku_s), 0)
        bins_out = [
            {"bin_id": b, "zone": st.bins[(did_s, b)]["zone"], "quantity_each": q}
            for (d, b, sk), q in sorted(st.bin_balances.items())
            if d == did_s and sk == sku_s and q > 0
        ]
        assigned = sum(x["quantity_each"] for x in bins_out)
        return ok({
            "dc_id": did_s,
            "sku_id": sku_s,
            "total_available_each": total_avail,
            "assigned_each": assigned,
            "unassigned_each": total_avail - assigned,
            "bins": bins_out,
        })

    # --- T33 Automated Replenishment ---
    if op == "set_replenishment_policy":
        did, sku_id = req.get("dc_id"), req.get("sku_id")
        mn, mx, ss = req.get("min_each"), req.get("max_each"), req.get("safety_stock_each")
        if not is_str(did) or not is_str(sku_id):
            return err("VALIDATION", "invalid dc/sku")
        if did not in st.dcs or sku_id not in st.skus:
            return err("NOT_FOUND", "unknown dc/sku")
        if not (is_int(mn) and is_int(mx) and is_int(ss)):
            return err("VALIDATION", "quantities must be strict ints")
        mn_i, mx_i, ss_i = int(mn), int(mx), int(ss)  # type: ignore[arg-type]
        if mn_i < 0 or mx_i < mn_i or ss_i < 0:
            return err("VALIDATION", "invalid policy bounds")
        rec = {
            "dc_id": str(did),
            "sku_id": str(sku_id),
            "min_each": mn_i,
            "max_each": mx_i,
            "safety_stock_each": ss_i,
        }
        st.replenishment_policies[(str(did), str(sku_id))] = rec
        return ok(dict(rec))

    if op == "set_supplier_lead_time":
        sup_id, sku_id, lt = req.get("supplier_id"), req.get("sku_id"), req.get("lead_time_days")
        if not is_str(sup_id) or not is_str(sku_id) or not is_int(lt) or int(lt) <= 0:  # type: ignore[arg-type]
            return err("VALIDATION", "invalid lead time params")
        if sup_id not in st.suppliers or sku_id not in st.skus:
            return err("NOT_FOUND", "unknown supplier/sku")
        st.supplier_lead_times[(str(sup_id), str(sku_id))] = int(lt)  # type: ignore[arg-type]
        return ok({"supplier_id": str(sup_id), "sku_id": str(sku_id), "lead_time_days": int(lt)})  # type: ignore[arg-type]

    if op == "run_replenishment":
        did = req.get("dc_id")
        if not is_str(did):
            return err("VALIDATION", "invalid dc_id")
        if did not in st.dcs:
            return err("NOT_FOUND", "unknown dc")
        as_of = st.resolve_as_of(req.get("as_of_date"), required=True)
        if not as_of:
            return err("VALIDATION", "missing or invalid as_of_date")
        did_s = str(did)
        policies = sorted(
            (pol for (d, _), pol in st.replenishment_policies.items() if d == did_s),
            key=lambda p: p["sku_id"],
        )
        created: list[dict[str, Any]] = []
        skipped = 0
        for pol in policies:
            sku_s = pol["sku_id"]
            if sku_s in st.discontinued_skus or (did_s, sku_s) in st.frozen:
                continue
            spo_id = f"REPL-{did_s}-{sku_s}-{as_of}"
            if spo_id in st.spos:
                skipped += 1
                continue
            avail = st.mat_bal.get((f"DC:{did_s}:AVAILABLE", sku_s), 0)
            open_spo = sum(
                s["ordered_each"] - s["received_each"]
                for s in st.spos.values()
                if s["dc_id"] == did_s and s["sku_id"] == sku_s and s["status"] in {"CREATED", "ACKNOWLEDGED", "PARTIALLY_RECEIVED"}
            )
            in_tr = sum(
                t["quantity_each"]
                for t in st.transfers.values()
                if t["to_dc_id"] == did_s and t["sku_id"] == sku_s and t["status"] == "IN_TRANSIT"
            ) + sum(
                t["quantity_each"]
                for t in st.region_transfers.values()
                if t["to_dc_id"] == did_s and t["sku_id"] == sku_s and t["status"] == "IN_TRANSIT"
            )
            staged = st.mat_bal.get((f"DC:{did_s}:OUTBOUND_STAGING", sku_s), 0)
            backord = sum(
                ln["quantity_each"]
                for po in st.pos.values()
                if po["dc_id"] == did_s and po["status"] == "BACKORDERED"
                for ln in po["lines"]
                if ln["sku_id"] == sku_s
            )
            pos = avail + open_spo + in_tr + staged - backord
            threshold = pol["min_each"] + pol["safety_stock_each"]
            if pos >= threshold:
                continue
            needed = (pol["max_each"] + pol["safety_stock_each"]) - pos
            cands = [st.skus[sku_s]["supplier_id"]] + [
                sup for (sk, sup) in st.vendor_packs if sk == sku_s
            ]
            cands.sort(
                key=lambda sup: (
                    st.supplier_lead_times.get((sup, sku_s), 999_999),
                    st.price_lists.get((sku_s, sup, "USD"), 999_999_999),
                    sup,
                )
            )
            winner = cands[0]
            pack = st.pack_for(sku_s, winner)
            assert pack is not None
            upc = pack[0]
            moq = st.supplier_moqs.get((sku_s, winner), 1)
            order_each = max(moq, ((needed + upc - 1) // upc) * upc)
            st.spos[spo_id] = {
                "spo_id": spo_id,
                "supplier_id": winner,
                "dc_id": did_s,
                "sku_id": sku_s,
                "ordered_each": order_each,
                "received_each": 0,
                "status": "CREATED",
            }
            created.append({
                "spo_id": spo_id,
                "sku_id": sku_s,
                "supplier_id": winner,
                "ordered_each": order_each,
                "position_each": pos,
            })
        return ok({"dc_id": did_s, "as_of_date": as_of, "created_spos": created, "skipped_count": skipped})

    # --- T34 Query & Read-Model API ---
    if op == "query_pos":
        store_f, dc_f, status_f = req.get("store_id"), req.get("dc_id"), req.get("status")
        sort_by = req.get("sort_by", "po_id")
        limit = req.get("limit", 50)
        cursor = req.get("cursor")
        if sort_by not in {"po_id", "total_cost"}:
            return err("VALIDATION", "invalid sort_by")
        if not is_int(limit) or int(limit) < 1:  # type: ignore[arg-type]
            return err("VALIDATION", "invalid limit")
        lim_i = int(limit)  # type: ignore[arg-type]
        matched = [
            po for po in st.pos.values()
            if (store_f is None or po["store_id"] == store_f)
            and (dc_f is None or po["dc_id"] == dc_f)
            and (status_f is None or po["status"] == status_f)
        ]
        if sort_by == "po_id":
            matched.sort(key=lambda p: p["po_id"])
            total_matched = len(matched)
            if cursor is not None:
                if not is_str(cursor):
                    return err("VALIDATION", "invalid cursor")
                matched = [p for p in matched if p["po_id"] > str(cursor)]
            page = matched[:lim_i]
            next_cur = page[-1]["po_id"] if len(matched) > lim_i and page else None
        else:
            matched.sort(key=lambda p: (int(p["total_cost"]), p["po_id"]))
            total_matched = len(matched)
            if cursor is not None:
                if not is_str(cursor) or ":" not in str(cursor):
                    return err("VALIDATION", "invalid cursor")
                cost_s, pid_c = str(cursor).split(":", 1)
                if not cost_s.lstrip("-").isdigit() or not pid_c:
                    return err("VALIDATION", "invalid cursor")
                ckey = (int(cost_s), pid_c)
                matched = [p for p in matched if (int(p["total_cost"]), p["po_id"]) > ckey]
            page = matched[:lim_i]
            next_cur = f"{page[-1]['total_cost']}:{page[-1]['po_id']}" if len(matched) > lim_i and page else None
        return ok({"items": [dict(p) for p in page], "next_cursor": next_cur, "total_matched": total_matched})

    if op == "query_movements":
        sku_f, bkt_f, cop_f = req.get("sku_id"), req.get("bucket"), req.get("cause_op")
        from_d, to_d = req.get("from_date"), req.get("to_date")
        limit = req.get("limit", 50)
        cursor = req.get("cursor")
        if not is_int(limit) or int(limit) < 1:  # type: ignore[arg-type]
            return err("VALIDATION", "invalid limit")
        if from_d is not None and not is_iso_date(from_d):
            return err("VALIDATION", "invalid from_date")
        if to_d is not None and not is_iso_date(to_d):
            return err("VALIDATION", "invalid to_date")
        cur_seq = 0
        if cursor is not None:
            if not is_str(cursor) or not str(cursor).isdigit():
                return err("VALIDATION", "invalid cursor")
            cur_seq = int(str(cursor))
        lim_i = int(limit)  # type: ignore[arg-type]
        matched_items: list[dict[str, Any]] = []
        for idx, mv in enumerate(st.movements):
            seq = idx + 1
            meta = st.movement_meta.get(mv["movement_id"], {})
            occ = meta.get("occurred_at")
            mop = meta.get("cause_ref", {}).get("op", "")
            if sku_f is not None and mv["sku_id"] != sku_f:
                continue
            if bkt_f is not None and mv["from_bucket"] != bkt_f and mv["to_bucket"] != bkt_f:
                continue
            if cop_f is not None and mop != cop_f:
                continue
            if (from_d is not None or to_d is not None) and occ is None:
                continue
            if from_d is not None and occ < from_d:
                continue
            if to_d is not None and occ > to_d:
                continue
            matched_items.append({
                "seq": seq,
                "movement_id": mv["movement_id"],
                "from_bucket": mv["from_bucket"],
                "to_bucket": mv["to_bucket"],
                "sku_id": mv["sku_id"],
                "quantity_each": mv["quantity_each"],
                "occurred_at": occ,
                "op": mop,
            })
        total_matched = len(matched_items)
        after = [x for x in matched_items if x["seq"] > cur_seq]
        page = after[:lim_i]
        next_cur = str(page[-1]["seq"]) if len(after) > lim_i and page else None
        return ok({"items": page, "next_cursor": next_cur, "total_matched": total_matched})

    if op == "inventory_summary":
        gb = req.get("group_by")
        sku_f = req.get("sku_id")
        if gb not in {"dc", "region", "sku", "lot"}:
            return err("VALIDATION", "invalid group_by")
        if sku_f is not None and (not is_str(sku_f) or sku_f not in st.skus):
            return err("NOT_FOUND", "unknown sku")
        skus = [str(sku_f)] if sku_f is not None else sorted(st.skus)
        if gb == "dc":
            groups = []
            for did in sorted(st.dcs):
                groups.append({
                    "dc_id": did,
                    "available_each": sum(st.mat_bal.get((f"DC:{did}:AVAILABLE", sk), 0) for sk in skus),
                    "reserved_each": sum(st.mat_bal.get((f"DC:{did}:RESERVED", sk), 0) for sk in skus),
                    "staged_each": sum(st.mat_bal.get((f"DC:{did}:OUTBOUND_STAGING", sk), 0) for sk in skus),
                    "quarantine_each": sum(st.mat_bal.get((f"DC:{did}:QUARANTINE", sk), 0) for sk in skus),
                })
            return ok({"group_by": "dc", "groups": groups})
        if gb == "region":
            regions = sorted({dc["region"] for dc in st.dcs.values()})
            groups = []
            for reg in regions:
                rdcs = [did for did, dc in st.dcs.items() if dc["region"] == reg]
                groups.append({
                    "region": reg,
                    "available_each": sum(st.mat_bal.get((f"DC:{d}:AVAILABLE", sk), 0) for d in rdcs for sk in skus),
                    "reserved_each": sum(st.mat_bal.get((f"DC:{d}:RESERVED", sk), 0) for d in rdcs for sk in skus),
                    "in_transit_inbound_each": sum(
                        t["quantity_each"] for t in st.region_transfers.values()
                        if t["status"] == "IN_TRANSIT" and t["to_region"] == reg and t["sku_id"] in skus
                    ),
                    "in_transit_outbound_each": sum(
                        t["quantity_each"] for t in st.region_transfers.values()
                        if t["status"] == "IN_TRANSIT" and t["from_region"] == reg and t["sku_id"] in skus
                    ),
                })
            return ok({"group_by": "region", "groups": groups})
        if gb == "sku":
            groups = []
            for sk in skus:
                groups.append({
                    "sku_id": sk,
                    "dc_available_each": sum(st.mat_bal.get((f"DC:{d}:AVAILABLE", sk), 0) for d in st.dcs),
                    "dc_reserved_each": sum(st.mat_bal.get((f"DC:{d}:RESERVED", sk), 0) for d in st.dcs),
                    "in_transit_each": st.mat_bal.get(("IN_TRANSIT", sk), 0),
                    "store_on_hand_each": sum(st.mat_bal.get((f"STORE:{sid}:ON_HAND", sk), 0) for sid in st.stores),
                })
            return ok({"group_by": "sku", "groups": groups})
        # lot
        groups = [
            {
                "lot_id": lot["lot_id"],
                "dc_id": lot["dc_id"],
                "sku_id": lot["sku_id"],
                "status": lot.get("status", "ACTIVE"),
                "available_each": lot["available_each"],
                "reserved_each": lot["reserved_each"],
                "in_transit_each": lot.get("in_transit_each", 0),
                "quarantined_each": lot.get("quarantined_each", 0),
                "expired_each": lot["expired_each"],
            }
            for lot in sorted(st.lots.values(), key=lambda x: x["lot_id"])
            if lot["sku_id"] in skus
        ]
        return ok({"group_by": "lot", "groups": groups})

    # --- T35 Checkpoint & Restore ---
    if op == "create_checkpoint":
        cid = req.get("checkpoint_id")
        if not is_str(cid):
            return err("VALIDATION", "invalid checkpoint_id")
        if cid in st.checkpoints:
            return err("CONFLICT", "duplicate checkpoint_id")
        st.checkpoints[str(cid)] = st.snapshot_state()
        return ok({
            "checkpoint_id": str(cid),
            "movement_count": len(st.movements),
            "outbox_last_seq": len(st.outbox),
        })

    if op == "restore_checkpoint":
        cid = req.get("checkpoint_id")
        if not is_str(cid):
            return err("VALIDATION", "invalid checkpoint_id")
        if cid not in st.checkpoints:
            return err("NOT_FOUND", "missing checkpoint")
        st.restore_state(st.checkpoints[str(cid)])
        return ok({
            "checkpoint_id": str(cid),
            "movement_count": len(st.movements),
            "outbox_last_seq": len(st.outbox),
        })

    return err("UNKNOWN", op)
