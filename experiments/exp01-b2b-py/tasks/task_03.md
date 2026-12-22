# Task 03 — Store Replenishment PO Submission Engine

Implement synchronous store replenishment Purchase Order (PO) submission with cumulative credit checks and atomic single-DC reservation.

## Bucket Naming
- DC reserved stock: `f"DC:{dc_id}:RESERVED"`

## Required Operations

### 1. `submit_po`
- Request: `{"op": "submit_po", "po_id": str, "store_id": str, "dc_id": str, "unit_price": int, "lines": [{"sku_id": str, "quantity": int, "unit": str}, ...]}`
- Validation:
  - `po_id` must be a non-empty unique string.
  - `store_id` must reference a registered store; `dc_id` must reference a registered DC.
  - `unit_price` must be a strict Python `int` `>= 0`.
  - `lines` must be a non-empty list; each line must have a registered `sku_id`, strict `int` `quantity > 0`, and valid `unit` (`"EACH"`, `"CASE"`, `"PALLET"`).
  - Aggregate required `quantity_each` per `sku_id` across all lines (in case a SKU appears more than once).
  - **Credit check:** Let `total_each = sum(line_quantity_each)` and `total_cost = total_each * unit_price`. The store's cumulative `credit_used + total_cost` must be `<= credit_limit`.
  - **ATP check:** For every SKU in the PO, `DC:<dc_id>:AVAILABLE` must be `>=` total requested `quantity_each` for that SKU.
- **Atomicity:** If any line, credit check, or ATP check fails, reject the PO and make **zero** ledger movements, **zero** credit deductions, and do **not** store the PO.
- Effect on success:
  - Append one ledger movement per line (with unique `movement_id`) from `f"DC:{dc_id}:AVAILABLE"` to `f"DC:{dc_id}:RESERVED"`.
  - Increase store's `credit_used` by `total_cost`.
  - Store the PO with `status="RESERVED"`.
- Success `data`: `{"po_id": str, "store_id": str, "dc_id": str, "status": "RESERVED", "total_cost": int, "lines": [{"sku_id": str, "quantity_each": int}, ...]}`

### 2. `get_po`
- Request: `{"op": "get_po", "po_id": str}`
- Validation: `po_id` must exist.
- Success `data`: the stored PO dictionary matching `submit_po`'s `data` format.
