# Task 24 — As-Of Audit Query & Movement Lineage

Record business-time timestamps and causal references on every ledger movement (without altering `export_ledger`'s response shape) and expose point-in-time balance and lineage queries.

## Metadata Rules
- Every ledger movement internally records:
  - `occurred_at: str | None` — taken from an optional request `"occurred_at"` field (strict ISO date `"YYYY-MM-DD"`; reject invalid values), else the current business clock date when set, else `None`.
  - `cause_ref: {"op": str, "id": str}` — the operation name and primary entity identifier (e.g., `movement_id`, `po_id`, `spo_id`, `grn_id`, `rma_id`, `transfer_id`, `allocation_id`, `lot_id`, or `count_id`).
- `export_ledger` keeps its exact existing 5-key movement schema (`movement_id`, `from_bucket`, `to_bucket`, `sku_id`, `quantity_each`).

## Required Operations

### 1. `get_movement_meta`
- Request: `{"op": "get_movement_meta", "movement_id": str}`
- Business rules: `movement_id` must exist in the ledger.
- Success `data`: `{"movement_id": str, "from_bucket": str, "to_bucket": str, "sku_id": str, "quantity_each": int, "occurred_at": str | None, "cause_ref": {"op": str, "id": str}}`

### 2. `get_balance_as_of`
- Request: `{"op": "get_balance_as_of", "bucket": str, "sku_id": str, "as_of_date": "YYYY-MM-DD"}`
- Business rules:
  - `bucket` must be a non-empty string; `sku_id` must be registered; `as_of_date` must be a strict ISO date.
  - Replays all movements touching `(bucket, sku_id)` where `occurred_at is not None and occurred_at <= as_of_date` (business time, so backdated late events are included in earlier dates).
- Success `data`: `{"bucket": str, "sku_id": str, "as_of_date": str, "quantity_each": int}`

### 3. `trace_movement`
- Request: `{"op": "trace_movement", "movement_id": str}`
- Business rules:
  - `movement_id` must exist.
  - Returns all movements sharing the same `cause_ref.id` up to and including `movement_id`, in append order.
- Success `data`: `{"movement_id": str, "entity_id": str, "chain": [{"movement_id": str, "op": str, "from_bucket": str, "to_bucket": str, "quantity_each": int, "occurred_at": str | None}, ...]}`
