from __future__ import annotations

from datetime import date, timedelta
from typing import Any

TIERS: dict[str, int] = {"FLAGSHIP": 3, "STANDARD": 2, "OUTLET": 1}
UNITS: set[str] = {"EACH", "CASE", "PALLET"}
ACTOR_TYPES: set[str] = {"STORE", "SUPPLIER", "WMS", "ADMIN", "SYSTEM"}


def is_str(v: object) -> bool:
    return isinstance(v, str) and bool(v.strip())


def is_int(v: object) -> bool:
    return type(v) is int


def is_iso_date(v: object) -> bool:
    if not isinstance(v, str) or len(v) != 10:
        return False
    try:
        parsed = date.fromisoformat(v)
    except ValueError:
        return False
    return parsed.isoformat() == v


def add_days(iso_str: str, days: int) -> str:
    return (date.fromisoformat(iso_str) + timedelta(days=days)).isoformat()


def ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": data}


def err(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


class RefState:
    def __init__(self) -> None:
        self.suppliers: dict[str, dict[str, Any]] = {}
        self.dcs: dict[str, dict[str, Any]] = {}
        self.stores: dict[str, dict[str, Any]] = {}
        self.store_regions: dict[str, str] = {}
        self.credit_used: dict[tuple[str, str], int] = {}
        self.supplier_credit_limits: dict[tuple[str, str], int] = {}
        self.affinities: dict[str, list[str]] = {}
        self.skus: dict[str, dict[str, Any]] = {}
        self.vendor_packs: dict[tuple[str, str], dict[str, Any]] = {}
        self.order_multiples: dict[str, int] = {}
        self.supplier_moqs: dict[tuple[str, str], int] = {}
        self.movements: list[dict[str, Any]] = []
        self.movement_ids: set[str] = set()
        self.movement_meta: dict[str, dict[str, Any]] = {}
        self.mat_bal: dict[tuple[str, str], int] = {}
        self.frozen: set[tuple[str, str]] = set()
        self.pos: dict[str, dict[str, Any]] = {}
        self.po_order: list[str] = []
        self.po_meta: dict[str, dict[str, Any]] = {}
        self.po_shipments: dict[str, str] = {}
        self.spos: dict[str, dict[str, Any]] = {}
        self.grns: set[str] = set()
        self.wms_by_event: dict[str, dict[str, Any]] = {}
        self.wms_by_key: dict[str, dict[str, Any]] = {}
        self.wms_records: dict[str, tuple[str, str, str, str]] = {}
        self.rcp_by_event: dict[str, dict[str, Any]] = {}
        self.rcp_by_key: dict[str, dict[str, Any]] = {}
        self.rcp_records: dict[str, tuple[str, str, str, str]] = {}
        self.disc_receipts: set[str] = set()
        self.rmas: dict[str, dict[str, Any]] = {}
        self.transfers: dict[str, dict[str, Any]] = {}
        self.region_transfers: dict[str, dict[str, Any]] = {}
        self.batches: set[str] = set()
        self.allocation_policies: dict[str, str] = {"GLOBAL": "ALL_OR_NOTHING"}
        self.discontinued_skus: dict[str, str | None] = {}
        self.substitutions: dict[str, list[dict[str, Any]]] = {}
        self.store_lot_on_hand: dict[tuple[str, str], int] = {}
        self.allocs: dict[str, dict[str, Any]] = {}
        self.lots: dict[str, dict[str, Any]] = {}
        self.cycle_counts: set[str] = set()
        self.outbox: list[dict[str, Any]] = []
        self.acked_seq: int = 0
        self.clock: str | None = None
        self.vmi_configs: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.consumption: dict[tuple[str, str, str], int] = {}
        # Per-request context for T24 movement metadata
        self.ctx_op: str = ""
        self.ctx_cause_id: str = ""
        self.ctx_occurred_at: str | None = None
        self._seq = 0

    def next_mv(self) -> str:
        self._seq += 1
        return f"AUTO-MV-{self._seq}"

    def credit_limit_for(self, store_id: str, supplier_id: str) -> int:
        return self.supplier_credit_limits.get((store_id, supplier_id), self.stores[store_id]["credit_limit"])

    def credit_used_for(self, store_id: str, supplier_id: str) -> int:
        return self.credit_used.get((store_id, supplier_id), 0)

    def total_store_credit_used(self, store_id: str) -> int:
        return sum(v for (sid, _), v in self.credit_used.items() if sid == store_id)

    def charge_credit(self, store_id: str, supplier_id: str, amount: int) -> None:
        key = (store_id, supplier_id)
        self.credit_used[key] = self.credit_used.get(key, 0) + amount

    def refund_credit(self, store_id: str, supplier_id: str, amount: int) -> None:
        key = (store_id, supplier_id)
        self.credit_used[key] = max(0, self.credit_used.get(key, 0) - amount)

    def emit(
        self,
        event_type: str,
        entity_id: str,
        store_id: str | None,
        dc_id: str | None,
        sku_id: str | None,
        quantity_each: int,
        amount: int,
    ) -> dict[str, Any]:
        ev = {
            "seq": len(self.outbox) + 1,
            "event_type": event_type,
            "entity_id": entity_id,
            "store_id": store_id,
            "dc_id": dc_id,
            "sku_id": sku_id,
            "quantity_each": quantity_each,
            "amount": amount,
        }
        self.outbox.append(ev)
        return ev

    def pack_for(self, sku_id: object, supplier_id: object = None) -> tuple[int, int] | None:
        if not is_str(sku_id) or sku_id not in self.skus:
            return None
        sku = self.skus[str(sku_id)]
        if supplier_id is None:
            return sku["units_per_case"], sku["cases_per_pallet"]
        if not is_str(supplier_id):
            return None
        if supplier_id == sku["supplier_id"]:
            return sku["units_per_case"], sku["cases_per_pallet"]
        vp = self.vendor_packs.get((str(sku_id), str(supplier_id)))
        if vp is None:
            return None
        return vp["units_per_case"], vp["cases_per_pallet"]

    def convert(self, sku_id: object, qty: object, unit: object, supplier_id: object = None) -> int | None:
        pack = self.pack_for(sku_id, supplier_id)
        if pack is None:
            return None
        if unit not in UNITS or not is_int(qty) or int(qty) <= 0:  # type: ignore[arg-type]
            return None
        upc, cpp = pack
        q = int(qty)  # type: ignore[arg-type]
        if unit == "EACH":
            return q
        if unit == "CASE":
            return q * upc
        return q * cpp * upc

    def order_multiple(self, sku_id: str) -> int:
        return self.order_multiples.get(sku_id, 1)

    def resolve_as_of(self, raw_date: object, *, required: bool) -> str | None:
        if raw_date is not None:
            return str(raw_date) if is_iso_date(raw_date) else None
        if self.clock is not None:
            return self.clock
        return None if required else ""
