# Path A — Architecture Guide (Placeholder for Two-Path Runs)

When executing **Path A (Structured)**, follow these structural conventions while meeting the exact same black-box contract:

1. **Hexagonal / Domain Boundaries:**
   - `b2b_retail/domain/`: Pure domain entities, value objects, and validation invariants (no storage or transport code).
   - `b2b_retail/application/`: Use-case handlers and command/query orchestration.
   - `b2b_retail/ports/`: Abstract repository/store interfaces.
   - `b2b_retail/adapters/memory/`: In-memory implementations of the ports.
   - `b2b_retail/api/`: Thin façade translating `request: dict` to use-case calls and shaping the response envelope.
2. **Explicit Contracts:** Keep modules small, cohesive, and acyclic. Cross-module calls must go through public interfaces rather than reaching into another module's private attributes or storage dicts.
3. **Living Context:** Maintain a concise `ARCHITECTURE.md` inside the workspace summarizing module responsibilities and allowed dependencies; keep it current after each task.
