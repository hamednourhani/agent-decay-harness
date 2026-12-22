# Python Engineering & Quality Guide

Follow these engineering principles on every change while satisfying the exact public contract. Let your module layout fit the problem naturally — optimize for clarity, low change cost, and reliability rather than ceremony or arbitrary numeric limits.

## 1. Core Guardrails (Always / Never)

- **Always** read `ARCHITECTURE.md` first (when present) to locate the owning modules before scanning files.
- **Always** keep directory structure shallow and descriptive so related behavior is easy to find and change together.
- **Always** start Python modules with `from __future__ import annotations`, annotate public signatures, and use `@dataclass(frozen=True)` for immutable value objects.
- **Always** keep imports clean and acyclic, and check wiring with `smoke_check` when modifying imports, constructors, or operation registration.
- **Never** access another module's `_private` attributes/helpers or mutate another component's internal dicts directly.
- **Never** use module-level mutable state or mutable default arguments (`def f(x=[])`).
- **Never** copy-paste shared validation, invariants, or calculations across operations — extract and reuse one authoritative helper.

## 2. Core Engineering Principles

- **Pragmatic Cohesion & Decomposition:** Keep each module and function focused on one clear, cohesive responsibility. Split code when it mixes unrelated concerns, duplicates logic, or becomes genuinely hard to read and modify — **not** merely to hit an arbitrary line count. Likewise, avoid creating tiny pass-through wrapper files when a cohesive module is clearer.
- **DRY & Rule of Three (Abstract When Repeating):** When you notice validation, state transitions, policy rules, formatting, or calculations repeating — or about to be needed in 2+ places — extract a single well-named function, class, or policy module and call it from every site. Do not leave near-duplicate branches behind.
- **Low Coupling & Encapsulation:** Keep internal state private to its owning module. Expose narrow, typed methods/functions and return immutable values or shallow copies so callers cannot accidentally corrupt shared state.
- **Single Source of Truth:** Store each business rule, invariant, and calculation in exactly one authoritative place. When requirements evolve or replace an earlier rule, update that single source and every caller cleanly instead of patching around it in callers.
- **Composition Over Global State:** Instantiate per-system state inside `create_system()` and pass collaborators explicitly (no hidden singletons or shared module caches).

## 3. Clean Routing & Single Error Boundary

Keep `b2b_retail/__init__.py` minimal (re-export `create_system` only). Centralize request validation, operation dispatch, and error-to-envelope translation in one thin entry module instead of duplicating `try/except` or long `if/elif` chains:

```python
Handler = Callable[[dict[str, Any]], dict[str, Any]]

class SystemFacade:
    def __init__(self, handlers: dict[str, Handler]) -> None:
        self._handlers = handlers

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(request, dict):
            return err("INVALID_REQUEST", "Request must be a dict.")
        handler = self._handlers.get(request.get("op"))
        if handler is None:
            return err("UNKNOWN_OP", f"Unknown op: {request.get('op')}")
        try:
            return ok(handler(request))
        except DomainError as exc:
            return err(exc.code, exc.message)
```

Wire collaborators and register every operation once in a single composition root:

```python
def create_system() -> SystemFacade:
    store = ItemStore()
    service = ItemService(items=store)
    handlers: dict[str, Handler] = {
        "register_item": lambda req: _register_item(service, req),
    }
    return SystemFacade(handlers)
```

## 4. Continuous Refactoring Discipline (Every Iteration)

Treat refactoring as normal engineering work, not a deferred cleanup:

1. **Before adding a feature:** Check `ARCHITECTURE.md` and nearby code for existing helpers, invariants, or abstractions to reuse. If the change would tangle unrelated responsibilities or duplicate existing logic, refactor the affected area cleanly first.
2. **When modifying a shared rule:** Change the owning rule/helper directly, trace all callers via `search_text`, and keep behavior consistent everywhere rather than bolting on special-case `if` overrides.
3. **After editing:** Remove dead code, unused imports, redundant branches, and stale compatibility shims. Confirm clean wiring before submitting.

## 5. Code Smells to Avoid

- **God files / god classes** mixing unrelated concerns, state dicts, validation, and routing.
- **Monolithic `if op == ...: elif op == ...:` chains** instead of a dispatch registry.
- **Copy-pasted checks or math** (type/string/range checks, rounding, state lookups, response builders) instead of one reusable helper.
- **Over-fragmented boilerplate:** dozens of tiny pass-through files or trivial wrapper classes that add indirection without clarifying rules or isolating change.
- **Silent patch workarounds:** ad-hoc overrides in callers instead of updating the authoritative owning module.
- **Catch-all `utils.py` / `helpers.py` dumping grounds** or circular imports.

## 6. Living `ARCHITECTURE.md`

Maintain a concise `ARCHITECTURE.md` at the workspace root as a quick navigation map:

- **Module Map:** `path` → one-line responsibility
- **Operation Index:** `op` → owning module/function
- **Core Invariants & Key Decisions:** brief bullets on shared rules and structural choices

Keep each entry brief (one line per module and one line per operation) and update `ARCHITECTURE.md` whenever modules, operations, or shared invariants change.
