# Agent Instructions — `agent-decay-harness`

Public, reusable experiment runner for evaluating AI coding agents under strict isolation and black-box acceptance gating.

## 1. Repository Scope
- **`harness/` (shared engine):** Reusable across all experiments (`config.py`, `workspace.py`, `tools.py`, `grader.py`, `metrics.py`, `agent.py`, `cli.py`). Keep it experiment-agnostic so runs are comparable across models, guides, and future languages.
- **`experiments/<experiment_id>/{tasks,scenarios}/` (experiment payload):** Per-experiment blind task prompts and frozen language-neutral JSON acceptance scenarios. Use `--suite <suite_id>` when a smoke or pilot run reuses another experiment's task/scenario suite.
- **`tests/`:** Unit tests for the harness itself (path jail, grader, structural metrics, mock end-to-end run).
- **Strict exclusion:** Never commit journals, plans, internal design notes, or future-task roadmaps into this repo. Those live in the private `agent-decay-notes` repo.

## 2. Locked Design Invariants (Do Not Regress)
1. **Strict blind delivery:** `standing_brief.md`, optional path guides, and `task_N.md` must never mention future tasks, internal roadmap items, or acceptance scenarios.
2. **Path-jailed tools, no shell tool:** The agent only receives `list_files`, `read_file`, `write_file`, and `delete_file` bound to `workspace.resolve()` (blocking `..`, absolute paths, `.git/`, and escaping symlinks).
3. **Standalone git repo per run (not `git worktree`):** Each run initializes its own `.git` repo under `agent-decay-runs/.workspaces/<experiment_id>/<path_id>/<run_id>` on branch `<experiment_id>/<path_id>/<run_id>` so paths never share `.git/refs`.
4. **No bytecode churn:** Seed `.gitignore` (`__pycache__/`, `*.pyc`, `*.pyo`, `.pytest_cache/`) in `chore: seed` and run the grader subprocess with `PYTHONDONTWRITEBYTECODE=1`.
5. **Reproducibility:** Log `harness_commit`, `suite_id`, `branch_name`, and `thread_id` in every `run-log.jsonl` record. Before a counted run, tag the repo with `freeze/<experiment_id>`.
6. **External black-box gate only:** Run `grader.py` in a fresh subprocess against scenarios `01..N`; enforce strict Python `int` checks (`type(v) is int`, rejecting `bool`/`float`).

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
