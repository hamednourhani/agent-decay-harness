# Task 08 — Order Splitting & Backorders

Extend `submit_po` with an optional `allow_split: bool` flag (default `False`) so partially available orders split deterministically into an immediate reservation child PO and a backorder child PO.

## Updates to `submit_po`
- Optional request field: `"allow_split": bool` (must be strict `bool` if provided; default `False`).
- Business rules:
  - When `allow_split` is `False` or omitted, existing all-or-nothing behavior applies unchanged.
  - When `allow_split` is `True`:
    - If `dc_id` is omitted or `None`, choose the non-frozen DC in `dc_priority` that can immediately fulfill the largest total `Each` across the aggregated PO lines (tie-breaking by `dc_priority` order); reject if no eligible non-frozen DC exists.
    - Reject atomically if any PO SKU is frozen at the chosen DC or if `credit_used + sum(requested_each) * unit_price > credit_limit` (full-order credit check).
    - Per aggregated SKU (first-seen order), immediately reservable stock is `min(max(0, available_each), requested_each)` and the shortfall is backordered.
    - **Full availability (no backorder):** single PO with `status="RESERVED"`, reserving all stock and charging `full_cost`.
    - **Partial availability (both immediate and backordered > 0):** create child `f"{po_id}-A"` (`status="RESERVED"`, immediate SKUs, reserves stock, charges immediate cost) and child `f"{po_id}-B"` (`status="BACKORDERED"`, backordered SKUs, `total_cost = backorder_each * unit_price`, zero ledger movement and zero credit charged); store root `po_id` with `status="SPLIT"`, `children=[f"{po_id}-A", f"{po_id}-B"]`, `total_cost = immediate_cost`, and the original aggregated `lines`.
    - **Zero availability (all backordered):** single PO with `status="BACKORDERED"`, `total_cost=0`, original aggregated `lines`, zero ledger movement and zero credit charged.
  - Root and child POs must all be retrievable via `get_po`, and `ingest_wms_dispatch` must work on `RESERVED` child POs.
