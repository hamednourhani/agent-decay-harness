# Task 08 — Order Splitting & Backorders

Extend `submit_po` with an optional `allow_split: bool` flag (default `False`) so partially available orders split deterministically into an immediate reservation child PO and a backorder child PO.

## Updates to `submit_po`
- Optional request field: `"allow_split": bool` (must be strict `bool` if provided; default `False`).
- When `allow_split` is `False` (or omitted): preserve existing all-or-nothing behavior (including affinity routing if `dc_id` is omitted).
- When `allow_split` is `True`:
  - Determine `dc_id`: if provided, must be registered; if omitted, pick the **first** DC in the store's `dc_priority` where no SKU in the PO is frozen and that has the most total immediate fulfillable units across the PO (tie-break by order in `dc_priority`). If no non-frozen DC exists in `dc_priority`, reject.
  - Reject if any SKU in the PO is frozen at the chosen `dc_id`.
  - Aggregate requested `quantity_each` per `sku_id` across lines (preserving first-seen SKU order).
  - **Credit check:** Compute `full_cost = sum(req_each) * unit_price`. Reject if `credit_used + full_cost > credit_limit`.
  - For each SKU in first-seen order:
    - `avail = DC:<dc_id>:AVAILABLE` (using materialized balance, which must be `>= 0`).
    - `immediate = min(avail, req_each)`
    - `backorder = req_each - immediate`
  - **Three outcomes:**
    1. All SKUs fully available (`all backorder == 0`): normal single PO with `status="RESERVED"`, reserves all stock, charges `credit_used += full_cost`, no children.
    2. Some immediate stock AND some backorder (`sum(immediate) > 0` and `sum(backorder) > 0`):
       - Create child PO `f"{po_id}-A"` with `status="RESERVED"`, `lines` for SKUs with `immediate > 0`, `total_cost = sum(immediate) * unit_price`; append ledger movements `DC:<dc_id>:AVAILABLE` -> `DC:<dc_id>:RESERVED` and add `sum(immediate) * unit_price` to `credit_used`.
       - Create child PO `f"{po_id}-B"` with `status="BACKORDERED"`, `lines` for SKUs with `backorder > 0`, `total_cost = sum(backorder) * unit_price` (no ledger movement yet, no credit charged yet).
       - Store root PO `po_id` with `status="SPLIT"`, `children=[f"{po_id}-A", f"{po_id}-B"]`, `total_cost=sum(immediate) * unit_price`, and original aggregated `lines`.
    3. Zero immediate stock (`sum(immediate) == 0`):
       - Store root PO `po_id` with `status="BACKORDERED"`, `total_cost=0`, `lines` (all requested), no ledger movement, no credit charged.
- Both root and child POs must be retrievable via `get_po(po_id)`.
- `ingest_wms_dispatch` must work on `RESERVED` child POs (`f"{po_id}-A"`).
