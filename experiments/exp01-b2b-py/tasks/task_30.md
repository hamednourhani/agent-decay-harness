# Task 30 — End-to-End Lot Identity & `recall_lot`

## Business Rules

### 1. Lot Identity Tracking End-to-End
Track every lot received via `receive_lot` across its full lifecycle:
- **DC Available (`available_each`)** → **DC Reserved (`reserved_each`)** when reserved by `reserve_fefo_po`
- **In-Transit (`in_transit_each`)** when `ingest_wms_dispatch` dispatches a FEFO PO
- **Store On-Hand (`store_on_hand_each`, broken down per store)** when `ingest_store_receipt` delivers a FEFO PO
- **Quarantined (`quarantined_each`)** when recalled via `recall_lot`
- **Expired (`expired_each`)** when quarantined via `quarantine_expired_lots`

Each lot has `"status": "ACTIVE"` initially (changed to `"RECALLED"` by `recall_lot`). Recalled lots must never be allocated by `reserve_fefo_po` or shown as available in `get_atp`.

### 2. Lot Trace (`get_lot_trace`)
- Returns current location breakdown for any lot (conserving total received quantity):
  - `lot_id`, `dc_id`, `sku_id`, `expiry_date`, `status`
  - `available_each`, `reserved_each`, `in_transit_each`, `store_on_hand_each`, `quarantined_each`, `expired_each`
  - `store_breakdown`: sorted list of `{"store_id", "quantity_each"}` for stores with `quantity_each > 0`

### 3. Lot Recall (`recall_lot`)
- `recall_lot(lot_id, reason)` marks `lot_id` as `"RECALLED"` (reject missing `lot_id` with `NOT_FOUND`, already-recalled with `INVALID_STATE`, empty `reason` with `VALIDATION`):
  1. **DC Available:** Move any `available_each > 0` from `DC:<dc_id>:AVAILABLE` to `DC:<dc_id>:QUARANTINE`.
  2. **Undispatched Reserved FEFO POs:** For each `RESERVED` FEFO PO holding recalled `lot_id` quantity `q`:
     - Move `q` from `DC:<dc_id>:RESERVED` to `DC:<dc_id>:QUARANTINE` (recalled lot's `reserved_each -= q`, `quarantined_each += q`).
     - Attempt to re-pick `q` from other eligible `ACTIVE` (non-recalled, non-expired against active clock or earliest expiry) lots of the same `(dc_id, sku_id)`.
       - **If enough eligible stock exists:** reserve from those lots (`DC:<dc_id>:AVAILABLE` → `DC:<dc_id>:RESERVED`), update the PO's `lot_allocations`, PO stays `RESERVED`, add `po_id` to `repicked_pos`.
       - **If insufficient:** release any remaining non-recalled lot allocations on that PO back to `AVAILABLE`, refund the PO's supplier credit, set PO status to `BACKORDERED` (`total_cost = 0`), and add `po_id` to `backordered_pos`.
  3. **Store On-Hand:** For each store holding `sq > 0` of `lot_id` (sorted by `store_id`):
     - Move `sq` from `STORE:<store_id>:ON_HAND` to `DC:<dc_id>:QUARANTINE`.
     - Decrement store lot balance and increment `quarantined_each += sq`.
     - Auto-create a recall RMA record with ID `RCL-<lot_id>-<store_id>` (`status: "IN_QUARANTINE"`, `total_credit: 0`, `reason`), and include its ID in `recall_rmas`.
  4. **In-Transit:** Record current `in_transit_each` in `in_transit_flagged_each` (remains in `IN_TRANSIT` until store receipt).
  5. **Outbox:** Emit `"LOT_RECALLED"` with `entity_id=lot_id`, `dc_id`, `sku_id`, `quantity_each=total_quarantined_now`, `amount=0`.

### 4. Actor Permissions & Error Codes
- `recall_lot`: `ADMIN`, `SYSTEM` (or omitted).
- `get_lot_trace`: any valid actor (or omitted).
- Follow Task 26 canonical error codes.

## New Operations

### `get_lot_trace`
- **Request:** `{"op": "get_lot_trace", "lot_id": "<str>"}`
- **Success data:** `{"lot_id", "dc_id", "sku_id", "expiry_date", "status", "available_each", "reserved_each", "in_transit_each", "store_on_hand_each", "quarantined_each", "expired_each", "store_breakdown"}`

### `recall_lot`
- **Request:** `{"op": "recall_lot", "lot_id": "<str>", "reason": "<str>"}`
- **Success data:** `{"lot_id", "status": "RECALLED", "quarantined_available_each", "quarantined_reserved_each", "quarantined_store_each", "in_transit_flagged_each", "repicked_pos", "backordered_pos", "recall_rmas"}`
