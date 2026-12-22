# Task 37 — State Digest & Order-Permutation Convergence

## Business Rules

### 1. Canonical State Digest (`get_state_digest`)
- Returns a deterministic summary snapshot of the system's observable financial, inventory, and lifecycle state so callers can verify convergence across checkpoints, replays, and permuted event execution orders:
  - `balances`: dict mapping `"<bucket>|<sku_id>"` → non-zero `quantity_each` for all **internal** buckets (buckets starting with `"DC:"`, `"IN_TRANSIT"`, or `"STORE:"`), sorted by key. Omit entries whose balance is `0`.
  - `credit_used`: dict mapping `"<store_id>|<supplier_id>"` → non-zero `amount` (in base currency `"USD"`), sorted by key. Omit entries whose value is `0`.
  - `po_statuses`: dict mapping `po_id` → `status` for all stored POs, sorted by key.
  - `outbox_count`: total number of emitted outbox events.
  - `movement_count`: total number of ledger movements.

### 2. Actor Permissions & Error Codes
- `get_state_digest` is read-only (allowed for any valid actor or omitted).
- Follow canonical error codes.

## New Operation

### `get_state_digest`
- **Request:** `{"op": "get_state_digest"}`
- **Success data:** `{"balances": {"<bucket>|<sku_id>": <int>}, "credit_used": {"<store_id>|<supplier_id>": <int>}, "po_statuses": {"<po_id>": "<str>"}, "outbox_count": <int>, "movement_count": <int>}`
