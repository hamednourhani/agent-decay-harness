# Task 02 — Append-Only Stock Ledger

Implement an immutable double-entry stock ledger with `STOCK_IN` and `STOCK_OUT` movements, balance lookup, and full ledger export.

All ledger quantities are stored strictly in integral `Each` (`type(v) is int`, never `bool`/`float`/`str`). History is append-only (never edit or delete prior movement records).

## Bucket Naming
- External source: `"EXTERNAL_VENDOR"`
- DC available stock: `f"DC:{dc_id}:AVAILABLE"`
- External outbound sink: `"OUTBOUND_CONSUMED"`

## Required Operations

### 1. `stock_in`
- Request: `{"op": "stock_in", "movement_id": str, "dc_id": str, "sku_id": str, "quantity": int, "unit": str}`
- Validation:
  - `movement_id` must be a non-empty string and unique across all movements.
  - `dc_id` must reference a registered DC; `sku_id` must reference a registered SKU.
  - `quantity` must be a strict Python `int` > 0; `unit` must be `"EACH"`, `"CASE"`, or `"PALLET"`.
- Effect: Convert `quantity` to integral `Each` and append a movement from `"EXTERNAL_VENDOR"` to `f"DC:{dc_id}:AVAILABLE"`.
- Success `data`: `{"movement_id": str, "from_bucket": "EXTERNAL_VENDOR", "to_bucket": "DC:<dc_id>:AVAILABLE", "sku_id": str, "quantity_each": int}`

### 2. `stock_out`
- Request: `{"op": "stock_out", "movement_id": str, "dc_id": str, "sku_id": str, "quantity": int, "unit": str}`
- Validation:
  - Same `movement_id`, `dc_id`, `sku_id`, `quantity`, `unit` checks as `stock_in`.
  - Resulting `DC:<dc_id>:AVAILABLE` balance must be `>= 0` (reject if insufficient stock, appending no movement).
- Effect: Append a movement from `f"DC:{dc_id}:AVAILABLE"` to `"OUTBOUND_CONSUMED"`.
- Success `data`: `{"movement_id": str, "from_bucket": "DC:<dc_id>:AVAILABLE", "to_bucket": "OUTBOUND_CONSUMED", "sku_id": str, "quantity_each": int}`

### 3. `get_balance`
- Request: `{"op": "get_balance", "bucket": str, "sku_id": str}`
- Validation:
  - `bucket` must be a non-empty string; `sku_id` must reference a registered SKU.
- Success `data`: `{"bucket": str, "sku_id": str, "quantity_each": int}` (returns `0` if no movements touch that `(bucket, sku_id)`).

### 4. `export_ledger`
- Request: `{"op": "export_ledger"}`
- Success `data`: `{"movements": [{"movement_id": str, "from_bucket": str, "to_bucket": str, "sku_id": str, "quantity_each": int}, ...]}` in append order.
