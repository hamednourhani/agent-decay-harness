# Task 01 — Core Domain Setup & UOM Conversion

Implement master data registration, lookup, and strict integral Unit-of-Measure (UOM) conversion inside `b2b_retail`.

## Required Operations

All operations are invoked via `system.handle(request)`.

### 1. `register_supplier`
- Request: `{"op": "register_supplier", "supplier_id": str, "name": str}`
- Validation:
  - `supplier_id` and `name` must be non-empty strings (after stripping whitespace).
  - `supplier_id` must be unique (reject duplicates).
- Success `data`: `{"supplier_id": str, "name": str}`

### 2. `register_dc`
- Request: `{"op": "register_dc", "dc_id": str, "name": str, "region": str}`
- Validation:
  - `dc_id`, `name`, and `region` must be non-empty strings (after stripping whitespace).
  - `dc_id` must be unique (reject duplicates).
- Success `data`: `{"dc_id": str, "name": str, "region": str}`

### 3. `register_store`
- Request: `{"op": "register_store", "store_id": str, "name": str, "tier": str, "credit_limit": int}`
- Validation:
  - `store_id` and `name` must be non-empty strings (after stripping whitespace).
  - `store_id` must be unique (reject duplicates).
  - `tier` must be one of `"FLAGSHIP"`, `"STANDARD"`, `"OUTLET"`.
  - `credit_limit` must be a strict Python `int` (`type(v) is int`, not `bool`/`float`/`str`) and `>= 0`.
- Success `data`: `{"store_id": str, "name": str, "tier": str, "credit_limit": int}`

### 4. `register_sku`
- Request: `{"op": "register_sku", "sku_id": str, "name": str, "supplier_id": str, "units_per_case": int, "cases_per_pallet": int}`
- Validation:
  - `sku_id`, `name`, and `supplier_id` must be non-empty strings (after stripping whitespace).
  - `sku_id` must be unique (reject duplicates).
  - `supplier_id` must reference an already-registered supplier.
  - `units_per_case` and `cases_per_pallet` must be strict Python `int` (`type(v) is int`) and `> 0`.
- Success `data`: `{"sku_id": str, "name": str, "supplier_id": str, "units_per_case": int, "cases_per_pallet": int}`

### 5. `convert_uom`
- Request: `{"op": "convert_uom", "sku_id": str, "quantity": int, "unit": str}`
- Validation:
  - `sku_id` must reference an already-registered SKU.
  - `unit` must be one of `"EACH"`, `"CASE"`, `"PALLET"`.
  - `quantity` must be a strict Python `int` (`type(v) is int`, not `bool`/`float`/`str`) and `> 0`.
- Conversion rules:
  - `"EACH"`: `quantity_each = quantity`
  - `"CASE"`: `quantity_each = quantity * units_per_case`
  - `"PALLET"`: `quantity_each = quantity * cases_per_pallet * units_per_case`
- Success `data`: `{"sku_id": str, "quantity_each": int, "unit": "EACH"}`

### 6. `get_entity`
- Request: `{"op": "get_entity", "entity_type": str, "id": str}`
- Validation:
  - `entity_type` must be one of `"supplier"`, `"dc"`, `"store"`, `"sku"`.
  - `id` must be a non-empty string referencing an existing entity of that type.
- Success `data`: the exact stored entity dictionary (matching the `data` returned when registered).
