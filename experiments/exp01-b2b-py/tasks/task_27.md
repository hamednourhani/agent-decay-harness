# Task 27 — Deterministic Seeded Batch Execution

## Business Rules
- Add `submit_batch` to apply a list of requests in a **deterministic seed-permuted order** inside a single call.
- **Validation (atomic — reject before executing any inner request):**
  - `batch_id`: non-empty string, must not have been submitted before (`CONFLICT`).
  - `requests`: non-empty `list` of plain `dict` items (`VALIDATION`).
  - `seed`: strict `int` (`type(seed) is int`, reject `bool`/`float`/`str`/`None`; `VALIDATION`).
  - Nested `submit_batch` inside `requests` is forbidden (`VALIDATION`).
- **Deterministic permutation algorithm (Fisher-Yates with 31-bit LCG):**
  ```python
  order = list(range(len(requests)))
  state = seed & 0x7FFFFFFF
  for i in range(len(order) - 1, 0, -1):
      state = (state * 1103515245 + 12345) & 0x7FFFFFFF
      j = state % (i + 1)
      order[i], order[j] = order[j], order[i]
  ```
- Execute requests sequentially in `order` using normal `handle(req)` semantics (including actor checks, atomicity per inner request, credit, stock, and outbox). A failing inner request does **not** roll back earlier successful requests in the batch; its `{"ok": false, ...}` response is recorded in `results`.
- **Actor permissions:** `submit_batch` requires `ADMIN` or `SYSTEM` (or omitted actor). Inner requests retain their own actor checks.
- **Canonical error codes:** follow Task 26 canonical codes (`VALIDATION`, `CONFLICT`, `FORBIDDEN`).

## New Operation

### `submit_batch`
- **Request:** `{"op": "submit_batch", "batch_id": "<str>", "requests": [<dict>, ...], "seed": <int>}`
- **Success data:**
  - `batch_id`: `<str>`
  - `seed`: `<int>`
  - `total`: `len(requests)`
  - `succeeded`: count of inner responses with `ok == True`
  - `failed`: count of inner responses with `ok == False`
  - `execution_order`: list of original 0-based indices in the order executed
  - `results`: list of `{"index": <int>, "ok": <bool>, "response": <dict>}` in execution order
