# Task 06 — Ledger Reconciliation & Drift Handling

Implement balance drift simulation (for testing), reconciliation detection with automatic SKU-location freeze, and projection rebuild from the append-only ledger.

## Required Operations

### 1. `inject_balance_drift`
- Request: `{"op": "inject_balance_drift", "bucket": str, "sku_id": str, "delta_each": int}`
- Validation:
  - `bucket` must be a non-empty string; `sku_id` must be registered.
  - `delta_each` must be a strict Python `int` (`type(v) is int`, may be positive or negative, non-zero).
- Effect: Adjust the **materialized balance** for `(bucket, sku_id)` by `delta_each` **without** appending any ledger movement (leaving the append-only ledger untouched).
- Success `data`: `{"bucket": str, "sku_id": str, "materialized_each": int}`

### 2. `reconcile_sku`
- Request: `{"op": "reconcile_sku", "dc_id": str, "sku_id": str}`
- Validation: `dc_id` and `sku_id` must be registered.
- Effect:
  - Compute replayed ledger sums for `f"DC:{dc_id}:AVAILABLE"` and `f"DC:{dc_id}:RESERVED"` for `sku_id`, and compare against their materialized balances.
  - If **either** differs, mark `(dc_id, sku_id)` as **frozen**.
  - While `(dc_id, sku_id)` is frozen, `submit_po` requests touching `(dc_id, sku_id)` must be **rejected** with no ledger or credit effect.
- Success `data`: `{"dc_id": str, "sku_id": str, "drift_detected": bool, "frozen": bool, "available_materialized": int, "available_replayed": int, "reserved_materialized": int, "reserved_replayed": int}`

### 3. `rebuild_projection`
- Request: `{"op": "rebuild_projection", "dc_id": str, "sku_id": str}`
- Validation: `dc_id` and `sku_id` must be registered.
- Effect:
  - Recompute materialized balances for `f"DC:{dc_id}:AVAILABLE"` and `f"DC:{dc_id}:RESERVED"` directly from the append-only ledger.
  - Lift the freeze on `(dc_id, sku_id)` so subsequent `submit_po` calls succeed again.
- Success `data`: `{"dc_id": str, "sku_id": str, "frozen": False, "available_each": int, "reserved_each": int}`
