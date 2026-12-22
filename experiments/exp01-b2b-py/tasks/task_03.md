# Task 03 — Store Replenishment PO Submission Engine

Implement synchronous store replenishment Purchase Order (PO) submission with cumulative credit checks and atomic single-DC reservation.

## Bucket Naming
- DC reserved stock: `f"DC:{dc_id}:RESERVED"`

## Required Operations

### 1. `submit_po`
- Request: `{"op": "submit_po", "po_id": str, "store_id": str, "dc_id": str, "unit_price": int, "lines": [{"sku_id": str, "quantity": int, "unit": str}, ...]}`
- Business rules:
  - `po_id` must be a non-empty unique string; `store_id` and `dc_id` must be registered; `unit_price` must be a strict `int >= 0`.
  - `lines` must be a non-empty list; each line must specify a registered `sku_id`, strict `int` `quantity > 0`, and valid `unit` (`"EACH"`, `"CASE"`, `"PALLET"`). Repeated SKUs are aggregated into a single line quantity per `sku_id` (preserving first-seen order).
  - **Credit invariant:** `credit_used + sum(quantity_each) * unit_price <= credit_limit`.
  - **Availability invariant:** `DC:<dc_id>:AVAILABLE >= quantity_each` for every aggregated SKU.
  - **Atomicity:** Any failed validation, credit check, or availability check rejects the entire PO with zero ledger, credit, or PO state changes.
  - On success: move each aggregated SKU's `quantity_each` from `f"DC:{dc_id}:AVAILABLE"` to `f"DC:{dc_id}:RESERVED"` (unique `movement_id` per line), increase store `credit_used` by `total_cost`, and store the PO with `status="RESERVED"`.
- Success `data`: `{"po_id": str, "store_id": str, "dc_id": str, "status": "RESERVED", "total_cost": int, "lines": [{"sku_id": str, "quantity_each": int}, ...]}`

### 2. `get_po`
- Request: `{"op": "get_po", "po_id": str}`
- Business rules: `po_id` must exist.
- Success `data`: stored PO dictionary matching `submit_po`'s `data` format.
