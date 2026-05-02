# Architecture

## High-level flow

```
Client (curl / Postman / Thunder Client)
   │
   ▼
┌──────────────────┐
│ FastAPI /apply   │  Validates payload (Pydantic)
│ src/api/main.py  │  Maps AgentError → HTTP status code
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│  Orchestrator    │  Owns the workflow: navigate → detect → fill → upload → answer → stop.
│ src/agent/       │  Only module that knows the order of steps.
│  orchestrator.py │
└────────┬─────────┘
         │
    ┌────┼─────────────────┬──────────────┬─────────────┐
    ▼    ▼                 ▼              ▼             ▼
┌────────────┐  ┌─────────────────┐  ┌────────────┐  ┌──────────┐  ┌──────────┐
│ Browser    │  │ GH Adapter      │  │ Human      │  │ LLM      │  │ Logger   │
│ Factory    │  │ src/adapters/   │  │ Behavior   │  │ Client   │  │ +        │
│ (stealth   │  │  greenhouse.py  │  │ src/agent/ │  │ src/     │  │ artifacts│
│  context)  │  │ Selectors,      │  │  human.py  │  │  agent/  │  │          │
│ src/agent/ │  │ iframe switch,  │  │ Delays,    │  │   llm.py │  │          │
│  browser.py│  │ form-shape      │  │ jitter,    │  │ Prompt + │  │          │
│            │  │ detection       │  │ mouse moves│  │  cache   │  │          │
└────────────┘  └─────────────────┘  └────────────┘  └──────────┘  └──────────┘
```

## Layers

- **API (`src/api/`)** — HTTP entry. Validates input, calls orchestrator, formats response. No browser logic, no business rules.
- **Orchestrator (`src/agent/orchestrator.py`)** — The workflow. The only module that knows the order of steps. Pure async function: `apply(request) -> ApplyResponse`.
- **Browser factory (`src/agent/browser.py`)** — Builds a Playwright context with stealth patches, viewport, locale, user-agent. Returns an async context manager.
- **Adapter (`src/adapters/greenhouse.py`)** — Site-specific selectors and form-shape detection. The only module that knows about Greenhouse's HTML. Adding a new ATS later means a new adapter file, no changes to the orchestrator.
- **Human behavior (`src/agent/human.py`)** — Wraps every interaction (`type`, `click`, `select`, `upload`) with randomized delays and rough mouse moves. Other modules never call Playwright actions directly. Tightening or loosening anti-detection is one module.
- **LLM client (`src/agent/llm.py`)** — Provider-agnostic interface. Builds prompts, calls Anthropic or OpenAI based on env config, caches results keyed on `(question_hash, applicant_hash)`.
- **Logger (`src/agent/logger.py`)** — Structlog setup. Every step logs `{run_id, step, status, duration_ms}`. On failure, captures screenshot + HTML dump to `artifacts/{run_id}/`.

## Why this layering?

The take-home explicitly evaluates "modular infrastructure." The boundaries are designed so:

- Adding a new ATS (Lever, Workday) is a new adapter file. The orchestrator doesn't change.
- Swapping the LLM provider is one env var. No code changes.
- Tuning anti-detection delays is one module, not scattered timing calls.
- The API layer can be swapped (gRPC, queue worker) without touching the agent.

## Request lifecycle

1. POST hits FastAPI → Pydantic validates → handler dispatches to orchestrator with a fresh `run_id` (ULID).
2. Orchestrator opens a stealth-patched browser context.
3. Adapter detects URL family (direct `job-boards.greenhouse.io`, iframe-embed via `?gh_jid=`, EU subdomain, legacy `boards.greenhouse.io`). Switches frame if needed.
4. Adapter enumerates form fields, returns a structured `FormShape`.
5. Orchestrator maps `FormShape` → applicant payload, fills via human-behavior wrapper.
6. Adapter detects file upload input → orchestrator calls `set_input_files` directly on the underlying `<input type="file">`.
7. Adapter detects open-ended textareas/long inputs → orchestrator asks LLM client for an answer (length-capped per question type) → injects via human typing.
8. EEO section detected → orchestrator selects "Decline to self-identify".
9. Stop at pre-submit (default) or click submit if `dry_run=false`.
10. Capture final screenshot, return `ApplyResponse`.

## Failure modes → status codes

| Code | Cause | Body fields |
|---|---|---|
| 200 | Reached pre-submit (or submitted if `dry_run=false`) | `status=success`, `stopped_at`, `fields_filled`, `questions_answered`, `duration_ms`, `screenshot_path` |
| 400 | Bad payload, malformed URL, non-Greenhouse domain, missing resume file | `error=bad_request`, `reason` |
| 422 | A required field couldn't be mapped from payload | `error=field_not_found`, `field`, `selector` |
| 503 | Cloudflare / Turnstile / honeypot detected | `error=bot_blocked`, `signal` (which detection fired) |
| 500 | Unexpected (Playwright timeout, LLM error, anything uncaught) | `error=internal`, `run_id` (so reviewer can inspect `artifacts/{run_id}/`) |

The API never returns a generic error. Every non-200 response says *what* went wrong and *how to inspect it*.
