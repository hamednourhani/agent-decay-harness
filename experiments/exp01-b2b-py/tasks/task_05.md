# Task 05 — WMS Shipment Event Ingestion & Idempotency

Implement idempotent ingestion of WMS dispatch notifications that move reserved DC stock to `IN_TRANSIT`.

## Bucket Naming
- In-transit bucket: `"IN_TRANSIT"`

## Required Operations

### 1. `ingest_wms_dispatch`
- Request: `{"op": "ingest_wms_dispatch", "event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str}`
- Validation:
  - `event_id`, `idempotency_key`, `po_id`, and `shipment_id` must be non-empty strings.
- **Idempotency (checked FIRST before PO status):**
  - If `event_id` OR `idempotency_key` has already been successfully processed, return the **exact same** success response (`{"ok": True, "data": <original_data>}`) with **zero** additional ledger movements.
  - (If a prior call with the same `event_id` or `idempotency_key` failed validation, do not cache that failure.)
- Validation for new events:
  - `po_id` must exist and currently have `status == "RESERVED"`.
- Effect:
  - For each line of the PO, append a ledger movement from `f"DC:{po.dc_id}:RESERVED"` to `"IN_TRANSIT"` for `line.quantity_each`.
  - Transition PO `status` to `"DISPATCHED"`.
  - Store the response keyed by both `event_id` and `idempotency_key`.
- Success `data`: `{"event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str, "dc_id": str, "status": "DISPATCHED", "total_dispatched_each": int}`
