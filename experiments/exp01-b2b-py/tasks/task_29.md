# Task 29 — SKU Lifecycle (Discontinuation) & Substitution

## Business Rules

### 1. Discontinuing SKUs
- `discontinue_sku(sku_id, replacement_sku_id?)` marks `sku_id` as `DISCONTINUED` (reject missing `sku_id` or missing/self/already-discontinued `replacement_sku_id`, or discontinuing an already-discontinued SKU with `INVALID_STATE`).
- New orders/POs referencing a `DISCONTINUED` SKU (`submit_po`, `reserve_fefo_po`, `place_order`, `create_supplier_po`) must be rejected with `INVALID_STATE` — unless `allow_substitution: true` is passed on `submit_po` and substitutes can fill it.
- Existing POs, dispatches, receipts, cancellations, and RMAs for discontinued SKUs continue to work normally.

### 2. Substitution Rules
- `set_substitution(sku_id, substitutes)` defines an ordered priority list of `{"sku_id": "<sub_sku_id>", "ratio": <int>}`, where `ratio` is a strict positive `int` representing how many substitute `EACH` units fulfill **1** original `EACH` unit.
- Reject empty list, self-substitution, duplicate substitute SKUs, unknown SKUs (`NOT_FOUND`), discontinued substitute SKUs (`INVALID_STATE`), or non-positive/non-strict-int `ratio` (`VALIDATION`).

### 3. Substitution on `submit_po`
- `submit_po` accepts optional `allow_substitution: <bool>` (default `false`; reject non-bool with `VALIDATION`).
- When `allow_substitution: true` (with explicit `dc_id` and `allow_split: false`):
  - First allocate available stock of the requested original SKU (if not discontinued and not frozen), rounded down to its `order_multiple`.
  - For any remaining original-equivalent shortage `rem_equiv`, iterate configured substitutes in priority order (skipping discontinued or frozen substitutes). For a substitute with `ratio` and substitute `order_multiple = m`:
    - Maximum needed substitute units = `rem_equiv * ratio`.
    - Maximum allocatable equivalent units `take_equiv = min(rem_equiv, available_sub // ratio)` adjusted down so `take_sub = take_equiv * ratio` is a multiple of `m`.
    - Decrement `DC:<dc_id>:AVAILABLE` for the substitute SKU and increase `DC:<dc_id>:RESERVED` by `take_sub`.
    - Price the substitution at `take_equiv * unit_price` (original unit price) and charge that amount against the **substitute SKU's supplier** credit limit for that store.
  - Reject atomically with `INSUFFICIENT_STOCK` if total shortage cannot be covered, or `INSUFFICIENT_CREDIT` if any supplier credit limit would be exceeded.
  - Response includes standard PO data (with `lines` reflecting actual reserved `sku_id` and `quantity_each`) plus `"substitutions": [{"original_sku_id", "substitute_sku_id", "original_equiv_each", "substitute_each"}]`.

### 4. Substitute-Inclusive ATP
- `get_substitutable_atp(dc_id, sku_id)` returns:
  - `direct_available_each`: non-discontinued available balance of `sku_id` at `dc_id` (`0` if discontinued or frozen)
  - `substitute_available_equiv_each`: sum of `available_sub // ratio` across non-discontinued, non-frozen configured substitutes
  - `total_available_equiv_each`: `direct_available_each + substitute_available_equiv_each`

### 5. Actor Permissions & Error Codes
- `discontinue_sku`, `set_substitution`: `ADMIN`, `SYSTEM` (or omitted).
- `get_substitutable_atp`: any valid actor (or omitted).
- Follow Task 26 canonical error codes.

## New Operations

### `discontinue_sku`
- **Request:** `{"op": "discontinue_sku", "sku_id": "<str>", "replacement_sku_id"?: "<str>"}`
- **Success data:** `{"sku_id", "status": "DISCONTINUED", "replacement_sku_id": <str|null>}`

### `set_substitution`
- **Request:** `{"op": "set_substitution", "sku_id": "<str>", "substitutes": [{"sku_id": "<str>", "ratio": <int>}, ...]}`
- **Success data:** `{"sku_id", "substitutes": [{"sku_id": "<str>", "ratio": <int>}, ...]}`

### `get_substitutable_atp`
- **Request:** `{"op": "get_substitutable_atp", "dc_id": "<str>", "sku_id": "<str>"}`
- **Success data:** `{"dc_id", "sku_id", "direct_available_each", "substitute_available_equiv_each", "total_available_equiv_each"}`
