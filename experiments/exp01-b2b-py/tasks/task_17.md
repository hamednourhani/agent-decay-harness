# Task 17 — Cross-Docking

Add direct dock-to-staging cross-docking so inbound supplier deliveries can fulfill `BACKORDERED` store POs without touching `DC:<dc_id>:AVAILABLE`.

## Bucket Naming
- Inbound dock bucket: `f"DC:{dc_id}:INBOUND_DOCK"`
- Outbound staging bucket: `f"DC:{dc_id}:OUTBOUND_STAGING"`

## Required Operations & Updates

### 1. `receive_cross_dock`
- Request: `{"op": "receive_cross_dock", "grn_id": str, "spo_id": str, "quantity": int, "unit": str, "target_po_id": str}`
- Business rules:
  - `grn_id` must be a non-empty unique string (shared GRN uniqueness with `receive_supplier_goods`).
  - `spo_id` must exist with `status` in `{"ACKNOWLEDGED", "PARTIALLY_RECEIVED"}`.
  - `target_po_id` must exist with `status == "BACKORDERED"`, have exactly one line matching `(spo.dc_id, spo.sku_id)`, and `(dc_id, sku_id)` must not be frozen.
  - `quantity` must be a strict `int > 0` and `unit` valid (`"EACH"`, `"CASE"`, `"PALLET"`), converted using the SPO's `supplier_id` pack configuration.
  - Must satisfy `spo.received_each + quantity_each <= spo.ordered_each`, `quantity_each <= target_po_line_each`, and store credit `credit_used + quantity_each * target_po.unit_price <= credit_limit`.
  - Reject atomically with zero ledger, credit, SPO, or PO changes if any rule fails.
  - On success:
    - Append two ledger movements: `"EXTERNAL_VENDOR"` → `f"DC:{dc_id}:INBOUND_DOCK"`, then `f"DC:{dc_id}:INBOUND_DOCK"` → `f"DC:{dc_id}:OUTBOUND_STAGING"`. Never touch `DC:<dc_id>:AVAILABLE`.
    - Increment SPO `received_each` by `quantity_each` and set SPO status to `"RECEIVED"` if fully received, else `"PARTIALLY_RECEIVED"`.
    - Increase store `credit_used` by `quantity_each * target_po.unit_price`.
    - **Full cross-dock (`quantity_each == target_po_line_each`):** transition `target_po_id` to `status="STAGED"` (`staged_po_id = target_po_id`, `remaining_backorder_each = 0`).
    - **Partial cross-dock (`quantity_each < target_po_line_each`):** create staged child PO `f"{target_po_id}-CD-{n}"` (starting at `n=1`, incrementing per partial cross-dock on that target PO) with `status="STAGED"`, `lines=[{"sku_id": sku_id, "quantity_each": quantity_each}]`, `total_cost = quantity_each * unit_price`; reduce `target_po_id`'s line `quantity_each` by `quantity_each` and keep `target_po_id` in `status="BACKORDERED"` with `total_cost = remaining_backorder_each * unit_price` if it was previously `> 0` else `0` (`staged_po_id = child_id`, `remaining_backorder_each = remaining`).
- Success `data`: `{"grn_id": str, "spo_id": str, "dc_id": str, "sku_id": str, "target_po_id": str, "staged_po_id": str, "staged_each": int, "remaining_backorder_each": int, "spo_status": str}`

### 2. Update `ingest_wms_dispatch`
- Also accept POs with `status == "STAGED"`.
- Moves each line's `quantity_each` from `f"DC:{dc_id}:OUTBOUND_STAGING"` to `"IN_TRANSIT"` and transitions PO status to `"DISPATCHED"`.
- Preserves existing response shape and event/idempotency-key deduplication rules.

### 3. `get_cross_dock_atp`
- Request: `{"op": "get_cross_dock_atp", "dc_id": str, "sku_id": str, "as_of_date": str}`
- Business rules:
  - `dc_id` and `sku_id` must be registered; `as_of_date` must be a strict ISO date `"YYYY-MM-DD"`.
  - Reports non-expired `available_each` (excluding expired lots with `expiry_date <= as_of_date`), `staged_each` (`DC:<dc_id>:OUTBOUND_STAGING`), `inbound_dock_each` (`DC:<dc_id>:INBOUND_DOCK`), and `net_atp_each` (matching `get_atp`'s formula: `available_each + inbound_po_each + in_transit_in_each - backordered_each`, excluding staged stock).
- Success `data`: `{"dc_id": str, "sku_id": str, "as_of_date": str, "available_each": int, "staged_each": int, "inbound_dock_each": int, "net_atp_each": int}`
