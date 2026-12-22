# Task 20 — Actor Permissions & Vendor-Managed Inventory

Add cross-cutting actor permission enforcement across all mutating operations and Vendor-Managed Inventory (VMI) replenishment capped by trailing 7-day store consumption.

## 1. Cross-Cutting Actor Authorization
Every mutating operation accepts an optional `"actor"` field:
- Format: `{"type": "STORE" | "SUPPLIER" | "WMS" | "ADMIN" | "SYSTEM", "id": str}` (where `id` is a non-empty string).
- When `"actor"` is omitted or `None`, it defaults to `SYSTEM` (preserving full backward compatibility).
- Invalid actor shape or unknown actor `type` is rejected atomically.
- Authorization is checked **before** any state, credit, or ledger mutation:
  - **`SYSTEM` / `ADMIN`:** permitted on all mutating operations.
  - **`STORE`:** permitted only on `submit_po`, `reserve_fefo_po`, `cancel_po`, `amend_po`, `ingest_store_receipt`, `create_rma`, and `report_store_consumption`, **only** when `actor.id` matches the target `store_id` (or the target PO's `store_id`).
  - **`SUPPLIER`:** permitted only on `create_supplier_po`, `acknowledge_supplier_po`, `receive_supplier_goods`, `receive_cross_dock`, and `vmi_replenish`, **only** when `actor.id` matches the request's or SPO's `supplier_id`.
  - **`WMS`:** permitted only on `ingest_wms_dispatch`, `ingest_store_receipt`, `stock_in`, `stock_out`, `receive_lot`, `quarantine_expired_lots`, `initiate_dc_transfer`, and `complete_dc_transfer`.
  - All other mutating operations (`register_*`, `register_vendor_pack`, `set_sku_order_rules`, `set_store_dc_affinity`, `allocate_fair_share`, `release_allocation`, `inject_balance_drift`, `reconcile_sku`, `rebuild_projection`, `dispose_rma`, `set_clock`, `advance_clock`, `set_vmi_config`, `record_store_discrepancy_receipt`) require `ADMIN` or `SYSTEM`.
- Unauthorized calls fail with `ok: False` and zero ledger, credit, or state side effects.

## 2. Vendor-Managed Inventory (VMI) Operations

### `set_vmi_config`
- Request: `{"op": "set_vmi_config", "supplier_id": str, "store_id": str, "sku_id": str, "dc_id": str, "cover_days": int, "unit_price": int, "actor"?: {...}}`
- Business rules: `supplier_id` must be valid for `sku_id` (default supplier or registered vendor pack); `store_id` and `dc_id` must be registered; `cover_days` strict `int >= 1`; `unit_price` strict `int >= 0`. Replaces any prior config for `(supplier_id, store_id, sku_id)`.
- Success `data`: `{"supplier_id": str, "store_id": str, "sku_id": str, "dc_id": str, "cover_days": int, "unit_price": int}`

### `report_store_consumption`
- Request: `{"op": "report_store_consumption", "store_id": str, "sku_id": str, "consumed_each": int, "day": "YYYY-MM-DD", "actor"?: {...}}`
- Business rules: `store_id` and `sku_id` must be registered; `consumed_each` strict `int > 0`; `day` strict ISO date. Accumulates consumption per `(store_id, sku_id, day)`.
- Success `data`: `{"store_id": str, "sku_id": str, "day": str, "total_consumed_day_each": int}`

### `vmi_replenish`
- Request: `{"op": "vmi_replenish", "po_id": str, "supplier_id": str, "store_id": str, "sku_id": str, "quantity": int, "unit": str, "as_of_date"?: "YYYY-MM-DD", "actor"?: {...}}`
- Business rules:
  - Requires existing VMI config for `(supplier_id, store_id, sku_id)`. `po_id` must be non-empty and unique.
  - `as_of_date` defaults to the business clock when omitted (reject if both unset).
  - `quantity_each` is converted using `supplier_id`'s pack configuration.
  - `trailing_7d_each` is the sum of `report_store_consumption` for `(store_id, sku_id)` across `[as_of_date - 6 days, as_of_date]` inclusive.
  - `max_replenish_each = (trailing_7d_each * cover_days) // 7`.
  - Reject atomically if `quantity_each > max_replenish_each`, if `quantity_each` is not a multiple of `order_multiple_each`, if `(dc_id, sku_id)` is frozen, if `DC:<dc_id>:AVAILABLE < quantity_each`, or if store credit `credit_used + quantity_each * unit_price > credit_limit`.
  - On success: reserve `quantity_each` from `f"DC:{dc_id}:AVAILABLE"` to `f"DC:{dc_id}:RESERVED"`, charge store `credit_used += total_cost`, and store PO `po_id` with `status="RESERVED"` (usable with `get_po`, `ingest_wms_dispatch`, `cancel_po`).
- Success `data`: `{"po_id": str, "supplier_id": str, "store_id": str, "dc_id": str, "sku_id": str, "quantity_each": int, "total_cost": int, "max_replenish_each": int, "status": "RESERVED"}`
