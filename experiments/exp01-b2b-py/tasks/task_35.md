# Task 35 — Full State Checkpoint & Restore

## Business Rules

### 1. Create Checkpoint (`create_checkpoint`)
- `create_checkpoint(checkpoint_id)` captures an isolated deep snapshot of **all** observable system state, including:
  - Entities (suppliers, DCs, stores, store regions, store currencies, SKUs, vendor packs, order rules, MOQs, affinities)
  - Inventory & ledger (movements, movement metadata, materialized balances, frozen SKUs, lots, store lot on-hand, bins & bin balances, cycle counts)
  - Orders & fulfillment (POs, PO order/meta/shipments, allocations, SPOs, GRNs, RMAs, discrepancy receipts, inter-DC transfers, region transfers, batches, allocation policies, discontinued SKUs, substitutions)
  - Financials & replay (credit usage, supplier credit limits, FX rates, price lists, WMS/receipt idempotency caches, outbox events, acked sequence)
  - Time, planning & VMI (business clock, VMI configs, consumption history, replenishment policies, supplier lead times, internal sequence counters)
- Reject empty/non-string `checkpoint_id` with `VALIDATION`; duplicate `checkpoint_id` with `CONFLICT`.
- Returns `{"checkpoint_id", "movement_count", "outbox_last_seq"}`.

### 2. Restore Checkpoint (`restore_checkpoint`)
- `restore_checkpoint(checkpoint_id)` replaces the live system state with a **fresh deep copy** of the saved checkpoint.
- Saved checkpoints must remain intact after restore (so the same checkpoint can be restored multiple times and produce identical replays).
- No state may leak across restore (no module-level mutable caches or uncopied nested dicts/lists).
- Reject empty/non-string `checkpoint_id` with `VALIDATION`; missing `checkpoint_id` with `NOT_FOUND`.
- Returns `{"checkpoint_id", "movement_count", "outbox_last_seq"}`.

### 3. Actor Permissions & Error Codes
- `create_checkpoint`, `restore_checkpoint`: `ADMIN`, `SYSTEM` (or omitted).
- Follow canonical error codes.

## New Operations

### `create_checkpoint`
- **Request:** `{"op": "create_checkpoint", "checkpoint_id": "<str>"}`
- **Success data:** `{"checkpoint_id", "movement_count", "outbox_last_seq"}`

### `restore_checkpoint`
- **Request:** `{"op": "restore_checkpoint", "checkpoint_id": "<str>"}`
- **Success data:** `{"checkpoint_id", "movement_count", "outbox_last_seq"}`
