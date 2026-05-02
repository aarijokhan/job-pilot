# Project Guide for Claude Code

## Quick context
JobPilot Stealth Agent — a FastAPI service that wraps a headless Playwright browser to fill Greenhouse job applications via `POST /apply`. Built as a 48-hour take-home.

For the full brief, see @specs/000-project-overview.md
For system layering and request lifecycle, see @docs/architecture.md
For accepted design trade-offs, see @docs/decisions/0001-tech-stack.md, @docs/decisions/0002-dry-run-default.md, and @docs/decisions/0003-greenhouse-platform-detection.md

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

## Greenhouse platforms (CLASSIC vs MODERN)
Greenhouse runs two job-application platforms in production. Both live behind `job-boards.greenhouse.io`; the same company can be on either. **Detect once on page load**, then dispatch — see ADR-0003.

- **Detection signal:** `data-discover="true"` on the `<form>` element, or `remix-css-*` classes anywhere on the page → MODERN. Otherwise CLASSIC.
- **MODERN is the future — treat it as the default.** Spec 001's e2e target (Modern Health) is on the modern platform.
- **Text inputs.** CLASSIC: `page.fill(sel, value)` works. MODERN (Remix/React): `fill()` sets the DOM `value` but does NOT commit React state, so the form will not submit. Use `locator.click()` → `press_sequentially(value, delay=20)` → `keyboard.press("Tab")` instead. Tab is required to fire the onBlur handlers React validates against.
- **Dropdowns.** CLASSIC has native `<select>` — use `select_option(value=...)`. MODERN uses `react-select` comboboxes (`role="combobox"`) — you cannot `select_option` them. Pattern: click the trigger to open, type to filter, press `Enter` (or click the option). Test via `getByRole("combobox")` + keyboard.
- **Phone field (MODERN).** Uses the `intl-tel-input` library: a separate country-code combobox renders BEFORE the number input. Default is `+1`/US, which is usually fine. If a non-US number is needed, drive the country combobox first (combobox pattern above), then type the digits into the adjacent input. The number input still validates on blur, so Tab after typing.

## Gotchas
- Some sample URLs (Playlist, Instacart, Tucows) embed Greenhouse in an iframe via `?gh_jid=`. Detect this and switch to the iframe context before any selectors run.
- The EU subdomain (`job-boards.eu.greenhouse.io`) and legacy `boards.greenhouse.io` both exist. Match the family, don't hardcode.
- File uploads: use `locator('input[type="file"]').set_input_files(path)`. Never simulate drag-and-drop or click the styled "Attach" button. Same on both platforms.
- EEO / demographic dropdowns: ALWAYS select "Decline to self-identify". Never autofill protected-class data. See ADR-0002. On MODERN, this is a combobox (see platform section above).
- Honeypots: skip any input with `display:none`, `visibility:hidden`, `tabindex=-1`, off-screen position, or duplicate-semantic name (e.g., a second `email` field when one is already present).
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

## Git commit conventions

Every commit should be a single coherent unit a reviewer would expect to see in one PR. If the summary line needs more than one verb, split the commit.

**Format:**
- First line: `<type>(<scope>): <short summary>` — under 72 chars, imperative mood
- Blank line
- Body: explain the *why*, not just the *what*. The diff already shows what changed. Skip the body for trivial commits (typos, formatting); use it for anything load-bearing.

**Types:**
- `feat:` — new functionality
- `fix:` — bug fix
- `docs:` — documentation only (specs, ADRs, README, CLAUDE.md)
- `test:` — adding or modifying tests
- `chore:` — tooling, dependencies, scaffolding, no production code change
- `refactor:` — code change that neither adds features nor fixes bugs

**Scope (optional but encouraged):** the area of the codebase, e.g. `(api)`, `(adapter)`, `(orchestrator)`, `(spec)`, `(adr-0003)`.

**Rules:**
- Spec files commit separately from the code that implements them. The sequence "docs(spec): write spec NNN" → "feat: implement spec NNN" demonstrates spec-driven development in the history.
- ADRs commit separately from the code they justify. Same reason.
- Never commit experimental code that didn't ship. Use `git stash` or branches. The history shows what was built, not every dead end.
- Never commit `.env`, `__pycache__/`, `.DS_Store`, or anything in `artifacts/` other than `.gitkeep`.
- Don't auto-commit. Always wait for me to say "commit this" or similar before running `git commit`.

**Workflow when I ask you to commit work:**
1. `git status` first — show me what's about to be committed.
2. If there's more than one logical unit in the staged changes, propose a sequence of commits and wait for approval.
3. After commit, run `git log --oneline -5` so I can verify the message rendered correctly.
