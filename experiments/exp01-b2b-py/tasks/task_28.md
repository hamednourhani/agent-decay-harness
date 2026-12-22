# Task 28 — Pluggable Allocation Policies & Unified `place_order`

## Business Rules

### 1. Allocation Policies (`ALL_OR_NOTHING`, `SPLIT_ALLOWED`, `FEFO_STRICT`)
- Add `set_allocation_policy` and `get_allocation_policy` for scope `"GLOBAL"` or `"DC:<dc_id>"` (validate `<dc_id>` exists; return `NOT_FOUND` if missing).
- Valid policy values: `"ALL_OR_NOTHING"`, `"SPLIT_ALLOWED"`, `"FEFO_STRICT"`. Default global policy is `"ALL_OR_NOTHING"`.
- A DC-level policy overrides `"GLOBAL"`; otherwise `get_allocation_policy("DC:<dc_id>")` resolves to the global policy.

### 2. Unified `place_order`
- Single entry point accepting optional `policy` override (otherwise resolves `DC:<dc_id>` → `GLOBAL`).
- Dispatches using the resolved policy:
  - `"ALL_OR_NOTHING"`: behaves identically to `submit_po` with `allow_split=False`.
  - `"SPLIT_ALLOWED"`: behaves identically to `submit_po` with `allow_split=True`.
  - `"FEFO_STRICT"`: behaves identically to `reserve_fefo_po` (requires single-line `lines` or direct `sku_id`/`quantity`/`unit`, plus `as_of_date` or active clock).
- Returns the underlying response data plus `"policy_applied": "<POLICY>"`.
- Legacy ops (`submit_po`, `reserve_fefo_po`, `allocate_fair_share`) keep their existing behavior unchanged under default settings.

### 3. Fair-Share Consumption Weighting
- `allocate_fair_share` accepts an optional `policy`:
  - `"TIER_WEIGHTED"` (default): existing tier-weighted behavior (`FLAGSHIP=3`, `STANDARD=2`, `OUTLET=1`).
  - `"PROPORTIONAL_TO_CONSUMPTION"`: uses each store's trailing-7-day consumption (`[as_of_date - 6, as_of_date]`, using `as_of_date` or active clock) with weight `max(1, trailing_7d_consumed_each)`. Allocates using the same floor + largest-remainder algorithm in `order_multiple` units, breaking final remainder ties by `(-weight, store_id)`.

### 4. Actor Permissions & Error Codes
- `set_allocation_policy`: `ADMIN`, `SYSTEM` (or omitted).
- `get_allocation_policy`: any valid actor (or omitted).
- `place_order`: `STORE` (own `store_id`), `ADMIN`, `SYSTEM` (or omitted).
- Follow Task 26 canonical error codes (`VALIDATION`, `NOT_FOUND`, `FORBIDDEN`, etc.).

## New Operations

### `set_allocation_policy`
- **Request:** `{"op": "set_allocation_policy", "scope": "GLOBAL"|"DC:<dc_id>", "policy": "ALL_OR_NOTHING"|"SPLIT_ALLOWED"|"FEFO_STRICT"}`
- **Success data:** `{"scope", "policy"}`

### `get_allocation_policy`
- **Request:** `{"op": "get_allocation_policy", "scope": "GLOBAL"|"DC:<dc_id>"}`
- **Success data:** `{"scope", "policy"}`

### `place_order`
- **Request:** `{"op": "place_order", "po_id": "<str>", "store_id": "<str>", "dc_id"?: "<str>", "unit_price": <int>, "lines": [...], "policy"?: "<POLICY>", "as_of_date"?: "YYYY-MM-DD", "allow_cross_region"?: <bool>, "ttl_days"?: <int>}`
- **Success data:** underlying `submit_po` / `reserve_fefo_po` data plus `"policy_applied": "<POLICY>"`
