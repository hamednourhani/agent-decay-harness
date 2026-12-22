# Task 12 — Cross-Echelon Available-to-Promise (ATP) Query

Provide a read-only availability query that synthesizes consistent inventory figures across ledger balances, supplier POs, inter-DC transfers, backordered POs, and lot tracking without double-counting or drift.

## Required Operation

### `get_atp`
- Request: `{"op": "get_atp", "dc_id": str, "sku_id": str}` (optional `"as_of_date": str`)
- Validation:
  - `dc_id` and `sku_id` must be registered.
  - If `as_of_date` is provided and not `None`, it must be a valid strict 10-character ISO calendar date (`"YYYY-MM-DD"`).
- Business contract (read-only — zero side effects):
  - `available_each`: materialized `DC:<dc_id>:AVAILABLE` balance for `sku_id`; if `as_of_date` is provided, subtract remaining `available_each` of expired lots (`expiry_date <= as_of_date`) at `(dc_id, sku_id)`.
  - `reserved_each`: materialized `DC:<dc_id>:RESERVED` balance for `sku_id`.
  - `inbound_po_each`: sum of `ordered_each - received_each` across supplier POs targeting `(dc_id, sku_id)` whose status is in `{"CREATED", "ACKNOWLEDGED", "PARTIALLY_RECEIVED"}`.
  - `in_transit_in_each`: sum of `quantity_each` across inter-DC transfers targeting `to_dc_id == dc_id` and `sku_id` with `status == "IN_TRANSIT"`.
  - `backordered_each`: sum of `quantity_each` for `sku_id` across POs (root or child) at `dc_id` with `status == "BACKORDERED"`.
  - `net_atp_each`: `available_each + inbound_po_each + in_transit_in_each - backordered_each`.
  - `lots`: all lots at `(dc_id, sku_id)` with `available_each > 0` (excluding lots with `expiry_date <= as_of_date` when `as_of_date` is provided), sorted by `(expiry_date, lot_id)` ascending, each as `{"lot_id": str, "expiry_date": str, "available_each": int}`.
- Success `data`:
  ```json
  {
    "dc_id": str,
    "sku_id": str,
    "available_each": int,
    "reserved_each": int,
    "inbound_po_each": int,
    "in_transit_in_each": int,
    "backordered_each": int,
    "net_atp_each": int,
    "lots": [{"lot_id": str, "expiry_date": str, "available_each": int}]
  }
  ```
