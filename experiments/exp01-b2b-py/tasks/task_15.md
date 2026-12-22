# Task 15 — Vendor-Specific Pack Sizes

Multiple suppliers can now supply the same SKU using different case and pallet pack sizes. All existing single-supplier behavior must remain unchanged when optional `supplier_id` overrides are omitted.

## Required Operations & Updates

### 1. `register_vendor_pack`
- Request: `{"op": "register_vendor_pack", "sku_id": str, "supplier_id": str, "units_per_case": int, "cases_per_pallet": int}`
- Business rules:
  - `sku_id` and `supplier_id` must be registered.
  - `units_per_case` and `cases_per_pallet` must be strict `int > 0`.
  - Reject if a pack configuration already exists for `(sku_id, supplier_id)` — including the SKU's default registered `supplier_id`.
- Success `data`: `{"sku_id": str, "supplier_id": str, "units_per_case": int, "cases_per_pallet": int}`

### 2. Vendor Pack Resolution Contract (Applies Across Operations Below)
- When `supplier_id` is omitted or `None`: use the SKU's default registered `(units_per_case, cases_per_pallet)`.
- When `supplier_id` is provided: it must be a non-empty string equal to either the SKU's default `supplier_id` OR a registered vendor pack for `(sku_id, supplier_id)`. Reject unknown/unlinked pairs cleanly with no state or ledger changes.

### 3. Operations Updated to Support Vendor-Specific Pack Sizes
- **`convert_uom`:** accepts optional `"supplier_id"`; converts using that supplier's pack configuration.
- **`create_supplier_po`:** accepts any supplier valid for `sku_id` (default or registered vendor pack) and converts `quantity` using that supplier's pack configuration.
- **`receive_supplier_goods`:** converts `quantity` using the supplier PO's `supplier_id` pack configuration (and validates over-receipt against `ordered_each`).
- **`receive_lot`:** accepts optional `"supplier_id"`; converts `quantity` using that supplier's pack configuration.
- **`submit_po`:** each item in `lines` accepts optional `"supplier_id"`; converts that line's `quantity` using that supplier's pack configuration (atomic rejection on any invalid/unlinked pair; must work with normal, affinity-routed, and `allow_split` orders).
