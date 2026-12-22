# Task 23 — Cycle Counts During Activity

Add physical cycle count reconciliation that adjusts available stock, active lots, and (when losses exceed available stock) the newest active reservations.

## Bucket Naming
- External adjustment bucket: `"EXTERNAL_ADJUSTMENT"`

## Required Operations

### 1. `submit_cycle_count`
- Request: `{"op": "submit_cycle_count", "count_id": str, "dc_id": str, "sku_id": str, "counted_each": int, "actor"?: {...}}`
- Business rules:
  - Allowed for `WMS`, `ADMIN`, or `SYSTEM` actors.
  - `count_id` must be a non-empty unique string; `dc_id` and `sku_id` must be registered; `counted_each` must be a strict `int >= 0`.
  - Allowed **even when `(dc_id, sku_id)` is frozen**.
  - `expected_each = max(0, DC:<dc_id>:AVAILABLE) + max(0, DC:<dc_id>:RESERVED)` (using materialized balances); `variance_each = counted_each - expected_each`.
  - **Zero variance (`variance_each == 0`):** no ledger movement or outbox event.
  - **Gain (`variance_each > 0`):** move `variance_each` from `"EXTERNAL_ADJUSTMENT"` to `f"DC:{dc_id}:AVAILABLE"`.
  - **Loss (`variance_each < 0`, `loss = -variance_each`):**
    1. Deduct up to available stock (`take_avail = min(max(0, available), loss)`) via ledger movement `f"DC:{dc_id}:AVAILABLE"` → `"EXTERNAL_ADJUSTMENT"`. Also reduce active lots at `(dc_id, sku_id)` with `available_each > 0` in nearest-expiry order `(expiry_date, lot_id)` up to `take_avail`.
    2. If `remaining_loss = loss - take_avail > 0`, deduct from `f"DC:{dc_id}:RESERVED"` → `"EXTERNAL_ADJUSTMENT"` and shorten the **newest** active `RESERVED` POs containing `(dc_id, sku_id)` first (reverse creation order):
       - Reduce that PO line's `quantity_each` by `shorted = min(line_qty, remaining_loss)` (and reduce FEFO lot `reserved_each` by `shorted` in reverse lot order if lot-allocated).
       - Refund `shorted * unit_price` to the corresponding `(store_id, supplier_id)` credit bucket (floored at `0`), update PO `total_cost`, and set PO `status = "SHORT_PICKED"`.
       - Record `{"po_id": str, "shorted_each": int, "refunded_credit": int}` in `short_picked_pos`.
  - When `variance_each != 0`, emit outbox event `CYCLE_COUNT_ADJUSTED` (`entity_id=count_id`, `store_id=None`, `dc_id=dc_id`, `sku_id=sku_id`, `quantity_each=abs(variance_each)`, `amount=0`).
- Success `data`: `{"count_id": str, "dc_id": str, "sku_id": str, "expected_each": int, "counted_each": int, "variance_each": int, "short_picked_pos": [{"po_id": str, "shorted_each": int, "refunded_credit": int}, ...]}`
