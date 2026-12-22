from __future__ import annotations

from pathlib import Path

from harness.config import DEFAULT_HARNESS_ROOT
from harness.grader import run_grader


_REF_IMPL_15 = '''from __future__ import annotations

from datetime import date

_TIERS = {"FLAGSHIP": 3, "STANDARD": 2, "OUTLET": 1}
_UNITS = {"EACH", "CASE", "PALLET"}


def _s(v: object) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _i(v: object) -> bool:
    return type(v) is int


def _iso_date(v: object) -> bool:
    if not isinstance(v, str) or len(v) != 10:
        return False
    try:
        parsed = date.fromisoformat(v)
    except ValueError:
        return False
    return parsed.isoformat() == v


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
        self.vendor_packs: dict[tuple[str, str], dict] = {}
        self.movements: list[dict] = []
        self.movement_ids: set[str] = set()
        self.mat_bal: dict[tuple[str, str], int] = {}
        self.frozen: set[tuple[str, str]] = set()
        self.pos: dict[str, dict] = {}
        self.po_shipments: dict[str, str] = {}
        self.spos: dict[str, dict] = {}
        self.grns: set[str] = set()
        self.wms_by_event: dict[str, dict] = {}
        self.wms_by_key: dict[str, dict] = {}
        self.rcp_by_event: dict[str, dict] = {}
        self.rcp_by_key: dict[str, dict] = {}
        self.disc_receipts: set[str] = set()
        self.rmas: dict[str, dict] = {}
        self.transfers: dict[str, dict] = {}
        self.allocs: set[str] = set()
        self.lots: dict[str, dict] = {}
        self._seq = 0

    def _next_mv(self) -> str:
        self._seq += 1
        return f"AUTO-MV-{self._seq}"

    def _pack_for(self, sku_id: str, supplier_id: object = None) -> tuple[int, int] | None:
        if not _s(sku_id) or sku_id not in self.skus:
            return None
        sku = self.skus[sku_id]
        if supplier_id is None:
            return sku["units_per_case"], sku["cases_per_pallet"]
        if not _s(supplier_id):
            return None
        if supplier_id == sku["supplier_id"]:
            return sku["units_per_case"], sku["cases_per_pallet"]
        vp = self.vendor_packs.get((sku_id, supplier_id))
        if vp is None:
            return None
        return vp["units_per_case"], vp["cases_per_pallet"]

    def _convert(self, sku_id: str, qty: object, unit: object, supplier_id: object = None) -> int | None:
        pack = self._pack_for(sku_id, supplier_id)
        if pack is None:
            return None
        if unit not in _UNITS or not _i(qty) or qty <= 0:
            return None
        upc, cpp = pack
        if unit == "EACH":
            return qty
        if unit == "CASE":
            return qty * upc
        return qty * cpp * upc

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
        if op == "register_vendor_pack":
            sku_id, sup_id = req.get("sku_id"), req.get("supplier_id")
            upc, cpp = req.get("units_per_case"), req.get("cases_per_pallet")
            if not _s(sku_id) or sku_id not in self.skus or not _s(sup_id) or sup_id not in self.suppliers:
                return _err("BAD", "unknown sku/supplier")
            if not (_i(upc) and upc > 0 and _i(cpp) and cpp > 0):
                return _err("BAD", "bad pack")
            if sup_id == self.skus[sku_id]["supplier_id"] or (sku_id, sup_id) in self.vendor_packs:
                return _err("DUPLICATE", "pack exists")
            rec = {"sku_id": sku_id, "supplier_id": sup_id, "units_per_case": upc, "cases_per_pallet": cpp}
            self.vendor_packs[(sku_id, sup_id)] = rec
            return _ok(dict(rec))
        if op == "convert_uom":
            each = self._convert(req.get("sku_id"), req.get("quantity"), req.get("unit"), req.get("supplier_id"))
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
                each = self._convert(ln.get("sku_id"), ln.get("quantity"), ln.get("unit"), ln.get("supplier_id"))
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
            if not _s(spo_id) or spo_id in self.spos or not _s(sup_id) or sup_id not in self.suppliers or not _s(did) or did not in self.dcs:
                return _err("BAD", "bad spo")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"), sup_id)
            if each is None:
                return _err("WRONG_SUPPLIER", "bad pack or supplier")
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
            each = self._convert(spo["sku_id"], req.get("quantity"), req.get("unit"), spo["supplier_id"])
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
            if po_id not in self.pos:
                return _err("BAD_PO", "missing po")
            po = self.pos[po_id]
            if po["status"] == "RECEIPT_PENDING_DISPATCH":
                if self.po_shipments.get(po_id) != shp_id:
                    return _err("MISMATCH", "shipment mismatch")
                total = 0
                for ln in po["lines"]:
                    self._append(self._next_mv(), f"DC:{po['dc_id']}:RESERVED", "IN_TRANSIT", ln["sku_id"], ln["quantity_each"])
                    self._append(self._next_mv(), "IN_TRANSIT", f"STORE:{po['store_id']}:ON_HAND", ln["sku_id"], ln["quantity_each"])
                    total += ln["quantity_each"]
                po["status"] = "DELIVERED"
                resp = _ok({"event_id": eid, "idempotency_key": key, "po_id": po_id, "shipment_id": shp_id, "dc_id": po["dc_id"], "status": "DELIVERED", "total_dispatched_each": total})
                self.wms_by_event[eid] = resp
                self.wms_by_key[key] = resp
                return resp
            if po["status"] != "RESERVED":
                return _err("BAD_PO", "po not reserved")
            total = 0
            for ln in po["lines"]:
                self._append(self._next_mv(), f"DC:{po['dc_id']}:RESERVED", "IN_TRANSIT", ln["sku_id"], ln["quantity_each"])
                total += ln["quantity_each"]
            po["status"] = "DISPATCHED"
            self.po_shipments[po_id] = shp_id
            resp = _ok({"event_id": eid, "idempotency_key": key, "po_id": po_id, "shipment_id": shp_id, "dc_id": po["dc_id"], "status": "DISPATCHED", "total_dispatched_each": total})
            self.wms_by_event[eid] = resp
            self.wms_by_key[key] = resp
            return resp
        if op == "ingest_store_receipt":
            eid, key, po_id, shp_id = req.get("event_id"), req.get("idempotency_key"), req.get("po_id"), req.get("shipment_id")
            if not (_s(eid) and _s(key) and _s(po_id) and _s(shp_id)):
                return _err("BAD", "missing fields")
            if eid in self.rcp_by_event:
                return self.rcp_by_event[eid]
            if key in self.rcp_by_key:
                return self.rcp_by_key[key]
            if po_id not in self.pos:
                return _err("BAD_PO", "missing po")
            po = self.pos[po_id]
            total = sum(ln["quantity_each"] for ln in po["lines"])
            if po["status"] == "DISPATCHED":
                if self.po_shipments.get(po_id) != shp_id:
                    return _err("MISMATCH", "shipment mismatch")
                for ln in po["lines"]:
                    self._append(self._next_mv(), "IN_TRANSIT", f"STORE:{po['store_id']}:ON_HAND", ln["sku_id"], ln["quantity_each"])
                po["status"] = "DELIVERED"
                resp = _ok({"event_id": eid, "idempotency_key": key, "po_id": po_id, "shipment_id": shp_id, "store_id": po["store_id"], "status": "DELIVERED", "total_received_each": total, "anomaly": None})
                self.rcp_by_event[eid] = resp
                self.rcp_by_key[key] = resp
                return resp
            if po["status"] == "RESERVED":
                self.po_shipments[po_id] = shp_id
                po["status"] = "RECEIPT_PENDING_DISPATCH"
                resp = _ok({"event_id": eid, "idempotency_key": key, "po_id": po_id, "shipment_id": shp_id, "store_id": po["store_id"], "status": "RECEIPT_PENDING_DISPATCH", "total_received_each": total, "anomaly": "OUT_OF_ORDER_RECEIPT"})
                self.rcp_by_event[eid] = resp
                self.rcp_by_key[key] = resp
                return resp
            return _err("BAD_STATE", "invalid po state")
        if op == "record_store_discrepancy_receipt":
            rid, po_id, sku_id = req.get("receipt_id"), req.get("po_id"), req.get("sku_id")
            good, dmg = req.get("good_each"), req.get("damaged_each")
            if not _s(rid) or rid in self.disc_receipts or not _s(po_id) or po_id not in self.pos or not _s(sku_id):
                return _err("BAD", "bad discrepancy")
            if not (_i(good) and good >= 0 and _i(dmg) and dmg >= 0):
                return _err("BAD", "bad qty")
            po = self.pos[po_id]
            if po["status"] != "DISPATCHED":
                return _err("BAD_STATE", "not dispatched")
            shipped = sum(ln["quantity_each"] for ln in po["lines"] if ln["sku_id"] == sku_id)
            if shipped == 0 or good + dmg > shipped:
                return _err("BAD", "qty mismatch")
            short = shipped - good - dmg
            loss = dmg + short
            if good > 0:
                self._append(self._next_mv(), "IN_TRANSIT", f"STORE:{po['store_id']}:ON_HAND", sku_id, good)
            if loss > 0:
                self._append(self._next_mv(), "IN_TRANSIT", "LOSS:UNSELLABLE", sku_id, loss)
            self.disc_receipts.add(rid)
            po["status"] = "DELIVERED_WITH_DISCREPANCY" if loss > 0 else "DELIVERED"
            return _ok({"receipt_id": rid, "po_id": po_id, "store_id": po["store_id"], "sku_id": sku_id, "shipped_each": shipped, "good_each": good, "damaged_each": dmg, "short_each": short, "status": po["status"]})
        if op == "create_rma":
            rma_id, sid, did, sku_id = req.get("rma_id"), req.get("store_id"), req.get("dc_id"), req.get("sku_id")
            ucredit, reason = req.get("unit_credit"), req.get("reason")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"))
            if not _s(rma_id) or rma_id in self.rmas or sid not in self.stores or did not in self.dcs or each is None:
                return _err("BAD", "bad rma")
            if not _i(ucredit) or ucredit < 0 or not _s(reason):
                return _err("BAD", "bad credit/reason")
            sb = f"STORE:{sid}:ON_HAND"
            if self.mat_bal.get((sb, sku_id), 0) < each:
                return _err("INSUFFICIENT", "not enough store stock")
            self._append(self._next_mv(), sb, f"DC:{did}:QUARANTINE", sku_id, each)
            rec = {"rma_id": rma_id, "store_id": sid, "dc_id": did, "sku_id": sku_id, "quantity_each": each, "total_credit": each * ucredit, "reason": reason, "status": "IN_QUARANTINE"}
            self.rmas[rma_id] = rec
            return _ok(dict(rec))
        if op == "dispose_rma":
            rma_id, disp = req.get("rma_id"), req.get("disposition")
            if not _s(rma_id) or rma_id not in self.rmas or self.rmas[rma_id]["status"] != "IN_QUARANTINE":
                return _err("BAD", "bad rma")
            rma = self.rmas[rma_id]
            if disp == "RESTOCK":
                if (rma["dc_id"], rma["sku_id"]) in self.frozen:
                    return _err("FROZEN", "frozen")
                self._append(self._next_mv(), f"DC:{rma['dc_id']}:QUARANTINE", f"DC:{rma['dc_id']}:AVAILABLE", rma["sku_id"], rma["quantity_each"])
                rma["status"] = "RESTOCKED"
            elif disp == "RETURN_TO_VENDOR":
                sup = self.skus[rma["sku_id"]]["supplier_id"]
                self._append(self._next_mv(), f"DC:{rma['dc_id']}:QUARANTINE", f"VENDOR_CREDIT:{sup}", rma["sku_id"], rma["quantity_each"])
                rma["status"] = "RETURNED_TO_VENDOR"
            else:
                return _err("BAD", "bad disposition")
            sid = rma["store_id"]
            self.credit_used[sid] = max(0, self.credit_used[sid] - rma["total_credit"])
            out = dict(rma)
            out["store_credit_used"] = self.credit_used[sid]
            return _ok(out)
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
                    return _err("BAD", "bad req item")
                seen_stores.add(sid)
                parsed.append((sid, self.stores[sid]["tier"], each))
            avail = max(0, self.mat_bal.get((f"DC:{did}:AVAILABLE", sku_id), 0))
            alloc = {sid: 0 for sid, _, _ in parsed}
            req_map = {sid: q for sid, _, q in parsed}
            tier_map = {sid: t for sid, t, _ in parsed}
            if sum(req_map.values()) <= avail:
                alloc = dict(req_map)
            else:
                rem = avail
                while rem > 0:
                    active = [sid for sid, _, _ in parsed if alloc[sid] < req_map[sid]]
                    if not active:
                        break
                    wsum = sum(_TIERS[tier_map[s]] for s in active)
                    adds = {s: min(req_map[s] - alloc[s], (rem * _TIERS[tier_map[s]]) // wsum) for s in active}
                    sadd = sum(adds.values())
                    if sadd == 0:
                        break
                    for s, a in adds.items():
                        alloc[s] += a
                    rem -= sadd
                while rem > 0:
                    active = [sid for sid, _, _ in parsed if alloc[sid] < req_map[sid]]
                    if not active:
                        break
                    active.sort(key=lambda s: (-_TIERS[tier_map[s]], s))
                    for s in active:
                        if rem == 0:
                            break
                        alloc[s] += 1
                        rem -= 1
            for sid, _, _ in parsed:
                if alloc[sid] > 0:
                    self._append(self._next_mv(), f"DC:{did}:AVAILABLE", f"DC:{did}:RESERVED", sku_id, alloc[sid])
            self.allocs.add(aid)
            return _ok({
                "allocation_id": aid,
                "dc_id": did,
                "sku_id": sku_id,
                "total_allocated_each": sum(alloc.values()),
                "allocations": [{"store_id": sid, "tier": tier, "requested_each": q, "allocated_each": alloc[sid]} for sid, tier, q in parsed],
            })
        if op == "receive_lot":
            lid, did, sku_id, exp = req.get("lot_id"), req.get("dc_id"), req.get("sku_id"), req.get("expiry_date")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"), req.get("supplier_id"))
            if not _s(lid) or lid in self.lots or did not in self.dcs or sku_id not in self.skus or each is None or not _iso_date(exp):
                return _err("BAD", "bad lot")
            if (did, sku_id) in self.frozen:
                return _err("FROZEN", "frozen")
            self._append(self._next_mv(), "EXTERNAL_VENDOR", f"DC:{did}:AVAILABLE", sku_id, each)
            rec = {"lot_id": lid, "dc_id": did, "sku_id": sku_id, "expiry_date": exp, "available_each": each, "reserved_each": 0, "expired_each": 0}
            self.lots[lid] = rec
            return _ok(dict(rec))
        if op == "reserve_fefo_po":
            po_id, sid, did, sku_id = req.get("po_id"), req.get("store_id"), req.get("dc_id"), req.get("sku_id")
            price, as_of = req.get("unit_price"), req.get("as_of_date")
            each = self._convert(sku_id, req.get("quantity"), req.get("unit"))
            if not _s(po_id) or po_id in self.pos or sid not in self.stores or did not in self.dcs or each is None or not _i(price) or price < 0 or not _iso_date(as_of):
                return _err("BAD", "bad fefo po")
            if (did, sku_id) in self.frozen:
                return _err("FROZEN", "frozen")
            total_cost = each * price
            if self.credit_used[sid] + total_cost > self.stores[sid]["credit_limit"]:
                return _err("CREDIT", "credit exceeded")
            elig = [
                lot for lot in self.lots.values()
                if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot["available_each"] > 0 and lot["expiry_date"] > as_of
            ]
            elig.sort(key=lambda x: (x["expiry_date"], x["lot_id"]))
            if sum(x["available_each"] for x in elig) < each:
                return _err("ATP", "insufficient eligible lots")
            rem = each
            allocs = []
            for lot in elig:
                if rem == 0:
                    break
                take = min(lot["available_each"], rem)
                lot["available_each"] -= take
                lot["reserved_each"] += take
                self._append(self._next_mv(), f"DC:{did}:AVAILABLE", f"DC:{did}:RESERVED", sku_id, take)
                allocs.append({"lot_id": lot["lot_id"], "expiry_date": lot["expiry_date"], "quantity_each": take})
                rem -= take
            self.credit_used[sid] += total_cost
            self.pos[po_id] = {
                "po_id": po_id,
                "store_id": sid,
                "dc_id": did,
                "status": "RESERVED",
                "total_cost": total_cost,
                "lines": [{"sku_id": sku_id, "quantity_each": each}],
            }
            return _ok({
                "po_id": po_id,
                "store_id": sid,
                "dc_id": did,
                "sku_id": sku_id,
                "status": "RESERVED",
                "total_cost": total_cost,
                "quantity_each": each,
                "lot_allocations": allocs,
            })
        if op == "quarantine_expired_lots":
            did, sku_id, as_of = req.get("dc_id"), req.get("sku_id"), req.get("as_of_date")
            if did not in self.dcs or sku_id not in self.skus or not _iso_date(as_of):
                return _err("BAD", "bad quarantine")
            exp_lots = [
                lot for lot in self.lots.values()
                if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot["available_each"] > 0 and lot["expiry_date"] <= as_of
            ]
            exp_lots.sort(key=lambda x: x["lot_id"])
            moved_total = 0
            out_lots = []
            for lot in exp_lots:
                q = lot["available_each"]
                lot["available_each"] = 0
                lot["expired_each"] += q
                self._append(self._next_mv(), f"DC:{did}:AVAILABLE", "LOSS:EXPIRED", sku_id, q)
                moved_total += q
                out_lots.append({"lot_id": lot["lot_id"], "quarantined_each": q})
            return _ok({"dc_id": did, "sku_id": sku_id, "as_of_date": as_of, "quarantined_each": moved_total, "lots": out_lots})
        if op == "get_atp":
            did, sku_id = req.get("dc_id"), req.get("sku_id")
            as_of = req.get("as_of_date")
            if did not in self.dcs or sku_id not in self.skus:
                return _err("BAD", "unknown entity")
            if as_of is not None and not _iso_date(as_of):
                return _err("BAD", "bad date")
            avail = self.mat_bal.get((f"DC:{did}:AVAILABLE", sku_id), 0)
            if as_of is not None:
                exp_avail = sum(
                    lot["available_each"] for lot in self.lots.values()
                    if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot["available_each"] > 0 and lot["expiry_date"] <= as_of
                )
                avail -= exp_avail
            reserved = self.mat_bal.get((f"DC:{did}:RESERVED", sku_id), 0)
            inbound = sum(
                s["ordered_each"] - s["received_each"]
                for s in self.spos.values()
                if s["dc_id"] == did and s["sku_id"] == sku_id and s["status"] in {"CREATED", "ACKNOWLEDGED", "PARTIALLY_RECEIVED"}
            )
            transit = sum(
                t["quantity_each"]
                for t in self.transfers.values()
                if t["to_dc_id"] == did and t["sku_id"] == sku_id and t["status"] == "IN_TRANSIT"
            )
            backordered = sum(
                ln["quantity_each"]
                for po in self.pos.values()
                if po["dc_id"] == did and po["status"] == "BACKORDERED"
                for ln in po["lines"]
                if ln["sku_id"] == sku_id
            )
            lots = [
                lot for lot in self.lots.values()
                if lot["dc_id"] == did and lot["sku_id"] == sku_id and lot["available_each"] > 0
                and (as_of is None or lot["expiry_date"] > as_of)
            ]
            lots.sort(key=lambda x: (x["expiry_date"], x["lot_id"]))
            return _ok({
                "dc_id": did,
                "sku_id": sku_id,
                "available_each": avail,
                "reserved_each": reserved,
                "inbound_po_each": inbound,
                "in_transit_in_each": transit,
                "backordered_each": backordered,
                "net_atp_each": avail + inbound + transit - backordered,
                "lots": [{"lot_id": x["lot_id"], "expiry_date": x["expiry_date"], "available_each": x["available_each"]} for x in lots],
            })
        return _err("UNKNOWN", str(op))


def create_system() -> System:
    return System()
'''


def test_exp01_tasks_01_to_15_scenarios_pass_reference(tmp_path: Path) -> None:
    ws = tmp_path / "ref_ws"
    pkg = ws / "b2b_retail"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(_REF_IMPL_15, encoding="utf-8")

    sc_dir = DEFAULT_HARNESS_ROOT / "experiments" / "exp01-b2b-py" / "scenarios"
    files = [sc_dir / f"task_{i:02d}.json" for i in range(1, 16)]
    verdict = run_grader(ws, files)
    assert verdict["passed"] is True, verdict
    assert verdict["scenarios_passed"] == verdict["scenarios_total"]
    assert verdict["invariant_violations_count"] == 0
