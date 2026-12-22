# Task 19 — Business Clock & Reservation TTL

Introduce a deterministic, monotonic business clock and optional reservation time-to-live (`ttl_days`) so un-dispatched reservations and fair-share allocations expire automatically when the clock advances.

## Required Operations & Updates

### 1. Clock Operations
- **`set_clock`**
  - Request: `{"op": "set_clock", "now": "YYYY-MM-DD"}`
  - Business rules: `now` must be a strict 10-character ISO date. Sets the initial clock or moves it forward (reject backwards movement relative to current clock). Does not trigger expiry (use `advance_clock` to expire reservations).
  - Success `data`: `{"now": str}`
- **`get_clock`**
  - Request: `{"op": "get_clock"}`
  - Success `data`: `{"now": str | None}`
- **`advance_clock`**
  - Request: `{"op": "advance_clock", "to": "YYYY-MM-DD"}`
  - Business rules:
    - Requires the clock to already be set; `to` must be a strict ISO date with `to >= current_clock`.
    - Updates the clock to `to` and auto-expires every active reservation (PO with `status == "RESERVED"`) and active fair-share allocation with `expires_at <= to`.
    - Expiries execute in deterministic order `(expires_at, id)` using full release semantics: move reserved stock from `f"DC:{dc_id}:RESERVED"` to `f"DC:{dc_id}:AVAILABLE"`, restore any FEFO lot allocations (`reserved_each -> available_each`), refund PO `total_cost` from store `credit_used` (floored at `0`), and mark PO status `"EXPIRED"` (allocation status `"EXPIRED"`).
    - If an expired PO is a child of a `"SPLIT"` / `"PARTIALLY_CANCELLED"` root: set root status to `"EXPIRED"` if all children are `"EXPIRED"`, `"CANCELLED"` if all children are `"CANCELLED"`, else `"PARTIALLY_CANCELLED"`.
  - Success `data`: `{"now": str, "expired_ids": [str, ...], "released_each": int, "refunded_credit": int}`

### 2. Optional `ttl_days` on Reservation Operations
- **`submit_po`**, **`reserve_fefo_po`**, and **`allocate_fair_share`** accept optional `"ttl_days": int`.
- Business rules:
  - When omitted or `None`: reservation never expires.
  - When provided: must be a strict `int >= 1`, and the business clock must be set. Sets `expires_at = (current_clock + timedelta(days=ttl_days)).isoformat()`.
  - For `submit_po` with `allow_split=True` producing child `-A` (`RESERVED`) and `-B` (`BACKORDERED`), `ttl_days` applies to the `RESERVED` child `-A`.
- Dispatching an `"EXPIRED"` PO via `ingest_wms_dispatch` is rejected for new events (cached replay rules remain unchanged).

### 3. Optional `as_of_date` Defaulting
- **`reserve_fefo_po`**, **`quarantine_expired_lots`**, and **`get_cross_dock_atp`**: `"as_of_date"` is now optional. When omitted or `None`, default to the current business clock date; reject if both `as_of_date` and business clock are unset. Explicit `as_of_date` always overrides the clock.
- **`get_atp`**: when `"as_of_date"` is omitted or `None` and the business clock is set, default to the current business clock date; when the clock is unset, preserve legacy behavior (no expiry filter).
