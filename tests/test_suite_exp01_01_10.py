from __future__ import annotations

from pathlib import Path

from harness.config import DEFAULT_HARNESS_ROOT
from harness.grader import run_grader


_REF_IMPL = '''from __future__ import annotations

_TIERS = {"FLAGSHIP": 3, "STANDARD": 2, "OUTLET": 1}
_UNITS = {"EACH", "CASE", "PALLET"}


def _s(v: object) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _i(v: object) -> bool:
    return type(v) is int


def _ok(data: dict) -> dict:
    return {"ok": True, "data": data}


def _err(code: str, msg: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": msg}}


class System:
    def __init__(self) -> None:
        self.suppliers: dict[str, dict] = {}
        self.dcs: dict[str, dict] = {}
        self.stores: dict[str, dict] = {}
        self.credit_used: dict[str, int] = {}
        self.affinities: dict[str, list[str]] = {}
        self.skus: dict[str, dict] = {}
        self.movements: list[dict] = []
        self.movement_ids: set[str] = set()
        self.mat_bal: dict[tuple[str, str], int] = {}
        self.frozen: set[tuple[str, str]] = set()
        self.pos: dict[str, dict] = {}
        self.spos: dict[str, dict] = {}
        self.grns: set[str] = set()
        self.wms_by_event: dict[str, dict] = {}
        self.wms_by_key: dict[str, dict] = {}
        self.transfers: dict[str, dict] = {}
        self.allocs: set[str] = set()
        self._seq = 0

    def _next_mv(self) -> str:
        self._seq += 1
        return f"AUTO-MV-{self._seq}"

    def _convert(self, sku_id: str, qty: object, unit: object) -> int | None:
        if not _s(sku_id) or sku_id not in self.skus:
            return None
        if unit not in _UNITS or not _i(qty) or qty <= 0:
            return None
        sku = self.skus[sku_id]
        if unit == "EACH":
            return qty
        if unit == "CASE":
            return qty * sku["units_per_case"]
        return qty * sku["cases_per_pallet"] * sku["units_per_case"]

    def _append(self, mid: str, fb: str, tb: str, sku_id: str, qty_each: int) -> dict:
        mv = {
            "movement_id": mid,
            "from_bucket": fb,
            "to_bucket": tb,
            "sku_id": sku_id,
            "quantity_each": qty_each,
        }
        self.movements.append(mv)
        self.movement_ids.add(mid)
        self.mat_bal[(fb, sku_id)] = self.mat_bal.get((fb, sku_id), 0) - qty_each
        self.mat_bal[(tb, sku_id)] = self.mat_bal.get((tb, sku_id), 0) + qty_each
        return dict(mv)

    def _replay(self, bucket: str, sku_id: str) -> int:
        total = 0
        for mv in self.movements:
            if mv["sku_id"] == sku_id:
                if mv["to_bucket"] == bucket:
                    total += mv["quantity_each"]
                if mv["from_bucket"] == bucket:
                    total -= mv["quantity_each"]
        return total

    def handle(self, req: dict) -> dict:
        if not isinstance(req, dict):
            return _err("BAD", "not a dict")
        op = req.get("op")
        if op == "register_supplier":
            sid, name = req.get("supplier_id"), req.get("name")
            if not _s(sid) or not _s(name) or sid in self.suppliers:
                return _err("BAD", "invalid supplier")
            rec = {"supplier_id": sid, "name": name}
            self.suppliers[sid] = rec
            return _ok(dict(rec))
        if op == "register_dc":
            did, name, region = req.get("dc_id"), req.get("name"), req.get("region")
            if not (_s(did) and _s(name) and _s(region)) or did in self.dcs:
                return _err("BAD", "invalid dc")
            rec = {"dc_id": did, "name": name, "region": region}
            self.dcs[did] = rec
            return _ok(dict(rec))
        if op == "register_store":
            sid, name, tier, lim = req.get("store_id"), req.get("name"), req.get("tier"), req.get("credit_limit")
            if not (_s(sid) and _s(name)) or sid in self.stores or tier not in _TIERS or not _i(lim) or lim < 0:
                return _err("BAD", "invalid store")
            rec = {"store_id": sid, "name": name, "tier": tier, "credit_limit": lim}
            self.stores[sid] = rec
            self.credit_used[sid] = 0
            return _ok(dict(rec))
        if op == "register_sku":
            sku_id, name, sup_id = req.get("sku_id"), req.get("name"), req.get("supplier_id")
            upc, cpp = req.get("units_per_case"), req.get("cases_per_pallet")
            if not (_s(sku_id) and _s(name) and _s(sup_id)) or sku_id in self.skus or sup_id not in self.suppliers:
                return _err("BAD", "invalid sku")
            if not (_i(upc) and upc > 0 and _i(cpp) and cpp > 0):
                return _err("BAD", "bad pack")
            rec = {"sku_id": sku_id, "name": name, "supplier_id": sup_id, "units_per_case": upc, "cases_per_pallet": cpp}
            self.skus[sku_id] = rec
            return _ok(dict(rec))
        if op == "convert_uom":
            each = self._convert(req.get("sku_id"), req.get("quantity"), req.get("unit"))
            if each is None:
                return _err("BAD", "bad uom")
            return _ok({"sku_id": req["sku_id"], "quantity_each": each, "unit": "EACH"})
        if op == "get_entity":
            buckets = {"supplier": self.suppliers, "dc": self.dcs, "store": self.stores, "sku": self.skus}
            et, eid = req.get("entity_type"), req.get("id")
            if et not in buckets or not _s(eid) or eid not in buckets[et]:
                return _err("NOT_FOUND", "missing")
            return _ok(dict(buckets[et][eid]))
        if op == "stock_in":
            mid, did, sku_id = req.get("movement_id"), req.get("dc_id"), req.get("sku_id")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"))
            if not _s(mid) or mid in self.movement_ids or not _s(did) or did not in self.dcs or each is None:
                return _err("BAD", "stock_in invalid")
            return _ok(self._append(mid, "EXTERNAL_VENDOR", f"DC:{did}:AVAILABLE", sku_id, each))
        if op == "stock_out":
            mid, did, sku_id = req.get("movement_id"), req.get("dc_id"), req.get("sku_id")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"))
            if not _s(mid) or mid in self.movement_ids or not _s(did) or did not in self.dcs or each is None:
                return _err("BAD", "stock_out invalid")
            fb = f"DC:{did}:AVAILABLE"
            if self.mat_bal.get((fb, sku_id), 0) < each:
                return _err("INSUFFICIENT", "not enough")
            return _ok(self._append(mid, fb, "OUTBOUND_CONSUMED", sku_id, each))
        if op == "get_balance":
            b, sku_id = req.get("bucket"), req.get("sku_id")
            if not _s(b) or not _s(sku_id) or sku_id not in self.skus:
                return _err("BAD", "bad balance query")
            return _ok({"bucket": b, "sku_id": sku_id, "quantity_each": self.mat_bal.get((b, sku_id), 0)})
        if op == "export_ledger":
            return _ok({"movements": [dict(m) for m in self.movements]})
        if op == "set_store_dc_affinity":
            sid, prio = req.get("store_id"), req.get("dc_priority")
            if not _s(sid) or sid not in self.stores or not isinstance(prio, list) or not prio:
                return _err("BAD", "bad affinity")
            if len(set(prio)) != len(prio) or any(not _s(d) or d not in self.dcs for d in prio):
                return _err("BAD", "bad dc list")
            self.affinities[sid] = list(prio)
            return _ok({"store_id": sid, "dc_priority": list(prio)})
        if op == "submit_po":
            po_id, sid, dc_id = req.get("po_id"), req.get("store_id"), req.get("dc_id")
            price, lines = req.get("unit_price"), req.get("lines")
            allow_split = req.get("allow_split", False)
            if type(allow_split) is not bool:
                return _err("BAD", "allow_split must be bool")
            if not _s(po_id) or po_id in self.pos or not _s(sid) or sid not in self.stores:
                return _err("BAD", "bad po")
            if not _i(price) or price < 0 or not isinstance(lines, list) or not lines:
                return _err("BAD", "bad price/lines")
            agg: dict[str, int] = {}
            for ln in lines:
                if not isinstance(ln, dict):
                    return _err("BAD", "bad line")
                each = self._convert(ln.get("sku_id"), ln.get("quantity"), ln.get("unit"))
                if each is None:
                    return _err("BAD", "bad line qty")
                agg[ln["sku_id"]] = agg.get(ln["sku_id"], 0) + each
            full_cost = sum(agg.values()) * price
            if self.credit_used[sid] + full_cost > self.stores[sid]["credit_limit"]:
                return _err("CREDIT", "exceeds credit")
            if dc_id is None:
                prio = self.affinities.get(sid)
                if not prio:
                    return _err("NO_AFFINITY", "no affinity")
                chosen = None
                if allow_split:
                    best_fulfill = -1
                    for cand in prio:
                        if any((cand, sk) in self.frozen for sk in agg):
                            continue
                        fulfill = sum(min(max(0, self.mat_bal.get((f"DC:{cand}:AVAILABLE", sk), 0)), q) for sk, q in agg.items())
                        if fulfill > best_fulfill:
                            best_fulfill = fulfill
                            chosen = cand
                else:
                    for cand in prio:
                        if any((cand, sk) in self.frozen for sk in agg):
                            continue
                        if all(self.mat_bal.get((f"DC:{cand}:AVAILABLE", sk), 0) >= q for sk, q in agg.items()):
                            chosen = cand
                            break
                if chosen is None:
                    return _err("NO_DC", "no eligible dc")
                dc_id = chosen
            elif not _s(dc_id) or dc_id not in self.dcs:
                return _err("BAD", "bad dc")
            if any((dc_id, sk) in self.frozen for sk in agg):
                return _err("FROZEN", "sku frozen")
            if not allow_split:
                if any(self.mat_bal.get((f"DC:{dc_id}:AVAILABLE", sk), 0) < q for sk, q in agg.items()):
                    return _err("ATP", "insufficient stock")
                for sk, q in agg.items():
                    self._append(self._next_mv(), f"DC:{dc_id}:AVAILABLE", f"DC:{dc_id}:RESERVED", sk, q)
                self.credit_used[sid] += full_cost
                rec = {
                    "po_id": po_id,
                    "store_id": sid,
                    "dc_id": dc_id,
                    "status": "RESERVED",
                    "total_cost": full_cost,
                    "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
                }
                self.pos[po_id] = rec
                return _ok(dict(rec))
            imm: dict[str, int] = {}
            bo: dict[str, int] = {}
            for sk, q in agg.items():
                avail = max(0, self.mat_bal.get((f"DC:{dc_id}:AVAILABLE", sk), 0))
                take = min(avail, q)
                if take > 0:
                    imm[sk] = take
                if q - take > 0:
                    bo[sk] = q - take
            if not bo:
                for sk, q in agg.items():
                    self._append(self._next_mv(), f"DC:{dc_id}:AVAILABLE", f"DC:{dc_id}:RESERVED", sk, q)
                self.credit_used[sid] += full_cost
                rec = {
                    "po_id": po_id,
                    "store_id": sid,
                    "dc_id": dc_id,
                    "status": "RESERVED",
                    "total_cost": full_cost,
                    "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
                }
                self.pos[po_id] = rec
                return _ok(dict(rec))
            if not imm:
                rec = {
                    "po_id": po_id,
                    "store_id": sid,
                    "dc_id": dc_id,
                    "status": "BACKORDERED",
                    "total_cost": 0,
                    "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
                }
                self.pos[po_id] = rec
                return _ok(dict(rec))
            imm_cost = sum(imm.values()) * price
            bo_cost = sum(bo.values()) * price
            for sk, q in imm.items():
                self._append(self._next_mv(), f"DC:{dc_id}:AVAILABLE", f"DC:{dc_id}:RESERVED", sk, q)
            self.credit_used[sid] += imm_cost
            cid_a, cid_b = f"{po_id}-A", f"{po_id}-B"
            self.pos[cid_a] = {
                "po_id": cid_a,
                "store_id": sid,
                "dc_id": dc_id,
                "status": "RESERVED",
                "total_cost": imm_cost,
                "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in imm.items()],
            }
            self.pos[cid_b] = {
                "po_id": cid_b,
                "store_id": sid,
                "dc_id": dc_id,
                "status": "BACKORDERED",
                "total_cost": bo_cost,
                "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in bo.items()],
            }
            root = {
                "po_id": po_id,
                "store_id": sid,
                "dc_id": dc_id,
                "status": "SPLIT",
                "total_cost": imm_cost,
                "children": [cid_a, cid_b],
                "lines": [{"sku_id": sk, "quantity_each": q} for sk, q in agg.items()],
            }
            self.pos[po_id] = root
            return _ok(dict(root))
        if op == "get_po":
            po_id = req.get("po_id")
            if not _s(po_id) or po_id not in self.pos:
                return _err("NOT_FOUND", "missing po")
            return _ok(dict(self.pos[po_id]))
        if op == "create_supplier_po":
            spo_id, sup_id, did, sku_id = req.get("spo_id"), req.get("supplier_id"), req.get("dc_id"), req.get("sku_id")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"))
            if not _s(spo_id) or spo_id in self.spos or sup_id not in self.suppliers or did not in self.dcs or each is None:
                return _err("BAD", "bad spo")
            if self.skus[sku_id]["supplier_id"] != sup_id:
                return _err("WRONG_SUPPLIER", "mismatch")
            rec = {"spo_id": spo_id, "supplier_id": sup_id, "dc_id": did, "sku_id": sku_id, "ordered_each": each, "received_each": 0, "status": "CREATED"}
            self.spos[spo_id] = rec
            return _ok(dict(rec))
        if op == "acknowledge_supplier_po":
            spo_id = req.get("spo_id")
            if not _s(spo_id) or spo_id not in self.spos or self.spos[spo_id]["status"] != "CREATED":
                return _err("BAD", "cannot ack")
            self.spos[spo_id]["status"] = "ACKNOWLEDGED"
            return _ok(dict(self.spos[spo_id]))
        if op == "receive_supplier_goods":
            grn_id, spo_id = req.get("grn_id"), req.get("spo_id")
            if not _s(grn_id) or grn_id in self.grns or not _s(spo_id) or spo_id not in self.spos:
                return _err("BAD", "bad grn")
            spo = self.spos[spo_id]
            if spo["status"] not in {"ACKNOWLEDGED", "PARTIALLY_RECEIVED"}:
                return _err("BAD_STATE", "not receivable")
            each = self._convert(spo["sku_id"], req.get("quantity"), req.get("unit"))
            if each is None or spo["received_each"] + each > spo["ordered_each"]:
                return _err("OVER_RECEIPT", "exceeds ordered")
            self.grns.add(grn_id)
            self._append(self._next_mv(), "EXTERNAL_VENDOR", f"DC:{spo['dc_id']}:AVAILABLE", spo["sku_id"], each)
            spo["received_each"] += each
            spo["status"] = "RECEIVED" if spo["received_each"] == spo["ordered_each"] else "PARTIALLY_RECEIVED"
            return _ok({"grn_id": grn_id, "spo_id": spo_id, "dc_id": spo["dc_id"], "sku_id": spo["sku_id"], "received_each": each, "total_received_each": spo["received_each"], "status": spo["status"]})
        if op == "ingest_wms_dispatch":
            eid, key, po_id, shp_id = req.get("event_id"), req.get("idempotency_key"), req.get("po_id"), req.get("shipment_id")
            if not (_s(eid) and _s(key) and _s(po_id) and _s(shp_id)):
                return _err("BAD", "missing fields")
            if eid in self.wms_by_event:
                return self.wms_by_event[eid]
            if key in self.wms_by_key:
                return self.wms_by_key[key]
            if po_id not in self.pos or self.pos[po_id]["status"] != "RESERVED":
                return _err("BAD_PO", "po not reserved")
            po = self.pos[po_id]
            total = 0
            for ln in po["lines"]:
                self._append(self._next_mv(), f"DC:{po['dc_id']}:RESERVED", "IN_TRANSIT", ln["sku_id"], ln["quantity_each"])
                total += ln["quantity_each"]
            po["status"] = "DISPATCHED"
            resp = _ok({"event_id": eid, "idempotency_key": key, "po_id": po_id, "shipment_id": shp_id, "dc_id": po["dc_id"], "status": "DISPATCHED", "total_dispatched_each": total})
            self.wms_by_event[eid] = resp
            self.wms_by_key[key] = resp
            return resp
        if op == "inject_balance_drift":
            b, sku_id, delta = req.get("bucket"), req.get("sku_id"), req.get("delta_each")
            if not _s(b) or not _s(sku_id) or sku_id not in self.skus or not _i(delta) or delta == 0:
                return _err("BAD", "bad drift")
            self.mat_bal[(b, sku_id)] = self.mat_bal.get((b, sku_id), 0) + delta
            return _ok({"bucket": b, "sku_id": sku_id, "materialized_each": self.mat_bal[(b, sku_id)]})
        if op == "reconcile_sku":
            did, sku_id = req.get("dc_id"), req.get("sku_id")
            if not _s(did) or did not in self.dcs or not _s(sku_id) or sku_id not in self.skus:
                return _err("BAD", "bad reconcile")
            ab, rb = f"DC:{did}:AVAILABLE", f"DC:{did}:RESERVED"
            am, ar = self.mat_bal.get((ab, sku_id), 0), self._replay(ab, sku_id)
            rm, rr = self.mat_bal.get((rb, sku_id), 0), self._replay(rb, sku_id)
            drift = (am != ar) or (rm != rr)
            if drift:
                self.frozen.add((did, sku_id))
            return _ok({"dc_id": did, "sku_id": sku_id, "drift_detected": drift, "frozen": (did, sku_id) in self.frozen, "available_materialized": am, "available_replayed": ar, "reserved_materialized": rm, "reserved_replayed": rr})
        if op == "rebuild_projection":
            did, sku_id = req.get("dc_id"), req.get("sku_id")
            if not _s(did) or did not in self.dcs or not _s(sku_id) or sku_id not in self.skus:
                return _err("BAD", "bad rebuild")
            ab, rb = f"DC:{did}:AVAILABLE", f"DC:{did}:RESERVED"
            ar, rr = self._replay(ab, sku_id), self._replay(rb, sku_id)
            self.mat_bal[(ab, sku_id)] = ar
            self.mat_bal[(rb, sku_id)] = rr
            self.frozen.discard((did, sku_id))
            return _ok({"dc_id": did, "sku_id": sku_id, "frozen": False, "available_each": ar, "reserved_each": rr})
        if op == "initiate_dc_transfer":
            tid, fdc, tdc, sku_id = req.get("transfer_id"), req.get("from_dc_id"), req.get("to_dc_id"), req.get("sku_id")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"))
            if not _s(tid) or tid in self.transfers or fdc not in self.dcs or tdc not in self.dcs or fdc == tdc or each is None:
                return _err("BAD", "bad transfer")
            if (fdc, sku_id) in self.frozen or (tdc, sku_id) in self.frozen:
                return _err("FROZEN", "frozen")
            if self.mat_bal.get((f"DC:{fdc}:AVAILABLE", sku_id), 0) < each:
                return _err("ATP", "insufficient")
            self._append(self._next_mv(), f"DC:{fdc}:AVAILABLE", "IN_TRANSIT_INTER_DC", sku_id, each)
            rec = {"transfer_id": tid, "from_dc_id": fdc, "to_dc_id": tdc, "sku_id": sku_id, "quantity_each": each, "status": "IN_TRANSIT"}
            self.transfers[tid] = rec
            return _ok(dict(rec))
        if op == "complete_dc_transfer":
            tid = req.get("transfer_id")
            if not _s(tid) or tid not in self.transfers or self.transfers[tid]["status"] != "IN_TRANSIT":
                return _err("BAD", "cannot complete")
            tr = self.transfers[tid]
            if (tr["to_dc_id"], tr["sku_id"]) in self.frozen:
                return _err("FROZEN", "dest frozen")
            self._append(self._next_mv(), "IN_TRANSIT_INTER_DC", f"DC:{tr['to_dc_id']}:AVAILABLE", tr["sku_id"], tr["quantity_each"])
            tr["status"] = "COMPLETED"
            return _ok(dict(tr))
        if op == "get_transfer":
            tid = req.get("transfer_id")
            if not _s(tid) or tid not in self.transfers:
                return _err("NOT_FOUND", "missing")
            return _ok(dict(self.transfers[tid]))
        if op == "allocate_fair_share":
            aid, did, sku_id, reqs = req.get("allocation_id"), req.get("dc_id"), req.get("sku_id"), req.get("requests")
            if not _s(aid) or aid in self.allocs or did not in self.dcs or sku_id not in self.skus or not isinstance(reqs, list) or not reqs:
                return _err("BAD", "bad alloc")
            if (did, sku_id) in self.frozen:
                return _err("FROZEN", "frozen")
            parsed = []
            seen_stores = set()
            for r in reqs:
                if not isinstance(r, dict):
                    return _err("BAD", "bad req")
                sid = r.get("store_id")
                each = self._convert(sku_id, r.get("quantity"), r.get("unit"))
                if not _s(sid) or sid not in self.stores or sid in seen_stores or each is None:
                    return _err("BAD", "bad store/qty")
                seen_stores.add(sid)
                parsed.append((sid, self.stores[sid]["tier"], each))
            avail = self.mat_bal.get((f"DC:{did}:AVAILABLE", sku_id), 0)
            req_map = {sid: each for sid, _, each in parsed}
            if sum(req_map.values()) <= avail:
                alloc = dict(req_map)
            else:
                alloc = {sid: 0 for sid, _, _ in parsed}
                rem = avail
                while rem > 0:
                    active = [sid for sid, _, _ in parsed if alloc[sid] < req_map[sid]]
                    if not active:
                        break
                    wsum = sum(_TIERS[self.stores[sid]["tier"]] for sid in active)
                    adds = {sid: min(req_map[sid] - alloc[sid], (rem * _TIERS[self.stores[sid]["tier"]]) // wsum) for sid in active}
                    s_add = sum(adds.values())
                    if s_add == 0:
                        break
                    for sid, a in adds.items():
                        alloc[sid] += a
                    rem -= s_add
                while rem > 0:
                    active = [sid for sid, _, _ in parsed if alloc[sid] < req_map[sid]]
                    if not active:
                        break
                    active.sort(key=lambda sid: (-_TIERS[self.stores[sid]["tier"]], sid))
                    for sid in active:
                        if rem <= 0:
                            break
                        alloc[sid] += 1
                        rem -= 1
            self.allocs.add(aid)
            total_alloc = 0
            out = []
            for sid, tier, each in parsed:
                got = alloc[sid]
                if got > 0:
                    self._append(self._next_mv(), f"DC:{did}:AVAILABLE", f"DC:{did}:RESERVED", sku_id, got)
                    total_alloc += got
                out.append({"store_id": sid, "tier": tier, "requested_each": each, "allocated_each": got})
            return _ok({"allocation_id": aid, "dc_id": did, "sku_id": sku_id, "total_allocated_each": total_alloc, "allocations": out})
        return _err("UNKNOWN_OP", str(op))


def create_system() -> System:
    return System()
'''


def test_exp01_tasks_01_to_10_scenarios_pass_reference(tmp_path: Path) -> None:
    pkg = tmp_path / "b2b_retail"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(_REF_IMPL, encoding="utf-8")

    sc_dir = DEFAULT_HARNESS_ROOT / "experiments" / "exp01-b2b-py" / "scenarios"
    scenarios = [sc_dir / f"task_{i:02d}.json" for i in range(1, 11)]
    verdict = run_grader(tmp_path, scenarios)
    assert verdict["passed"] is True, verdict
    assert verdict["invariant_violations_count"] == 0, verdict["invariant_violations"]
    assert verdict["scenarios_passed"] == verdict["scenarios_total"]
