# Task 26 — Idempotency Conflict Detection & Canonical Error Codes

## Business Rules

### 1. Idempotency Hardening (`ingest_wms_dispatch`, `ingest_store_receipt`)
- Replaying an `event_id` or `idempotency_key` with the **exact same payload** (`po_id` and `shipment_id`) remains idempotent and returns the original success response with no new ledger movements or outbox events.
- Replaying an already-seen `event_id` or `idempotency_key` with a **different** `po_id` or `shipment_id` must be rejected with error code `IDEMPOTENCY_CONFLICT` and zero state change.
- Mixing an `event_id` from one earlier event with an `idempotency_key` from a **different** earlier event (or a seen `event_id` with a brand-new `idempotency_key`, or vice versa) must be rejected with error code `IDEMPOTENCY_CONFLICT` and zero state change.

### 2. Canonical Error Code Set
Standardize error codes across all operations so every rejection returns one of these 9 canonical codes:
- `VALIDATION` — malformed request, unknown `op`, missing/wrong-type fields, non-strict int, negative/non-positive invalid amounts, invalid enum/unit/date, order-multiple/MOQ/whole-case violation, wrong supplier pack, VMI cap exceeded, dc/sku/shipment mismatch, invalid batch
- `NOT_FOUND` — referenced entity does not exist (`supplier_id`, `dc_id`, `store_id`, `sku_id`, `po_id`, `spo_id`, `transfer_id`, `allocation_id`, `rma_id`, `movement_id`, missing VMI config)
- `CONFLICT` — duplicate ID for a new record (`supplier_id`, `dc_id`, `store_id`, `sku_id`, vendor pack, `po_id`, `spo_id`, `grn_id`, `movement_id`, `transfer_id`, `allocation_id`, `rma_id`, `lot_id`, `receipt_id`, `count_id`)
- `INSUFFICIENT_STOCK` — insufficient available DC/store stock or eligible FEFO lots
- `INSUFFICIENT_CREDIT` — store-supplier credit limit exceeded
- `FROZEN` — `(dc_id, sku_id)` is frozen due to un-reconciled projection drift
- `FORBIDDEN` — actor permission matrix rejection
- `INVALID_STATE` — entity exists but cannot perform the requested transition in its current state (wrong status, over-receipt exceeding ordered quantity, non-cancellable/non-amendable/non-dispatchable PO, inactive allocation, non-quarantined RMA, same-region vs. cross-region transfer mismatch)
- `IDEMPOTENCY_CONFLICT` — conflicting replay of `event_id` or `idempotency_key` on `ingest_wms_dispatch` or `ingest_store_receipt`
