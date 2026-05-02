# Spec 001: API skeleton + happy path

**Status:** Draft
**Phase:** 1 of 6 (per `specs/000-project-overview.md`)

## Problem
We need a minimal end-to-end vertical slice: HTTP request comes in → browser opens → fills a known set of fields on one specific real Greenhouse form → returns a structured response. No stealth patches, no LLM, no iframe handling, no error categorization yet — just proof the spine works. Everything else is added in subsequent specs.

## Goals
- `POST /apply` accepts an `ApplyRequest` (job_url, applicant, resume_path, dry_run=true)
- Returns an `ApplyResponse` with status, run_id, stopped_at, fields_filled, duration_ms, screenshot_path
- Fills `first_name`, `last_name`, `email`, `phone` on the **Thumbtack** sample URL specifically
- Uploads the resume PDF
- Stops one click before submit
- Saves a final screenshot to `artifacts/{run_id}/final.png`
- Returns 200 on success

## Non-goals
- Stealth patches (deferred to Spec 004)
- LLM-driven question answering (Spec 003)
- iframe-embedded forms (Spec 002)
- EU and legacy URL variants (Spec 002)
- Error code mapping beyond 200 / 500 (Spec 005)
- Concurrency
- Custom dropdowns or location autocomplete
- Honeypot detection
- EEO section handling

## Proposed design

### Files to create
- `pyproject.toml` — uv project, deps: fastapi, uvicorn, playwright, pydantic, structlog, python-dotenv, pytest, pytest-asyncio, ruff, mypy
- `src/api/main.py` — FastAPI app, lifespan that starts/stops a Playwright instance, exception handler shell
- `src/api/schemas.py` — `Applicant`, `ApplyRequest`, `ApplyResponse` Pydantic models
- `src/agent/orchestrator.py` — `async def apply(request: ApplyRequest) -> ApplyResponse`
- `src/agent/browser.py` — `async def new_context(playwright) -> BrowserContext` (no stealth yet)
- `src/agent/logger.py` — structlog setup, run-scoped logger factory
- `src/adapters/greenhouse.py` — `fill_basic_fields(page, applicant)` and `upload_resume(page, path)`
- `src/exceptions.py` — `AgentError(Exception)` base class
- `src/config.py` — Pydantic Settings, loads `.env`
- `scripts/try.sh` — sample curl
- `examples/sample_resume.pdf` — placeholder (any 1-page PDF)
- `examples/payload.json` — sample request body

### API shape
```json
POST /apply
{
  "job_url": "https://job-boards.greenhouse.io/thumbtack/jobs/7746391",
  "applicant": {
    "first_name": "Jane",
    "last_name": "Doe",
    "email": "jane@example.com",
    "phone": "+15551234567"
  },
  "resume_path": "./examples/sample_resume.pdf",
  "dry_run": true
}
```

### Response shape
```json
200 OK
{
  "status": "success",
  "run_id": "01HQ8...",
  "stopped_at": "pre_submit",
  "fields_filled": 4,
  "questions_answered": 0,
  "duration_ms": 12453,
  "screenshot_path": "artifacts/01HQ8.../final.png"
}
```

## Edge cases (this phase only)
- Resume file path doesn't exist → raise `AgentError`, return 500 (we'll make this a proper 400 in Spec 005)
- URL is not a Greenhouse domain → log warning, attempt anyway (strict validation comes in Spec 005)
- Playwright timeout → 500 with run_id in body so reviewer can inspect `artifacts/`

## Test plan
- Unit: Pydantic validation for `ApplyRequest` (missing fields, bad email, bad URL)
- Manual E2E: run `bash scripts/try.sh` against the Thumbtack URL, verify screenshot shows filled form

## Open questions
- [ ] Use FastAPI `lifespan` to share one Playwright instance across requests, or launch per-request? → Lifespan; faster, fine for v1.
- [ ] ULID vs UUID4 for `run_id`? → ULID, sortable by time which helps when scanning `artifacts/` directory.

## Implementation note
- The original target URL (Thumbtack jid 7746391) was closed by 2026-05-02 — Greenhouse redirects to `?error=true`. Replaced with `https://job-boards.greenhouse.io/modernhealth/jobs/8465250002`. Greenhouse selectors verified identical (`#first_name`, `#last_name`, `#email`, `#phone`, single `input[type="file"]`).

---

After this spec is implemented, the next spec (`002-form-shapes.md`) extends the adapter to handle the iframe-embedded URLs (Playlist, Instacart, Tucows) and the EU subdomain.
