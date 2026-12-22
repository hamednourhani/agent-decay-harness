# Task 21 — Per-Supplier Store Credit Policy Change

Store credit limits are now enforced **independently per `(store_id, supplier_id)`** instead of as a single global pool per store.

## Credit Policy Rules
- For any `(store_id, supplier_id)`, the default credit limit equals the store's registered `credit_limit` until explicitly overridden with `set_supplier_credit`.
- A line's supplier is `line.supplier_id` when provided, otherwise the SKU's default registered `supplier_id`.
- Multi-line POs sum cost separately per supplier and check every touched supplier's headroom atomically before charging any bucket. (For `allow_split=True`, check the full requested cost per supplier; charge only the immediately reserved portion per supplier.)
- All reservation paths (`submit_po`, `reserve_fefo_po`, `receive_cross_dock`, `vmi_replenish`) charge the matching `(store_id, supplier_id)` credit bucket.
- All refund paths (`cancel_po`, `amend_po`, clock-driven expiry, and `dispose_rma`) refund the exact `(store_id, supplier_id)` bucket(s) originally charged (floored at `0`).
- `dispose_rma`'s `store_credit_used` field reports the sum of `credit_used` across all suppliers for that store.

## Required Operations

### 1. `set_supplier_credit`
- Request: `{"op": "set_supplier_credit", "store_id": str, "supplier_id": str, "credit_limit": int, "actor"?: {...}}`
- Business rules:
  - Requires `ADMIN` or `SYSTEM` actor.
  - `store_id` and `supplier_id` must be registered; `credit_limit` must be a strict `int >= 0`.
  - Overrides the credit limit for `(store_id, supplier_id)` without altering other suppliers' limits or existing `credit_used`.
- Success `data`: `{"store_id": str, "supplier_id": str, "credit_limit": int}`

### 2. `get_supplier_credit`
- Request: `{"op": "get_supplier_credit", "store_id": str, "supplier_id": str}`
- Business rules:
  - `store_id` and `supplier_id` must be registered.
  - Returns the effective limit (override if set, else store default), current `credit_used`, and `available_credit = credit_limit - credit_used`.
- Success `data`: `{"store_id": str, "supplier_id": str, "credit_limit": int, "credit_used": int, "available_credit": int}`
