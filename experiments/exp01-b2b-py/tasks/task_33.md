# Task 33 — Automated Replenishment Planning

## Business Rules

### 1. Replenishment Policy (`set_replenishment_policy`)
- Configure `(dc_id, sku_id)` replenishment parameters: `min_each`, `max_each`, `safety_stock_each`.
- Validate `dc_id` and `sku_id` exist (`NOT_FOUND`); all quantities are strict ints with `0 <= min_each <= max_each` and `safety_stock_each >= 0` (`VALIDATION`).
- Overwrites any existing policy for `(dc_id, sku_id)`.

### 2. Supplier Lead Time (`set_supplier_lead_time`)
- Configure contracted lead time in days for `(supplier_id, sku_id)`.
- Validate `supplier_id` and `sku_id` exist (`NOT_FOUND`); `lead_time_days` strict int `> 0` (`VALIDATION`).

### 3. Replenishment Run (`run_replenishment`)
- `run_replenishment(dc_id, as_of_date?)` requires `as_of_date` (ISO date) or an active business clock (reject missing/invalid date with `VALIDATION`, unknown `dc_id` with `NOT_FOUND`).
- Process all configured policies for `dc_id` in **ascending `sku_id` order**:
  - Skip SKUs that are **discontinued** or currently **frozen** at `dc_id` (do not create an SPO and do not increment `skipped_count`).
  - Compute net inventory position:
    `position_each = available + open_spo_remaining + inbound_transfer + staged - backordered`
    where:
    - `available` = `DC:<dc_id>:AVAILABLE`
    - `open_spo_remaining` = sum of `(ordered_each - received_each)` for SPOs at `(dc_id, sku_id)` with status in `{"CREATED", "ACKNOWLEDGED", "PARTIALLY_RECEIVED"}`
    - `inbound_transfer` = sum of `quantity_each` for inter-DC transfers and region transfers with `to_dc_id == dc_id`, `sku_id`, and `status == "IN_TRANSIT"`
    - `staged` = `DC:<dc_id>:OUTBOUND_STAGING`
    - `backordered` = sum of `quantity_each` for `BACKORDERED` POs at `dc_id` containing `sku_id`
  - If `position_each < min_each + safety_stock_each`:
    - `needed = (max_each + safety_stock_each) - position_each`
    - Eligible suppliers: the SKU's primary supplier plus any supplier with a registered vendor pack for `sku_id`.
    - Rank eligible suppliers deterministically by:
      `(lead_time_days or 999999, usd_price_list_price or 999999999, supplier_id)`
    - Select the top-ranked supplier. Let `upc` be that supplier's `units_per_case` and `moq` be that `(sku_id, supplier_id)` MOQ (default `1`).
    - Round `needed` up to a whole supplier case and enforce MOQ:
      `order_each = max(moq, ceil(needed / upc) * upc)`
    - Deterministic SPO ID: `REPL-<dc_id>-<sku_id>-<as_of_date>`.
    - **Idempotency:** If that `spo_id` already exists, skip creation and increment `skipped_count`. Otherwise create the supplier PO (`status: "CREATED"`, `received_each: 0`) and append `{"spo_id", "sku_id", "supplier_id", "ordered_each", "position_each"}` to `created_spos`.

### 4. Actor Permissions & Error Codes
- `set_replenishment_policy`, `set_supplier_lead_time`, `run_replenishment`: `ADMIN`, `SYSTEM` (or omitted).
- Follow canonical error codes.

## New Operations

### `set_replenishment_policy`
- **Request:** `{"op": "set_replenishment_policy", "dc_id": "<str>", "sku_id": "<str>", "min_each": <int>, "max_each": <int>, "safety_stock_each": <int>}`
- **Success data:** `{"dc_id", "sku_id", "min_each", "max_each", "safety_stock_each"}`

### `set_supplier_lead_time`
- **Request:** `{"op": "set_supplier_lead_time", "supplier_id": "<str>", "sku_id": "<str>", "lead_time_days": <int>}`
- **Success data:** `{"supplier_id", "sku_id", "lead_time_days"}`

### `run_replenishment`
- **Request:** `{"op": "run_replenishment", "dc_id": "<str>", "as_of_date": "YYYY-MM-DD (optional)"}`
- **Success data:** `{"dc_id", "as_of_date", "created_spos": [{"spo_id", "sku_id", "supplier_id", "ordered_each", "position_each"}], "skipped_count": <int>}`
