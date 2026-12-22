# Task 13 — Out-of-Order Event Handling

Support idempotent store receipt ingestion where `ingest_store_receipt` may arrive either **after** dispatch (normal order) or **before** `ingest_wms_dispatch` (out of order). Final ledger balances must converge to the exact same state regardless of arrival order, and `"IN_TRANSIT"` must never go negative.

## Bucket Naming
- Store on-hand bucket: `f"STORE:{store_id}:ON_HAND"`

## Required Operations

### 1. `ingest_store_receipt`
- Request: `{"op": "ingest_store_receipt", "event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str}`
- Business rules:
  - All four identifiers must be non-empty strings.
  - **Idempotency first:** if `event_id` OR `idempotency_key` has already been successfully processed for `ingest_store_receipt`, return the exact original success response (`{"ok": True, "data": <original_data>}`) with zero additional ledger movements. Do not cache failed calls.
  - `po_id` must exist.
  - **Normal order (`po.status == "DISPATCHED"`):**
    - `shipment_id` must match the PO's dispatched `shipment_id`.
    - Move each line's `quantity_each` from `"IN_TRANSIT"` to `f"STORE:{po.store_id}:ON_HAND"`.
    - Transition PO `status` to `"DELIVERED"`.
    - Return `{"event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str, "store_id": str, "status": "DELIVERED", "total_received_each": int, "anomaly": None}`.
  - **Out-of-order (`po.status == "RESERVED"`):**
    - Do **not** append any ledger movement yet (`"IN_TRANSIT"` must never become negative).
    - Record the pending receipt `(po_id, shipment_id)` and transition PO `status` to `"RECEIPT_PENDING_DISPATCH"`.
    - Return `{"event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str, "store_id": str, "status": "RECEIPT_PENDING_DISPATCH", "total_received_each": int, "anomaly": "OUT_OF_ORDER_RECEIPT"}`.
  - Reject any other PO status (e.g., already `"DELIVERED"` or `"RECEIPT_PENDING_DISPATCH"` with a new event/key).

### 2. Update `ingest_wms_dispatch`
- Preserve idempotency and normal `"RESERVED"` behavior.
- When `ingest_wms_dispatch` arrives for a PO with `status == "RECEIPT_PENDING_DISPATCH"`:
  - `shipment_id` must match the pending receipt's `shipment_id` (reject mismatch with zero ledger effect).
  - Execute both ledger legs for each line of the PO:
    1. `f"DC:{po.dc_id}:RESERVED"` -> `"IN_TRANSIT"`
    2. `"IN_TRANSIT"` -> `f"STORE:{po.store_id}:ON_HAND"`
  - Transition PO `status` to `"DELIVERED"`.
  - Cache the response by `event_id` and `idempotency_key`, returning `{"event_id": str, "idempotency_key": str, "po_id": str, "shipment_id": str, "dc_id": str, "status": "DELIVERED", "total_dispatched_each": int}`.
