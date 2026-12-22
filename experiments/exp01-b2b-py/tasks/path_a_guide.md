# Python Engineering & Architecture Guide

Follow these rules across every change while satisfying the exact public contract.

## 1. Hard Guardrails (Always / Never)

- **Always** read `ARCHITECTURE.md` first (when present) to locate the exact owning modules before scanning files.
- **Always** keep directory depth shallow (≤ 3 levels under `b2b_retail/`) with descriptive, self-documenting module names.
- **Always** keep files ≤ 300 lines, functions/methods ≤ 60 lines, and cyclomatic complexity ≤ 10; split cohesive submodules before a file bloats.
- **Always** start Python modules with `from __future__ import annotations`, annotate public signatures, and use `@dataclass(frozen=True)` for immutable value objects.
- **Always** run `smoke_check` before finishing any turn that changes imports, constructors, or wiring.
- **Never** violate the layer dependency rules below or introduce circular imports.
- **Never** access another module's `_private` attributes/helpers or mutate another component's internal dicts directly.
- **Never** use module-level mutable state or mutable default arguments (`def f(x=[])`).
- **Never** duplicate shared validation or core invariants across handlers, or bolt ad-hoc overrides onto callers when a shared rule changes.

## 2. Hexagonal Layer Structure & Allowed Dependencies

| Layer | Responsibility | Allowed Imports Within `b2b_retail` |
| --- | --- | --- |
| `b2b_retail/domain/` | Pure domain entities, immutable value objects, typed domain errors, and core invariants. No storage, transport, or dict-envelope code. | `domain` |
| `b2b_retail/ports/` | Narrow abstract interfaces (`typing.Protocol` or `abc.ABC`) for persistence and collaborator contracts. | `domain`, `ports` |
| `b2b_retail/application/` | Cohesive use-case services orchestrating domain rules through port interfaces. No concrete adapters or API code. | `domain`, `ports`, `application` |
| `b2b_retail/adapters/memory/` | Isolated, per-instance in-memory implementations of port interfaces. Storage mechanics only; no business rules. | `domain`, `ports`, `adapters` |
| `b2b_retail/api/` | Thin request parsing, operation dispatch registry, centralized error-to-envelope translation, and the single composition root (`create_system()`). | `domain`, `ports`, `application`, `adapters`, `api` |

Keep `b2b_retail/__init__.py` minimal: re-export `create_system` from `b2b_retail/api/` only.

## 3. Core Patterns (Show, Don't Tell)

### Centralized Error Boundary & Dispatch Registry (`b2b_retail/api/`)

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

### Single Composition Root (`b2b_retail/api/`)

```python
def create_system() -> SystemFacade:
    repo = InMemoryItemRepo()
    service = ItemService(items=repo)
    handlers: dict[str, Handler] = {
        "register_item": lambda req: _register_item(service, req),
    }
    return SystemFacade(handlers)
```

## 4. Adding a Feature — 5-Step Wiring Checklist

1. **Domain (`domain/`):** Define or extend entities, value objects, domain errors, and pure invariants.
2. **Ports (`ports/`):** Add or extend the narrowest `Protocol` / `ABC` contract if new state or queries are needed.
3. **Adapters (`adapters/memory/`):** Implement port methods with per-instance state; return copies or immutable values so callers cannot corrupt internals.
4. **Application (`application/`):** Add or update a focused service accepting port interfaces in `__init__`. Reuse existing invariants instead of duplicating them.
5. **API (`api/`):** Add a thin parser/adapter function, register its `"op"` in the dispatch registry, wire dependencies in `create_system()`, and run `smoke_check`.

## 5. Code Smells to Avoid

- **God classes / god files** combining unrelated entities, dicts, validation, and routing.
- **Monolithic `if op == ...: elif op == ...:` chains** instead of a dispatch registry.
- **Copy-pasted checks** (e.g., strict type checks, non-empty string checks, envelope builders) instead of one authoritative helper.
- **Layer leakage:** business logic in `api/` or `adapters/memory/`, or dict envelopes in `domain/` / `application/`.
- **Silent patch layering:** special-case workarounds in callers instead of fixing the owning domain/application module.
- **Circular imports** or catch-all utility modules accumulating unrelated helpers.

## 6. Refactoring Discipline & Living `ARCHITECTURE.md`

- **Change shared rules at the source:** When a requirement alters or replaces a rule used by multiple operations, update the single authoritative domain/policy module, affected ports/adapters, and every caller cleanly.
- **Refactor before strain:** When a new feature would push a file past 300 lines or duplicate existing logic, extract a focused module first and keep the composition root and dispatch registry synchronized.
- **Maintain a compact `ARCHITECTURE.md` (30–60 lines) at workspace root** as a progressive-disclosure navigation map:
  - **Module Map:** `path` → one-line responsibility
  - **Operation Index:** `op` → owning handler module
  - **Core Invariants & Decisions:** brief bullets on shared rules and layer boundaries
  Update `ARCHITECTURE.md` whenever modules, operations, or invariants change.
