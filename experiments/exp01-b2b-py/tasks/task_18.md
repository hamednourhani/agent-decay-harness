# Task 18 — PO Cancellation, Amendment & Allocation Release

Add pre-dispatch cancellation, decrease-only PO amendments, and fair-share allocation release with full stock, lot, and credit restoration.

## Required Operations & Updates

### 1. `cancel_po`
- Request: `{"op": "cancel_po", "po_id": str, "reason": str}`
- Business rules:
  - `po_id` and `reason` must be non-empty strings; `po_id` must exist.
  - Allowed statuses: `"RESERVED"`, `"STAGED"`, `"BACKORDERED"`, `"SPLIT"`, `"PARTIALLY_CANCELLED"`. Reject `"DISPATCHED"`, `"CANCELLED"`, `"EXPIRED"`, `"DELIVERED"`, `"DELIVERED_WITH_DISCREPANCY"`, and `"RECEIPT_PENDING_DISPATCH"` (zero ledger/credit/state change).
  - Release semantics:
    - **`RESERVED`:** move each line from `f"DC:{dc_id}:RESERVED"` to `f"DC:{dc_id}:AVAILABLE"`, restore any lot allocations (`reserved_each -> available_each`), refund `po.total_cost` from store `credit_used` (floored at `0`), and set `status="CANCELLED"`.
    - **`STAGED`:** move each line from `f"DC:{dc_id}:OUTBOUND_STAGING"` to `f"DC:{dc_id}:AVAILABLE"`, refund `po.total_cost` from store `credit_used` (floored at `0`), and set `status="CANCELLED"`.
    - **`BACKORDERED`:** no stock movement or credit refund; set `status="CANCELLED"`.
    - **`SPLIT` / `PARTIALLY_CANCELLED` root:** cascade-cancel all non-cancelled child POs atomically (reject the entire cancel if any child cannot be cancelled, e.g., already `"DISPATCHED"`), set root `status="CANCELLED"`, and return total released stock and refunded credit across cancelled children.
  - When cancelling a child PO of a `"SPLIT"` or `"PARTIALLY_CANCELLED"` root: set the root status to `"CANCELLED"` if all its children are now `"CANCELLED"`, otherwise `"PARTIALLY_CANCELLED"`.
  - Reject duplicate cancellation with zero side effects.
- Success `data`: `{"po_id": str, "status": "CANCELLED", "released_each": int, "refunded_credit": int}`

### 2. `amend_po`
- Request: `{"op": "amend_po", "po_id": str, "lines": [{"sku_id": str, "quantity": int, "unit": str}, ...]}`
- Business rules:
  - Decrease-only amendment allowed on a `"RESERVED"` non-FEFO leaf PO (reject split roots, FEFO lot-allocated POs, and any other status).
  - `lines` must be a non-empty list with valid registered SKUs, strict `int` `quantity > 0`, and valid `unit` (optional `supplier_id` allowed per line). Aggregate per SKU across lines.
  - Reject atomically if any new SKU is introduced, if any existing SKU increases quantity, if any resulting SKU quantity violates `order_multiple_each`, if total amended quantity is zero, or if the amendment makes zero net reduction. (Omitting a SKU entirely reduces it to `0`, releasing all reserved stock for that SKU, as long as at least one SKU remains with `quantity_each > 0`.)
  - On success: move each decreased SKU's delta from `f"DC:{dc_id}:RESERVED"` to `f"DC:{dc_id}:AVAILABLE"`, refund `delta_each * po.unit_price` from store `credit_used`, and update PO `lines` (in existing SKU order, dropping zero-quantity SKUs) and `total_cost`.
- Success `data`: `{"po_id": str, "status": "RESERVED", "released_each": int, "refunded_credit": int, "total_cost": int, "lines": [{"sku_id": str, "quantity_each": int}, ...]}`

### 3. `release_allocation`
- Request: `{"op": "release_allocation", "allocation_id": str}`
- Business rules:
  - `allocation_id` must reference an existing active `allocate_fair_share` allocation (reject unknown or already released/expired allocations).
  - Moves each store's `allocated_each > 0` from `f"DC:{dc_id}:RESERVED"` to `f"DC:{dc_id}:AVAILABLE"` and marks the allocation `"RELEASED"`.
- Success `data`: `{"allocation_id": str, "dc_id": str, "sku_id": str, "released_each": int, "status": "RELEASED"}`

### 4. Dispatch Interaction
- `ingest_wms_dispatch` rejects any new event targeting a `"CANCELLED"` PO.
- Replaying a previously succeeded dispatch `event_id` or `idempotency_key` continues to return the cached original success response with zero additional ledger effects.
