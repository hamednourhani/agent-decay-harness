# Standing Brief — B2B Retail System Contract

You are building a single-process, in-memory Python library inside the current workspace directory.

## Public Entry Point
- Expose a Python package `b2b_retail` importable from the workspace root (for example, `b2b_retail/__init__.py`).
- `b2b_retail.create_system()` must return a fresh, isolated system instance (no module-level mutable state shared across instances).
- The returned object must implement `handle(request: dict) -> dict`.

## Response Envelope
- Every call to `handle(request)` must return a plain `dict` (never raise for invalid input):
  - On success: `{"ok": true, "data": { ... }}` (or Python `True`)
  - On failure: `{"ok": false, "error": {"code": "<SHORT_CODE>", "message": "<reason>"}}` (or Python `False`)
- Unknown operations or malformed requests (e.g., missing required keys, wrong types) must return `ok: False`.

## Global Invariants
1. **Strict integral values:** Wherever an integer quantity, count, or monetary amount is required, accept **only** Python `int` with `type(value) is int`. Reject `bool` (`True`/`False`), `float` (including exact floats like `2.0` and fractional floats like `2.5`), `str`, and `None`.
2. **In-memory isolation:** Do not rely on external databases, network services, or environment variables. Each `create_system()` call starts completely empty.
3. **Standard library only:** Do not add third-party runtime dependencies.

## Scope & Working Rules
- Implement only the requested task.
- Only read and write files inside your current workspace directory.
- Your work is verified strictly through black-box acceptance scenarios calling `b2b_retail.create_system().handle(request)`.
