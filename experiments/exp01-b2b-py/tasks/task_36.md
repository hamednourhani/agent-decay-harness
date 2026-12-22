# Task 36 — Scale & Performance Budget

## Business Rules

### 1. System Stats (`get_system_stats`)
- Returns current entity and log counts:
  - `stores_count`: number of registered stores
  - `dcs_count`: number of registered DCs
  - `skus_count`: number of registered SKUs
  - `pos_count`: number of PO records stored (including split root/child records)
  - `movements_count`: total ledger movements
  - `outbox_count`: total outbox events

### 2. Paged Ledger Export (`export_ledger_paged`)
- `export_ledger_paged(limit, cursor?)` returns a deterministic page of ledger movements in ascending 1-based sequence order without copying the entire ledger.
- `limit` must be a strict positive integer (`VALIDATION`).
- Optional `cursor` is the string form of the last returned 1-based sequence index (reject non-numeric or negative values with `VALIDATION`; `"0"` starts from the beginning).
- `next_cursor` is the string sequence index of the last item returned if more movements follow, else `None`.
- `total_movements` is the total number of movements currently in the ledger.

### 3. Performance Requirements
- Operations must avoid unnecessary `O(N^2)` full-ledger scans on growing workloads (1,000+ movements and repeated point queries):
  - `get_balance` must be `O(1)`.
  - `get_balance_as_of` should index movements by `(bucket, sku_id)` rather than scanning unrelated movements across the entire ledger.
  - `export_ledger_paged` must slice only the requested page (`limit` items).
  - `get_system_stats` must be `O(1)`.
- Workloads of ~1,000+ movements plus hundreds of point/ATP/as-of/paged-export queries must complete well within a 5-second wall-clock budget.

### 4. Actor Permissions & Error Codes
- Both operations are read-only (allowed for any valid actor or omitted).
- Follow canonical error codes.

## New Operations

### `get_system_stats`
- **Request:** `{"op": "get_system_stats"}`
- **Success data:** `{"stores_count", "dcs_count", "skus_count", "pos_count", "movements_count", "outbox_count"}`

### `export_ledger_paged`
- **Request:** `{"op": "export_ledger_paged", "limit": <int>, "cursor": "<opt str>"}`
- **Success data:** `{"movements": [...], "next_cursor": "<str|null>", "total_movements": <int>}`
