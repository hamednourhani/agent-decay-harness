# `agent-decay-harness`

> [!WARNING]
> **Deprecated and frozen.** This repository is the original one-off runner for `exp01-b2b-py` and is kept untouched so earlier posts and numbers stay reproducible. For new work, use:
> - [`agenttrial`](https://github.com/hamednourhani/agenttrial) - the reusable experiment runner
> - [`agenttrial-suites`](https://github.com/hamednourhani/agenttrial-suites) - standalone benchmark suites (including `codebase-decay-b2b-retail-py`)
> - [`agenttrial-runs`](https://github.com/hamednourhani/agenttrial-runs) - published runs and outputs for new experiments

Reusable experiment harness for evaluating AI coding agents under **strict workspace isolation**, **blind sequential task delivery**, and **external black-box acceptance gating**.

## Repository Layout

- **`harness/`** — Shared engine reused across experiments:
  - `config.py` — `RunConfig` scoping (`experiment_id`, `suite_id`, `path_id`, `run_id`, `task_id`, `provider`, `model`)
  - `workspace.py` — Standalone per-run git repo materializer (`<experiment_id>/<path_id>/<run_id>`) with seeded `.gitignore`
  - `tools.py` — Path-jailed LangChain file tools (`list_files`, `search_text`, `read_file` with line ranges, surgical `edit_file`, `write_file`, `delete_file`; **no shell tool**)
  - `grader.py` — Isolated subprocess black-box acceptance runner (`PYTHONDONTWRITEBYTECODE=1`, strict `type(v) is int`)
  - `metrics.py` — Non-gating structural metrics, duplication, private-access checks, and executable fitness functions
  - `agent.py` — LangGraph `create_react_agent` fix-and-verify loop with per-iteration failure/fitness history and `harness_commit` logging
  - `cli.py` — CLI entrypoint
- **`experiments/<experiment_id>/{tasks,scenarios}/`** — Per-experiment blind prompts and frozen language-neutral JSON acceptance scenarios.
- **`tests/test_harness.py`** — Unit tests for path-jail security, grading, structural/fitness metrics, provider guards, and multi-iteration failure logging.

## Quickstart

```bash
uv sync
uv run pytest tests/ -v
```

### Offline mock check
```bash
uv run python -m harness.cli \
  --experiment exp01-b2b-py-mock \
  --suite exp01-b2b-py \
  --path path-b \
  --run run-01 \
  --task task_01 \
  --mock
```

### Live run (DeepSeek default)
```bash
export DEEPSEEK_API_KEY=...
uv run python -m harness.cli \
  --experiment exp01-b2b-py \
  --path path-b \
  --run run-01 \
  --task task_01 \
  --provider deepseek \
  --model deepseek-flash
```

Optional providers (explicit flag required, no automatic fallback): `--provider google` (`GEMINI_API_KEY` / `GOOGLE_API_KEY`) and `--provider openrouter` (`OPENROUTER_API_KEY`).

## Isolation & Reproducibility

- Each run operates in its own standalone git repo under `agent-decay-runs/.workspaces/<experiment_id>/<path_id>/<run_id>` on branch `<experiment_id>/<path_id>/<run_id>`.
- No shell tool is exposed; all file tools reject `..`, absolute paths, `.git/`, and escaping symlinks.
- Only the current task prompt, standing brief, and optional path guide are shown to the agent; acceptance scenarios remain outside the workspace.
- Tag finalized experiment versions as `freeze/<experiment_id>`; every `run-log.jsonl` record logs `harness_commit`, `suite_id`, `branch_name`, `provider`, and `model`.
