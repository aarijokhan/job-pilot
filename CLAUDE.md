# Project Guide for Claude Code

## Quick context
JobPilot Stealth Agent — a FastAPI service that wraps a headless Playwright browser to fill Greenhouse job applications via `POST /apply`. Built as a 48-hour take-home.

For the full brief, see @specs/000-project-overview.md
For system layering and request lifecycle, see @docs/architecture.md
For accepted design trade-offs, see @docs/decisions/0001-tech-stack.md and @docs/decisions/0002-dry-run-default.md

## Tech stack
- Python 3.11+
- FastAPI + Uvicorn
- Playwright (async) + playwright-stealth
- Anthropic SDK (default) or OpenAI SDK (configurable via env)
- Pydantic v2 for validation
- structlog for logging
- tenacity for retries
- pytest + pytest-asyncio for tests
- uv (preferred) or pip for package management

## Commands
```bash
uv sync                                    # install dependencies
uv run playwright install chromium         # one-time browser install
uv run uvicorn src.api.main:app --reload   # run the API on :8000
uv run pytest                              # all tests
uv run pytest -m "not e2e"                 # skip live-network tests
uv run ruff check src tests                # lint
uv run mypy src                            # typecheck
bash scripts/try.sh                        # send a sample POST /apply
```
**Always run `pytest -m "not e2e"` and `mypy src` before claiming a task is done.**

## Project structure
- `src/api/` — FastAPI app, routes, Pydantic schemas. No browser logic here.
- `src/agent/` — Orchestrator, browser factory, human-behavior helpers, LLM client, logger.
- `src/adapters/greenhouse.py` — Greenhouse-specific selectors and form-shape detection. The only module that knows Greenhouse HTML.
- `src/exceptions.py` — Domain errors (`AgentError` base; `BotBlocked`, `FieldNotFound`, `LLMError`).
- `src/config.py` — Env-loaded settings via Pydantic Settings.
- `tests/{unit,integration,e2e}/` — Tests, with `e2e` marked for live-network only.
- `tests/fixtures/` — Sample resumes, payloads, saved Greenhouse HTML snapshots.
- `artifacts/` — Per-run screenshots, HTML dumps, logs (gitignored).
- `scripts/try.sh` — Sample curl invocation for manual testing.
- `specs/` — Per-feature specs. Read the relevant one before implementing.
- `docs/` — Architecture and ADRs. Loaded via @import above.

## Conventions
- Async everything in `src/agent/` and `src/api/`.
- Every Playwright interaction goes through `src/agent/human.py` for delays/jitter — never call `page.fill` or `page.click` directly outside that module.
- Selectors live in `src/adapters/greenhouse.py` only — never hardcode them elsewhere.
- All exceptions raised inside the agent are subclasses of `AgentError` in `src/exceptions.py`.
- Map exceptions to HTTP status codes in FastAPI exception handlers, not at call sites.
- Pydantic schemas: snake_case field names, no aliases unless input requires.
- Log every step with `{run_id, step, status, duration_ms}` — see `src/agent/logger.py`.
- On any failure: capture screenshot and HTML to `artifacts/{run_id}/` before raising.

## Gotchas
- Some sample URLs (Playlist, Instacart, Tucows) embed Greenhouse in an iframe via `?gh_jid=`. Detect this and switch to the iframe context before any selectors run.
- The EU subdomain (`job-boards.eu.greenhouse.io`) and legacy `boards.greenhouse.io` both exist. Match the family, don't hardcode.
- File uploads: use `locator('input[type="file"]').set_input_files(path)`. Never simulate drag-and-drop or click the styled "Attach" button.
- EEO / demographic dropdowns: ALWAYS select "Decline to self-identify". Never autofill protected-class data. See ADR-0002.
- Honeypots: skip any input with `display:none`, `visibility:hidden`, `tabindex=-1`, off-screen position, or duplicate-semantic name (e.g., a second `email` field when one is already present).
- Phone fields validate on blur — type, then `Tab`, then check for error.
- LLM answers must be length-capped in the prompt (~120 words for "why us", ~200 for technical). Un-capped answers run 600+ words.
- `dry_run` defaults to `true` and stops at the submit button. Never flip the default in code. See ADR-0002.

## Workflow
1. For any feature, read its `specs/NNN-name.md` before writing code.
2. For non-trivial work, enter plan mode (Shift+Tab twice). Produce a plan listing files you'll touch and assumptions, wait for approval before editing.
3. Make the smallest diff that works. Don't refactor unrelated modules.
4. Update or write tests for any logic change. Use `tests/fixtures/` HTML snapshots so adapter tests don't need network.
5. Run `pytest -m "not e2e"` and `mypy src` before saying done.
6. Never commit `.env`, API keys, or `artifacts/` contents.
7. Never set `dry_run=false` against any URL in the take-home's sample list.
