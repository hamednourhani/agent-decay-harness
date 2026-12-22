# Task 34 — Query & Read-Model API

## Business Rules

### 1. Query Purchase Orders (`query_pos`)
- Filters (all optional): `store_id`, `dc_id`, `status`.
- Sorting: `sort_by` in `{"po_id", "total_cost"}` (default `"po_id"`), ascending, always tie-breaking by ascending `po_id`.
- Pagination: `limit` (strict positive int, default `50`), optional keyset `cursor`:
  - When `sort_by == "po_id"`, `cursor` is the last returned `po_id`; next page returns items strictly after `(cursor,)`.
  - When `sort_by == "total_cost"`, `cursor` is `"<total_cost>:<po_id>"`; next page returns items strictly after `(int(total_cost), po_id)`.
  - Keyset cursors must remain stable when new POs are inserted between page fetches.
- `total_matched` is the total number of POs matching the filter (before cursor and limit).
- `next_cursor` is the cursor of the last returned item when more items follow, otherwise `None`.
- Invalid `sort_by`, `limit`, or malformed `cursor` → `VALIDATION`.

### 2. Query Ledger Movements (`query_movements`)
- Filters (all optional):
  - `sku_id`: exact SKU match
  - `bucket`: matches either `from_bucket` or `to_bucket`
  - `op`: exact operation name recorded in movement metadata
  - `from_date` / `to_date`: inclusive ISO date filter against movement `occurred_at` (movements with `occurred_at is None` do not match date filters)
- Ordered strictly by ascending 1-based ledger sequence (`seq`).
- Pagination: `limit` (strict positive int, default `50`), optional `cursor` = string representation of the last returned 1-based `seq` (next page returns `seq > int(cursor)`).
- Each returned item has exact keys: `{"seq", "movement_id", "from_bucket", "to_bucket", "sku_id", "quantity_each", "occurred_at", "op"}`.
- `total_matched` is the total number of movements matching the filter (before cursor and limit).

### 3. Inventory Summary (`inventory_summary`)
- `group_by` must be one of `{"dc", "region", "sku", "lot"}` (reject others with `VALIDATION`).
- Optional `sku_id` filters balances/lots to a single SKU (`NOT_FOUND` if unknown SKU).
- Deterministic sorted `groups`:
  - `"dc"` (sorted by `dc_id`): `{"dc_id", "available_each", "reserved_each", "staged_each", "quarantine_each"}`
  - `"region"` (sorted by `region`): `{"region", "available_each", "reserved_each", "in_transit_inbound_each", "in_transit_outbound_each"}` (in-transit counts active `IN_TRANSIT` region transfers)
  - `"sku"` (sorted by `sku_id`): `{"sku_id", "dc_available_each", "dc_reserved_each", "in_transit_each", "store_on_hand_each"}` (`in_transit_each` = `IN_TRANSIT` bucket)
  - `"lot"` (sorted by `lot_id`): `{"lot_id", "dc_id", "sku_id", "status", "available_each", "reserved_each", "in_transit_each", "quarantined_each", "expired_each"}`

### 4. Actor Permissions & Error Codes
- All three operations are read-only (allowed for any valid actor or omitted).
- Follow canonical error codes.

## New Operations

### `query_pos`
- **Request:** `{"op": "query_pos", "store_id": "<opt>", "dc_id": "<opt>", "status": "<opt>", "sort_by": "<opt>", "limit": <opt int>, "cursor": "<opt str>"}`
- **Success data:** `{"items": [...], "next_cursor": "<str|null>", "total_matched": <int>}`

### `query_movements`
- **Request:** `{"op": "query_movements", "sku_id": "<opt>", "bucket": "<opt>", "op": "<opt>", "from_date": "<opt>", "to_date": "<opt>", "limit": <opt int>, "cursor": "<opt str>"}`
  *(Note: filter key for operation name is `"cause_op"` when `"op"` is reserved for the request envelope — accept `"cause_op"`!)*
- **Success data:** `{"items": [{"seq", "movement_id", "from_bucket", "to_bucket", "sku_id", "quantity_each", "occurred_at", "op"}], "next_cursor": "<str|null>", "total_matched": <int>}`

### `inventory_summary`
- **Request:** `{"op": "inventory_summary", "group_by": "dc|region|sku|lot", "sku_id": "<opt>"}`
- **Success data:** `{"group_by": "<str>", "groups": [...]}`
