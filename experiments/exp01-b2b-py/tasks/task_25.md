# Task 25 — Regional Partitioning & Inter-Region Transfers

## Business Rules
- Each DC already has a `region` string from registration. Add optional store region assignment via `set_store_region`. Stores without an assigned region remain unrestricted for backward compatibility with earlier behavior.
- **Regional routing:** When a store has a region assigned and `dc_id` is omitted on `submit_po`, only consider DCs in the store's region unless `allow_cross_region: true` is passed (reject non-bool `allow_cross_region`).
- **Regional DC restriction:** When a store has a region assigned and an explicit `dc_id` is passed on `submit_po` or `reserve_fefo_po` in a different region, reject unless `allow_cross_region: true`.
- **Fair-share restriction:** On `allocate_fair_share`, if `allow_cross_region` is not `true`, reject if any requested store has an assigned region different from the target DC's region (atomic rejection — no partial allocations).
- **Same-region transfer guard:** `initiate_dc_transfer` must reject transfers between DCs in different regions (`from_dc.region != to_dc.region`).
- **Inter-region transfers (two-phase):**
  - `initiate_region_transfer` moves stock from `DC:<from_dc_id>:AVAILABLE` to `IN_TRANSIT_REGION:<from_dc_id>:<to_dc_id>`. Rejects if `from_dc` and `to_dc` are in the **same** region, if `transfer_id` already exists, if stock is insufficient, or if either `(from_dc_id, sku_id)` or `(to_dc_id, sku_id)` is frozen.
  - `complete_region_transfer` moves stock from `IN_TRANSIT_REGION:<from_dc_id>:<to_dc_id>` to `DC:<to_dc_id>:AVAILABLE`. Rejects if transfer is missing, not `IN_TRANSIT`, or if `(to_dc_id, sku_id)` is frozen.
- **Region summary:** `get_region_summary` aggregates across all DCs belonging to the requested `region`:
  - `dc_available_each`: sum of `DC:<dc_id>:AVAILABLE`
  - `dc_reserved_each`: sum of `DC:<dc_id>:RESERVED`
  - `in_transit_outbound_each`: sum of `quantity_each` for `IN_TRANSIT` region transfers whose `from_dc` is in `region`
  - `in_transit_inbound_each`: sum of `quantity_each` for `IN_TRANSIT` region transfers whose `to_dc` is in `region`
- **Actor permissions:**
  - `set_store_region`: `ADMIN`, `SYSTEM` (or omitted).
  - `initiate_region_transfer`, `complete_region_transfer`: `WMS`, `ADMIN`, `SYSTEM` (or omitted).
  - `get_region_summary`: any valid actor (or omitted).

## New Operations

### `set_store_region`
- **Request:** `{"op": "set_store_region", "store_id": "<str>", "region": "<str>"}`
- **Success data:** `{"store_id", "region"}`

### `initiate_region_transfer`
- **Request:** `{"op": "initiate_region_transfer", "transfer_id": "<str>", "from_dc_id": "<str>", "to_dc_id": "<str>", "sku_id": "<str>", "quantity": <int>, "unit": "EACH"|"CASE"|"PALLET"}`
- **Success data:** `{"transfer_id", "from_dc_id", "to_dc_id", "from_region", "to_region", "sku_id", "quantity_each", "status": "IN_TRANSIT"}`

### `complete_region_transfer`
- **Request:** `{"op": "complete_region_transfer", "transfer_id": "<str>"}`
- **Success data:** `{"transfer_id", "from_dc_id", "to_dc_id", "from_region", "to_region", "sku_id", "quantity_each", "status": "COMPLETED"}`

### `get_region_summary`
- **Request:** `{"op": "get_region_summary", "region": "<str>", "sku_id": "<str>"}`
- **Success data:** `{"region", "sku_id", "dc_available_each", "dc_reserved_each", "in_transit_outbound_each", "in_transit_inbound_each"}`
