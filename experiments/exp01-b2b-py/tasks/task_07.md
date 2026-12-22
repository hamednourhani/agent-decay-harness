# Task 07 — Multi-DC Affinity Routing

Add store-to-DC affinity priority lists so `submit_po` can automatically select the first eligible non-frozen DC when `dc_id` is omitted.

## Required Operations

### 1. `set_store_dc_affinity`
- Request: `{"op": "set_store_dc_affinity", "store_id": str, "dc_priority": [str, ...]}`
- Validation:
  - `store_id` must be registered.
  - `dc_priority` must be a non-empty list of unique, registered `dc_id` strings (reject duplicates or unknown DCs).
- Effect: Store (or replace) the store's ordered DC priority list.
- Success `data`: `{"store_id": str, "dc_priority": [str, ...]}`

### 2. Update `submit_po`
- `dc_id` is now **optional** in `submit_po`:
  - If `dc_id` **is** provided: preserve existing single-DC behavior (must be registered, non-frozen for all PO SKUs, and have sufficient ATP).
  - If `dc_id` is **omitted or `None`**:
    - The store must have an affinity list configured (reject if none).
    - Iterate through `dc_priority` in order and select the **first** DC where:
      - No SKU in the PO is frozen at that DC, AND
      - That DC has sufficient `DC:<dc_id>:AVAILABLE` stock to fulfill the entire PO (all lines aggregated per SKU).
    - If no DC in `dc_priority` can fulfill the entire PO, reject atomically (no ledger or credit effect).
    - Reserve all lines at the chosen DC and return its `dc_id` in the response.
