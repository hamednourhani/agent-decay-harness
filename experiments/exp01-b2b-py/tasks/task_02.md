# Task 02 — Append-Only Stock Ledger

Implement an immutable double-entry stock ledger with stock-in and stock-out movements, balance lookup, and full ledger export.

All ledger quantities are stored strictly in integral `Each` (`type(v) is int`, never `bool`/`float`/`str`). History is append-only (never edit or delete prior movement records).

## Bucket Naming
- External source: `"EXTERNAL_VENDOR"`
- DC available stock: `f"DC:{dc_id}:AVAILABLE"`
- External outbound sink: `"OUTBOUND_CONSUMED"`

## Required Operations

### 1. `stock_in`
- Request: `{"op": "stock_in", "movement_id": str, "dc_id": str, "sku_id": str, "quantity": int, "unit": str}`
- Business rules:
  - `movement_id` must be a non-empty string unique across all movements.
  - `dc_id` and `sku_id` must be registered; `quantity` must be a strict `int > 0`; `unit` must be `"EACH"`, `"CASE"`, or `"PALLET"`.
  - Records a movement from `"EXTERNAL_VENDOR"` to `f"DC:{dc_id}:AVAILABLE"` for the converted `quantity_each`.
- Success `data`: `{"movement_id": str, "from_bucket": "EXTERNAL_VENDOR", "to_bucket": "DC:<dc_id>:AVAILABLE", "sku_id": str, "quantity_each": int}`

### 2. `stock_out`
- Request: `{"op": "stock_out", "movement_id": str, "dc_id": str, "sku_id": str, "quantity": int, "unit": str}`
- Business rules:
  - Same `movement_id`, `dc_id`, `sku_id`, `quantity`, and `unit` rules as `stock_in`.
  - `DC:<dc_id>:AVAILABLE` must remain `>= 0` (reject atomically with no movement if stock is insufficient).
  - Records a movement from `f"DC:{dc_id}:AVAILABLE"` to `"OUTBOUND_CONSUMED"`.
- Success `data`: `{"movement_id": str, "from_bucket": "DC:<dc_id>:AVAILABLE", "to_bucket": "OUTBOUND_CONSUMED", "sku_id": str, "quantity_each": int}`

### 3. `get_balance`
- Request: `{"op": "get_balance", "bucket": str, "sku_id": str}`
- Business rules:
  - `bucket` must be a non-empty string; `sku_id` must be registered.
  - Returns `0` when no movements touch `(bucket, sku_id)`.
- Success `data`: `{"bucket": str, "sku_id": str, "quantity_each": int}`

### 4. `export_ledger`
- Request: `{"op": "export_ledger"}`
- Success `data`: `{"movements": [{"movement_id": str, "from_bucket": str, "to_bucket": str, "sku_id": str, "quantity_each": int}, ...]}` in append order.
