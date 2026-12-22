# Task 05 — WMS Shipment Event Ingestion & Idempotency

Implement idempotent ingestion of WMS dispatch notifications that move reserved DC stock to `IN_TRANSIT`.

## Bucket Naming
- In-transit bucket: `"IN_TRANSIT"`

## Required Operations

### 1. `ingest_wms_dispatch`
- Request: `{"op": "ingest_wms_dispatch", "event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str}`
- Business rules:
  - `event_id`, `idempotency_key`, `po_id`, and `shipment_id` must be non-empty strings.
  - **Idempotency invariant:** If `event_id` or `idempotency_key` matches a previously succeeded dispatch event, return that exact original success response with zero additional ledger or state effects. Failed calls are never cached.
  - For new events, `po_id` must exist with `status == "RESERVED"`.
  - On success: move each PO line's `quantity_each` from `f"DC:{po.dc_id}:RESERVED"` to `"IN_TRANSIT"`, transition PO status to `"DISPATCHED"`, and remember the response under both `event_id` and `idempotency_key`.
- Success `data`: `{"event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str, "dc_id": str, "status": "DISPATCHED", "total_dispatched_each": int}`
