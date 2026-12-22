# Task 10 — Priority Fair-Share Allocation

Implement deterministic tier-based fair-share rationing when multiple stores compete for limited stock of a SKU at a DC.

## Tier Weights
- `"FLAGSHIP"`: `3`
- `"STANDARD"`: `2`
- `"OUTLET"`: `1`

## Required Operations

### 1. `allocate_fair_share`
- Request: `{"op": "allocate_fair_share", "allocation_id": str, "dc_id": str, "sku_id": str, "requests": [{"store_id": str, "quantity": int, "unit": str}, ...]}`
- Business rules:
  - `allocation_id` must be a non-empty unique string; `dc_id` and `sku_id` must be registered; `(dc_id, sku_id)` must not be frozen.
  - `requests` must be a non-empty list with unique registered `store_id`s, strict `int` `quantity > 0`, and valid `unit`.
  - **Allocation contract (integral `Each` only):**
    - When total requested `<=` available `DC:<dc_id>:AVAILABLE`, grant every store its full request.
    - When scarce, allocate iteratively in whole `Each` proportional to tier weights across currently unsatisfied stores (taking the integer floor `(remaining_pool * weight) // active_weight_sum`, capped at each store's remaining need) until no unsatisfied store receives a whole weighted unit.
    - Distribute any leftover single `Each` one at a time to unsatisfied stores ordered by `(-tier_weight, store_id)` until the pool is exhausted or all requests are filled.
  - On success: for each store with `allocated_each > 0` (in input order), move `allocated_each` from `f"DC:{dc_id}:AVAILABLE"` to `f"DC:{dc_id}:RESERVED"`.
- Success `data`: `{"allocation_id": str, "dc_id": str, "sku_id": str, "total_allocated_each": int, "allocations": [{"store_id": str, "tier": str, "requested_each": int, "allocated_each": int}, ...]}` (preserving input order).
