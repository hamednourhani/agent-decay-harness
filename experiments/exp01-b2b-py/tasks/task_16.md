# Task 16 — Order Multiples, MOQ & Supplier Case Rules

Add configurable per-SKU order multiples and per-`(sku, supplier)` minimum order quantities (MOQ) enforced across all store reservation paths and supplier PO creation. Existing behavior remains unchanged at default values (`order_multiple_each = 1`, `moq_each = 1`).

## Required Operations & Updates

### 1. `set_sku_order_rules`
- Request: `{"op": "set_sku_order_rules", "sku_id": str, "order_multiple_each"?: int, "supplier_id"?: str, "moq_each"?: int}`
- Business rules:
  - `sku_id` must be registered.
  - Must provide at least one of `order_multiple_each` or `(supplier_id, moq_each)` (reject providing only one of `supplier_id` / `moq_each`, or neither).
  - `order_multiple_each`, when provided, must be a strict `int >= 1`.
  - When `supplier_id` and `moq_each` are provided, `supplier_id` must be valid for `sku_id` (default supplier or registered vendor pack), and `moq_each` must be a strict `int >= 1`.
  - Updating one setting preserves the other existing settings for that SKU.
- Success `data`: `{"sku_id": str, "order_multiple_each": int, "supplier_moqs": {supplier_id: moq_each, ...}}`

### 2. Store Order & Allocation Enforcement (`order_multiple_each`)
- **`submit_po`:** After aggregating `quantity_each` per SKU across lines, every aggregated SKU quantity must be an exact multiple of its `order_multiple_each` (reject atomically otherwise). When `allow_split` is `True`, the immediate reservable quantity for each SKU is floored to a multiple of `order_multiple_each`: `immediate = (min(max(0, available_each), requested_each) // mult) * mult`, and the remainder `requested_each - immediate` is backordered. Affinity selection with `allow_split=True` compares the sum of floored immediate quantities.
- **`reserve_fefo_po`:** `quantity_each` must be an exact multiple of `order_multiple_each` (reject atomically otherwise). Individual lots combined to satisfy the order do not each need to be multiples of `order_multiple_each`.
- **`allocate_fair_share`:** Each store's `requested_each` must be an exact multiple of `order_multiple_each` (reject atomically otherwise). Allocation operates in whole multiples of `mult`: `pool_units = available_each // mult` and `req_units = requested_each // mult` using the weighted proportional and `(-tier_weight, store_id)` tie-break rules on whole multiples. Each store's `allocated_each = allocated_units * mult`, and any leftover `< mult` remains in `DC:<dc_id>:AVAILABLE`.

### 3. Supplier PO Enforcement (`create_supplier_po`)
- Converted `ordered_each` must be `>= moq_each` when an MOQ is configured for `(sku_id, supplier_id)`.
- Converted `ordered_each` must be an exact multiple of that supplier's `units_per_case` (whole supplier cases only). Reject atomically otherwise.
