# Task 10 — Priority Fair-Share Allocation

Implement deterministic tier-based fair-share rationing when multiple stores compete for limited stock of a SKU at a DC.

## Tier Weights
- `"FLAGSHIP"`: `3`
- `"STANDARD"`: `2`
- `"OUTLET"`: `1`

## Required Operations

### 1. `allocate_fair_share`
- Request: `{"op": "allocate_fair_share", "allocation_id": str, "dc_id": str, "sku_id": str, "requests": [{"store_id": str, "quantity": int, "unit": str}, ...]}`
- Validation:
  - `allocation_id` must be a non-empty unique string.
  - `dc_id` and `sku_id` must be registered; `(dc_id, sku_id)` must not be frozen.
  - `requests` must be a non-empty list with unique registered `store_id`s, strict `int` `quantity > 0`, and valid `unit`.
- **Deterministic Fair-Share Algorithm (integral `Each` only):**
  - Convert each request to `requested_each`. Let `avail = DC:<dc_id>:AVAILABLE`.
  - If `sum(requested_each) <= avail`: every store receives its full `requested_each`.
  - Otherwise (scarce pool):
    1. Initialize `alloc[store_id] = 0` and `remaining_pool = avail`.
    2. **Weighted iterative water-filling (integer floor):** While `remaining_pool > 0`:
       - Let `active` be stores with `alloc[s] < requested_each[s]`. If empty, stop.
       - Let `weight_sum = sum(weight[tier(s)] for s in active)`.
       - Compute `base_add[s] = min(requested_each[s] - alloc[s], (remaining_pool * weight[tier(s)]) // weight_sum)` for each `s in active`.
       - If `sum(base_add.values()) == 0`, break to remainder step.
       - Add `base_add[s]` to `alloc[s]` and subtract `sum(base_add.values())` from `remaining_pool`.
    3. **Deterministic remainder distribution (1 `Each` at a time):**
       - While `remaining_pool > 0`:
         - Find `active` stores with `alloc[s] < requested_each[s]`. If empty, stop.
         - Sort `active` by `(-weight[tier(s)], store_id)` (highest tier weight first, then lexicographical `store_id`).
         - Give `+1` to the first store(s) in that order until `remaining_pool == 0` (looping again if needed while respecting `requested_each[s]`).
- Effect:
  - For each store with `allocated_each > 0` (in input order), append a ledger movement from `f"DC:{dc_id}:AVAILABLE"` to `f"DC:{dc_id}:RESERVED"` for `allocated_each`.
- Success `data`: `{"allocation_id": str, "dc_id": str, "sku_id": str, "total_allocated_each": int, "allocations": [{"store_id": str, "tier": str, "requested_each": int, "allocated_each": int}, ...]}` (preserving input order).
