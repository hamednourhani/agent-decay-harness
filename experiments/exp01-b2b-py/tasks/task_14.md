# Task 14 — Store Receipt Discrepancies & Reverse Logistics (RMA)

Handle damaged/short store receipts with strict conservation of units, plus store-to-DC-to-vendor RMA returns that update both inventory and store credit.

## Bucket Naming
- Unsellable loss bucket: `"LOSS:UNSELLABLE"`
- DC quarantine bucket: `f"DC:{dc_id}:QUARANTINE"`
- Vendor credit bucket: `f"VENDOR_CREDIT:{supplier_id}"`

## Required Operations

### 1. `record_store_discrepancy_receipt`
- Request: `{"op": "record_store_discrepancy_receipt", "receipt_id": str, "po_id": str, "sku_id": str, "good_each": int, "damaged_each": int}`
- Business rules:
  - `receipt_id` must be a non-empty unique string.
  - `po_id` must exist with `status == "DISPATCHED"`, and contain a line matching `sku_id` (let its total quantity be `shipped_each`).
  - `good_each` and `damaged_each` must be strict `int >= 0` with `good_each + damaged_each <= shipped_each`.
  - Let `short_each = shipped_each - good_each - damaged_each` and `loss_each = damaged_each + short_each`.
  - Ledger movements (append a movement **only** when its quantity is `> 0`):
    - If `good_each > 0`: `"IN_TRANSIT"` -> `f"STORE:{po.store_id}:ON_HAND"` for `good_each`.
    - If `loss_each > 0`: `"IN_TRANSIT"` -> `"LOSS:UNSELLABLE"` for `loss_each`.
  - Set PO `status` to `"DELIVERED_WITH_DISCREPANCY"` if `loss_each > 0`, else `"DELIVERED"`.
- Success `data`: `{"receipt_id": str, "po_id": str, "store_id": str, "sku_id": str, "shipped_each": int, "good_each": int, "damaged_each": int, "short_each": int, "status": str}`

### 2. `create_rma`
- Request: `{"op": "create_rma", "rma_id": str, "store_id": str, "dc_id": str, "sku_id": str, "quantity": int, "unit": str, "unit_credit": int, "reason": str}`
- Business rules:
  - `rma_id` must be a non-empty unique string; `store_id`, `dc_id`, and `sku_id` must be registered; `reason` must be a non-empty string.
  - `quantity` must be a strict `int > 0`, `unit` valid, `unit_credit` strict `int >= 0`.
  - Store must hold sufficient `f"STORE:{store_id}:ON_HAND"` stock for `quantity_each`.
  - Move `quantity_each` from `f"STORE:{store_id}:ON_HAND"` to `f"DC:{dc_id}:QUARANTINE"`.
  - Record `total_credit = quantity_each * unit_credit` and `status = "IN_QUARANTINE"`.
- Success `data`: `{"rma_id": str, "store_id": str, "dc_id": str, "sku_id": str, "quantity_each": int, "total_credit": int, "reason": str, "status": "IN_QUARANTINE"}`

### 3. `dispose_rma`
- Request: `{"op": "dispose_rma", "rma_id": str, "disposition": str}` (`"RESTOCK"` or `"RETURN_TO_VENDOR"`)
- Business rules:
  - `rma_id` must exist with `status == "IN_QUARANTINE"` (reject duplicate disposal).
  - If `"RESTOCK"`: `(dc_id, sku_id)` must not be frozen; move `f"DC:{dc_id}:QUARANTINE"` -> `f"DC:{dc_id}:AVAILABLE"` for `quantity_each`; set `status = "RESTOCKED"`.
  - If `"RETURN_TO_VENDOR"`: move `f"DC:{dc_id}:QUARANTINE"` -> `f"VENDOR_CREDIT:{sku.supplier_id}"` for `quantity_each`; set `status = "RETURNED_TO_VENDOR"`.
  - Reverse store credit used: `store_credit_used = max(0, store_credit_used - total_credit)`.
- Success `data`: updated RMA dictionary plus `"store_credit_used": int`.
