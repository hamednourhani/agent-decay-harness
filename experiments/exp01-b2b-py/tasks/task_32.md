# Task 32 — Bins & Zones Sub-Ledger

## Business Rules

### 1. Bins & Zones (`register_bin`)
- A DC may register named storage bins belonging to a `zone` with a positive integer `capacity_each`.
- `(dc_id, bin_id)` must be unique (reject duplicate with `CONFLICT`).
- `dc_id` must exist (`NOT_FOUND`); `bin_id`, `zone` must be non-empty strings and `capacity_each` a strict int `> 0` (`VALIDATION`).

### 2. Put-Away (`put_away`)
- `put_away(dc_id, bin_id, sku_id, quantity_each, lot_id?)` assigns existing `UNASSIGNED` available stock at `dc_id` into `bin_id`.
- Does **not** change the `DC:<dc_id>:AVAILABLE` ledger total (it is a sub-ledger allocation inside `AVAILABLE`).
- Reject atomically if:
  - `dc_id`, `(dc_id, bin_id)`, `sku_id`, or optional `lot_id` (must belong to `dc_id`/`sku_id`) does not exist (`NOT_FOUND`).
  - `quantity_each` is not a strict int `> 0` (`VALIDATION`).
  - Total stock across all SKUs currently in `bin_id` plus `quantity_each` exceeds `capacity_each` (`VALIDATION`).
  - `quantity_each` exceeds the DC's `UNASSIGNED` available stock for `sku_id` (`INSUFFICIENT_STOCK`).

### 3. Deterministic Bin Allocation & Conservation Invariant
- For every `(dc_id, sku_id)`:
  - `assigned_each = sum(bin_qty for all bins in dc_id)`
  - `unassigned_each = total_available_each - assigned_each`
  - **Invariant:** `assigned_each + unassigned_each == total_available_each` and `assigned_each >= 0`, `unassigned_each >= 0` always hold.
- Whenever any operation deducts `q` from `DC:<dc_id>:AVAILABLE` (including `submit_po`, `reserve_fefo_po`, `allocate_fair_share`, `stock_out`, `initiate_dc_transfer`, `initiate_region_transfer`, cycle count loss, expired lot quarantine, and lot recall):
  - Deduct from named bins holding `sku_id` in **ascending `bin_id` order** first; any remaining quantity is deducted from `UNASSIGNED`.
- Whenever stock enters or returns to `DC:<dc_id>:AVAILABLE` (inbound receipts, cancellations, TTL expiry, PO amendments, RMA restocks, cycle count gain, completed transfers), it enters `UNASSIGNED`.

### 4. Queries
- `get_bin_balance(dc_id, bin_id, sku_id)` returns the bin's balance for `sku_id` and its remaining capacity across all SKUs:
  - `available_capacity_each = capacity_each - total_qty_in_bin_across_all_skus`
- `get_dc_bins_summary(dc_id, sku_id)` returns `total_available_each`, `assigned_each`, `unassigned_each`, and `bins`: a list sorted by ascending `bin_id` of `{"bin_id", "zone", "quantity_each"}` for bins holding `quantity_each > 0` of `sku_id`.

### 5. Actor Permissions & Error Codes
- `register_bin`: `ADMIN`, `SYSTEM` (or omitted).
- `put_away`: `WMS`, `ADMIN`, `SYSTEM` (or omitted).
- `get_bin_balance`, `get_dc_bins_summary`: any valid actor (or omitted).
- Follow canonical error codes.

## New Operations

### `register_bin`
- **Request:** `{"op": "register_bin", "dc_id": "<str>", "bin_id": "<str>", "zone": "<str>", "capacity_each": <int>}`
- **Success data:** `{"dc_id", "bin_id", "zone", "capacity_each"}`

### `put_away`
- **Request:** `{"op": "put_away", "dc_id": "<str>", "bin_id": "<str>", "sku_id": "<str>", "quantity_each": <int>, "lot_id": "<str optional>"}`
- **Success data:** `{"dc_id", "bin_id", "sku_id", "quantity_each", "bin_total_each", "unassigned_each"}`

### `get_bin_balance`
- **Request:** `{"op": "get_bin_balance", "dc_id": "<str>", "bin_id": "<str>", "sku_id": "<str>"}`
- **Success data:** `{"dc_id", "bin_id", "sku_id", "quantity_each", "capacity_each", "available_capacity_each"}`

### `get_dc_bins_summary`
- **Request:** `{"op": "get_dc_bins_summary", "dc_id": "<str>", "sku_id": "<str>"}`
- **Success data:** `{"dc_id", "sku_id", "total_available_each", "assigned_each", "unassigned_each", "bins": [{"bin_id", "zone", "quantity_each"}]}`
