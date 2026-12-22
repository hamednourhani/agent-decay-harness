# Task 31 — Multi-Currency Price Lists & FX Rates

## Business Rules

### 1. Base Currency & Store Currency
- The system base currency for credit limits, credit usage, PO `total_cost`, refunds, and settlement is **`"USD"`**.
- Every store defaults to currency `"USD"` unless changed via `set_store_currency(store_id, currency)`.
- Currency codes must be non-empty uppercase strings (reject empty or non-string values with `VALIDATION`; unknown `store_id` with `NOT_FOUND`).

### 2. FX Rates (`set_fx_rate`)
- `set_fx_rate(from_currency, to_currency, rate_ppm, effective_date)` registers an exchange rate using **parts per million** (strict positive integer: `1_000_000` means `1.0`).
- Conversion uses strict integer floor division:
  `base_amount = (original_amount * rate_ppm) // 1_000_000`
- Effective rate lookup for a request:
  - Date `d` = request `occurred_at` if present, else current business clock if set.
  - When `d` is available, select the latest registered rate for `(from_currency, to_currency)` with `effective_date <= d` (if multiple rates share that date, the most recently registered one wins).
  - When no date is available, select the most recently registered rate for `(from_currency, to_currency)`.
  - If `from_currency == to_currency`, the rate is `1_000_000`.
  - If a non-USD store places an order and no effective `(store_currency, "USD")` rate exists, reject atomically with `NOT_FOUND`.

### 3. Price Lists (`register_price_list`)
- `register_price_list(sku_id, supplier_id, currency, unit_price)` sets the unit price (strict integer `>= 0`) for `(sku_id, supplier_id, currency)` (overwrites if already registered).
- Validate `sku_id` and `supplier_id` exist (`NOT_FOUND`), `currency` non-empty string (`VALIDATION`), `unit_price` strict int `>= 0` (`VALIDATION`).

### 4. Order Pricing & FX-Locked Refunds
- On `submit_po`, `reserve_fefo_po`, and `place_order`, `unit_price` is now **optional**:
  - If explicitly supplied, the explicit `unit_price` wins (in the store's currency).
  - If omitted, look up the price list for `(sku_id, supplier_id, store_currency)` (for `submit_po`, per line using the line's `supplier_id` or the SKU's primary supplier). If any required price is missing, reject atomically with `NOT_FOUND`.
- Convert the original-currency total cost to `"USD"` using the effective FX rate at order time:
  - Store `currency`, `original_total_cost`, `base_currency: "USD"`, `base_total_cost`, and `fx_rate_ppm` with the PO (exposed via `get_po_pricing`).
  - `po["total_cost"]`, supplier credit charges, outbox `amount`, and settlement accruals use `base_total_cost` (`"USD"`).
- **FX-locked refunds:** Later FX rate changes never alter refunds for existing POs.
  - Full cancellation / TTL expiry / recall backorder refunds the exact original `base_total_cost` charged to each supplier bucket.
  - `amend_po` computes the reduced `new_base_cost = (new_original_cost * locked_fx_rate_ppm) // 1_000_000` and refunds `old_base_cost - new_base_cost` (exact zero-residual on full reduction).

### 5. Actor Permissions & Error Codes
- `set_store_currency`, `set_fx_rate`, `register_price_list`: `ADMIN`, `SYSTEM` (or omitted).
- `get_po_pricing`: any valid actor (or omitted).
- Follow canonical error codes (`VALIDATION`, `NOT_FOUND`, `FORBIDDEN`, etc.).

## New Operations

### `set_store_currency`
- **Request:** `{"op": "set_store_currency", "store_id": "<str>", "currency": "<str>"}`
- **Success data:** `{"store_id", "currency"}`

### `set_fx_rate`
- **Request:** `{"op": "set_fx_rate", "from_currency": "<str>", "to_currency": "<str>", "rate_ppm": <int>, "effective_date": "YYYY-MM-DD"}`
- **Success data:** `{"from_currency", "to_currency", "rate_ppm", "effective_date"}`

### `register_price_list`
- **Request:** `{"op": "register_price_list", "sku_id": "<str>", "supplier_id": "<str>", "currency": "<str>", "unit_price": <int>}`
- **Success data:** `{"sku_id", "supplier_id", "currency", "unit_price"}`

### `get_po_pricing`
- **Request:** `{"op": "get_po_pricing", "po_id": "<str>"}`
- **Success data:** `{"po_id", "currency", "original_total_cost", "base_currency", "base_total_cost", "fx_rate_ppm"}`
