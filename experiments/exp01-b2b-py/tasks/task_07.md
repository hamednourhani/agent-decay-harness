# Task 07 — Multi-DC Affinity Routing

Add store-to-DC affinity priority lists so `submit_po` can automatically select the first eligible non-frozen DC when `dc_id` is omitted.

## Required Operations

### 1. `set_store_dc_affinity`
- Request: `{"op": "set_store_dc_affinity", "store_id": str, "dc_priority": [str, ...]}`
- Business rules:
  - `store_id` must be registered.
  - `dc_priority` must be a non-empty list of unique, registered `dc_id` strings.
  - Replaces any prior priority list for that store.
- Success `data`: `{"store_id": str, "dc_priority": [str, ...]}`

### 2. Update `submit_po`
- Business rules:
  - `dc_id` is now optional. When provided, existing single-DC rules apply unchanged.
  - When `dc_id` is omitted or `None`, the store must have an affinity list configured. Select the first DC in `dc_priority` order where no PO SKU is frozen and every aggregated SKU can be fulfilled in full from `DC:<dc_id>:AVAILABLE`.
  - If no eligible DC exists, reject atomically with zero ledger or credit effects. On success, reserve all lines at the chosen DC and return its `dc_id`.
