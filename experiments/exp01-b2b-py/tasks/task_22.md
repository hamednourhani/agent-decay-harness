# Task 22 — Event Outbox & Settlement Accruals

Add an append-only, gap-free event outbox across state- and money-changing transitions and a read-side settlement summary per store.

## Outbox Rules
- Every successful transition below appends one event with sequential `seq` (`1, 2, 3, ...`, strictly gap-free):
  - `{"seq": int, "event_type": str, "entity_id": str, "store_id": str | None, "dc_id": str | None, "sku_id": str | None, "quantity_each": int, "amount": int}`
- Event types and triggers:
  - `PO_RESERVED`: `submit_po` (immediate reserved qty & cost; `-A` child on split), `reserve_fefo_po`, `vmi_replenish`
  - `PO_STAGED`: `receive_cross_dock` (staged qty & cost)
  - `PO_CANCELLED`: `cancel_po` on each leaf PO actually cancelled (released qty & refunded credit)
  - `PO_AMENDED`: `amend_po` (released qty & refunded credit)
  - `PO_EXPIRED`: `advance_clock` expiring a PO (released qty & refunded credit)
  - `PO_DISPATCHED`: `ingest_wms_dispatch` (dispatched qty & PO `total_cost`)
  - `GOODS_RECEIVED`: `ingest_store_receipt` when status becomes `DELIVERED` (received qty & PO `total_cost`)
  - `DISCREPANCY_RECORDED`: `record_store_discrepancy_receipt` (loss qty = `damaged + short`; `amount = loss * unit_price`)
  - `RMA_CREATED`: `create_rma` (quantity & `total_credit`)
  - `RMA_DISPOSED`: `dispose_rma` (quantity & `total_credit`)
  - `SPO_RECEIVED`: `receive_supplier_goods` (received qty & `amount=0`)
- Failed calls and duplicate/replayed idempotent requests emit **zero** events.

## Required Operations

### 1. `get_outbox`
- Request: `{"op": "get_outbox", "after_seq"?: int, "limit"?: int}`
- Business rules: `after_seq` defaults to `0` (strict `int >= 0`); `limit` defaults to `100` (strict `int >= 1`). Returns events with `seq > after_seq` in ascending order, capped at `limit`.
- Success `data`: `{"events": [...], "last_seq": int, "acked_seq": int}`

### 2. `ack_outbox`
- Request: `{"op": "ack_outbox", "seq": int, "actor"?: {...}}`
- Business rules: Requires `ADMIN` or `SYSTEM` actor. `seq` must be a strict `int` satisfying `acked_seq <= seq <= last_seq`.
- Success `data`: `{"acked_seq": int}`

### 3. `get_settlement`
- Request: `{"op": "get_settlement", "store_id": str}`
- Business rules:
  - `store_id` must be registered.
  - Derived from outbox events for `store_id`:
    - `dispatched_cost = sum(amount for PO_DISPATCHED)`
    - `rma_credits = sum(amount for RMA_DISPOSED)`
    - `discrepancy_credits = sum(amount for DISCREPANCY_RECORDED)`
    - `net_payable = dispatched_cost - rma_credits - discrepancy_credits`
- Success `data`: `{"store_id": str, "dispatched_cost": int, "rma_credits": int, "discrepancy_credits": int, "net_payable": int}`
