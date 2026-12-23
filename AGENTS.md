# Agent Instructions — `agent-decay-harness`

Public, reusable experiment runner for evaluating AI coding agents under strict isolation and black-box acceptance gating.

## 1. Repository Scope
- **`harness/` (shared engine):** Reusable across all experiments (`config.py`, `workspace.py`, `tools.py`, `grader.py`, `metrics.py`, `snapshot.py`, `report.py`, `agent.py`, `cli.py`). Keep it experiment-agnostic so runs are comparable across models, guides, and future languages.
- **`experiments/<experiment_id>/{tasks,scenarios,fitness.json}` (experiment payload):** Per-experiment blind task prompts, frozen language-neutral JSON acceptance scenarios, and per-suite `fitness.json` thresholds and layer-direction rules. Use `--suite <suite_id>` when a smoke or pilot run reuses another experiment's task/scenario/fitness suite.
- **`tests/`:** Unit tests for the harness itself (path jail, grader, structural metrics, mock end-to-end run).
- **Strict exclusion:** Never commit journals, plans, internal design notes, or future-task roadmaps into this repo. Those live in the private `agent-decay-notes` repo.

## 2. North Star & Locked Design Invariants (Do Not Regress)
Every agent designing, developing, testing, or analyzing with this harness must preserve these core rules:
- **Black-box edge behavior is the sole gate:** Never gate on internal structure or component tests, and never compare paths on unspecified edge outputs — any behavior that matters belongs explicitly in the cumulative JSON acceptance suite.
- **Primary outcomes vs. supporting evidence:** Primary outcomes are external behavior, extension cost (`cost_usd`, cost-weighted tokens, iterations), and failure/regression risk (`regression_events`, MTTR — boot crashes never start MTTR). Structural/fitness metrics are supporting mechanistic evidence.
- **Honest, unjudged measurement:** Collect full task-by-task curves without pre-judged pass/fail labels; report nulls, stalls, and infrastructure errors transparently.

1. **Strict blind delivery:** `standing_brief.md`, optional path guides, and `task_N.md` must never mention future tasks, internal roadmap items, or acceptance scenarios.
2. **Path-jailed tools, no shell tool:** The agent only receives `list_files`, `search_text`, `read_file` (with optional `start_line`/`end_line`), `edit_file`, `write_file`, `delete_file` bound to `workspace.resolve()` (blocking `..`, absolute paths, `.git/`, and escaping symlinks), plus (when enabled per freeze) the neutral `smoke_check` tool (`py_compile` + `import` + `create_system()` only — reveals zero scenarios and runs zero unit tests).
3. **Local-only standalone git repo per run + main-only code export:** Each run keeps a standalone local `.git` repo on `main` under `agent-decay-runs/.workspaces/<experiment_id>/<path_id>/<run_id>` (gitignored, used strictly for per-task churn/diff tracking). After each task, `export_code_snapshot()` mirrors the clean files (no `.git`, `__pycache__`, `.pytest_cache`, `*.pyc`, `*.pyo`) into `agent-decay-runs/experiments/<experiment_id>/code/<path_id>/<run_id>/` on `main`. No run branches are created or pushed.
4. **No bytecode churn:** Seed `.gitignore` (`__pycache__/`, `*.pyc`, `*.pyo`, `.pytest_cache/`) in `chore: seed` and run the grader subprocess with `PYTHONDONTWRITEBYTECODE=1`.
5. **Reproducibility & immutable snapshots (enforced in code):** Log `harness_commit`, `harness_dirty`, `suite_id`, `branch_name` (`"main"`), and `thread_id` in every `run-log.jsonl` record. `harness/snapshot.py` writes an immutable `snapshot/` (`config.json`, `standing_brief.md`, optional `guides/<name>`, all prior + current `tasks/`, cumulative `scenarios/`, `fitness.json`) and fails loudly on any byte mismatch across runs under the same `experiment_id`. Use `--require-clean` for counted runs so dirty harness trees fail immediately; tag freezes as `freeze/<experiment_id>`.
6. **External black-box gate only:** Run `grader.py` in a fresh subprocess against active scenarios `01..N` (supporting `"supersedes"` strictly for intentional external behavior changes); enforce strict Python `int` checks (`type(v) is int`, rejecting `bool`/`float`).
7. **Auto-generated reports:** `harness/report.py` regenerates `experiments/<experiment_id>/README.md` (with clickable `code/<path_id>/<run_id>/` links, Mermaid `xychart-beta` charts, totals, full per-task table, and failure log) after each task while preserving `<!-- HUMAN_NOTES_START --> ... <!-- HUMAN_NOTES_END -->`.

## 3. Mandatory Pre-Push Security & Confidentiality Check
Before **every** `git push` (this is a public repo), scan staged/tracked files and **block the push** if any match is found:
- API keys, tokens, credentials, or `.env` files (`sk-`, `AIza`, `ghp_`, `gho_`, `PRIVATE KEY`, `Bearer `, hardcoded `*_API_KEY=`).
- Employer, proprietary, or confidential names / internal URLs.
- Personal local paths (`/home/<user>`, `/Users/<user>`) or committed binary bytecode (`.pyc`, `__pycache__/`).
- Private journals, plans, internal notes, or future-task roadmaps (those belong only in `agent-decay-notes`).

## 4. Verification
After any change, run:
```bash
uv run pytest tests/ -v
```
