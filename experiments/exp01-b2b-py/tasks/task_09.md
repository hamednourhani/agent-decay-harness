# Task 09 — Inter-DC Stock Transfers

Implement stock rebalancing transfers between two distinct regional DCs using an explicit `IN_TRANSIT_INTER_DC` bucket.

## Bucket Naming
- Inter-DC transit bucket: `"IN_TRANSIT_INTER_DC"`

## Required Operations

### 1. `initiate_dc_transfer`
- Request: `{"op": "initiate_dc_transfer", "transfer_id": str, "from_dc_id": str, "to_dc_id": str, "sku_id": str, "quantity": int, "unit": str}`
- Validation:
  - `transfer_id` must be a non-empty unique string.
  - `from_dc_id` and `to_dc_id` must be registered and distinct (`from_dc_id != to_dc_id`).
  - `sku_id` must be registered; `quantity` must be strict `int > 0`; `unit` must be valid.
  - Neither `(from_dc_id, sku_id)` nor `(to_dc_id, sku_id)` may be frozen.
  - `DC:<from_dc_id>:AVAILABLE` must have sufficient stock for `quantity_each`.
- Effect:
  - Append a ledger movement from `f"DC:{from_dc_id}:AVAILABLE"` to `"IN_TRANSIT_INTER_DC"` for `quantity_each`.
  - Store transfer with `status="IN_TRANSIT"`.
- Success `data`: `{"transfer_id": str, "from_dc_id": str, "to_dc_id": str, "sku_id": str, "quantity_each": int, "status": "IN_TRANSIT"}`

### 2. `complete_dc_transfer`
- Request: `{"op": "complete_dc_transfer", "transfer_id": str}`
- Validation:
  - `transfer_id` must exist and have `status == "IN_TRANSIT"` (reject duplicate completion).
  - `(to_dc_id, sku_id)` must not be frozen.
- Effect:
  - Append a ledger movement from `"IN_TRANSIT_INTER_DC"` to `f"DC:{to_dc_id}:AVAILABLE"` for `quantity_each`.
  - Transition transfer `status` to `"COMPLETED"`.
- Success `data`: updated transfer dictionary (`status="COMPLETED"`).

### 3. `get_transfer`
- Request: `{"op": "get_transfer", "transfer_id": str}`
- Validation: `transfer_id` must exist.
- Success `data`: the stored transfer dictionary.
