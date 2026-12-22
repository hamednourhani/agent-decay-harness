# Task 04 — Inbound Supplier Receiving

Implement upstream supplier Purchase Orders (EDI 855 acknowledgment) and DC dock receiving (Goods-Received Notes) crediting `DC:<dc_id>:AVAILABLE` from `EXTERNAL_VENDOR`.

## Required Operations

### 1. `create_supplier_po`
- Request: `{"op": "create_supplier_po", "spo_id": str, "supplier_id": str, "dc_id": str, "sku_id": str, "quantity": int, "unit": str}`
- Business rules:
  - `spo_id` must be a non-empty unique string; `supplier_id`, `dc_id`, and `sku_id` must be registered.
  - `supplier_id` must match the SKU's registered supplier.
  - `quantity` must be a strict `int > 0` and `unit` valid (`"EACH"`, `"CASE"`, `"PALLET"`).
- Success `data`: `{"spo_id": str, "supplier_id": str, "dc_id": str, "sku_id": str, "ordered_each": int, "received_each": 0, "status": "CREATED"}`

### 2. `acknowledge_supplier_po`
- Request: `{"op": "acknowledge_supplier_po", "spo_id": str}`
- Business rules:
  - `spo_id` must exist with `status == "CREATED"`; transitions status to `"ACKNOWLEDGED"`.
- Success `data`: updated supplier PO dictionary (`status="ACKNOWLEDGED"`).

### 3. `receive_supplier_goods`
- Request: `{"op": "receive_supplier_goods", "grn_id": str, "spo_id": str, "quantity": int, "unit": str}`
- Business rules:
  - `grn_id` must be a non-empty unique string; `spo_id` must exist with `status` in `{"ACKNOWLEDGED", "PARTIALLY_RECEIVED"}`.
  - `quantity` must be a strict `int > 0` and `unit` valid.
  - **Over-receipt invariant:** `received_each + quantity_each <= ordered_each` (reject atomically with zero ledger or state changes otherwise).
  - On success: move `quantity_each` from `"EXTERNAL_VENDOR"` to `f"DC:{dc_id}:AVAILABLE"`, increment `received_each`, and set `status` to `"RECEIVED"` when fully received or `"PARTIALLY_RECEIVED"` otherwise.
- Success `data`: `{"grn_id": str, "spo_id": str, "dc_id": str, "sku_id": str, "received_each": int, "total_received_each": int, "status": str}`
