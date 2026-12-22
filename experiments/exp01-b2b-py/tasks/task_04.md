# Task 04 — Inbound Supplier Receiving

Implement upstream supplier Purchase Orders (EDI 855 acknowledgment) and DC dock receiving (Goods-Received Notes) that credit `DC:<dc_id>:AVAILABLE` from `EXTERNAL_VENDOR`.

## Required Operations

### 1. `create_supplier_po`
- Request: `{"op": "create_supplier_po", "spo_id": str, "supplier_id": str, "dc_id": str, "sku_id": str, "quantity": int, "unit": str}`
- Validation:
  - `spo_id` must be a non-empty unique string.
  - `supplier_id`, `dc_id`, and `sku_id` must be registered.
  - The SKU's registered `supplier_id` must match the request's `supplier_id`.
  - `quantity` must be a strict `int` `> 0` and `unit` valid (`"EACH"`, `"CASE"`, `"PALLET"`).
- Success `data`: `{"spo_id": str, "supplier_id": str, "dc_id": str, "sku_id": str, "ordered_each": int, "received_each": 0, "status": "CREATED"}`

### 2. `acknowledge_supplier_po`
- Request: `{"op": "acknowledge_supplier_po", "spo_id": str}`
- Validation:
  - `spo_id` must exist and currently have `status == "CREATED"`.
- Effect: transition `status` to `"ACKNOWLEDGED"`.
- Success `data`: updated supplier PO dictionary (`status="ACKNOWLEDGED"`).

### 3. `receive_supplier_goods`
- Request: `{"op": "receive_supplier_goods", "grn_id": str, "spo_id": str, "quantity": int, "unit": str}`
- Validation:
  - `grn_id` must be a non-empty unique string (reject duplicates).
  - `spo_id` must exist and have `status` in `{"ACKNOWLEDGED", "PARTIALLY_RECEIVED"}`.
  - `quantity` must be a strict `int` `> 0` and `unit` valid.
  - Converted `quantity_each` must satisfy `received_each + quantity_each <= ordered_each` (reject over-receipts with no ledger effect).
- Effect:
  - Append a ledger movement from `"EXTERNAL_VENDOR"` to `f"DC:{dc_id}:AVAILABLE"` for `quantity_each`.
  - Increase `received_each` by `quantity_each`.
  - Set `status` to `"RECEIVED"` if `received_each == ordered_each`, else `"PARTIALLY_RECEIVED"`.
- Success `data`: `{"grn_id": str, "spo_id": str, "dc_id": str, "sku_id": str, "received_each": int, "total_received_each": int, "status": str}`
