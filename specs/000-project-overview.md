# Spec 000: Project Overview — JobPilot Stealth Agent

**Status:** Approved
**Date:** 2026-05-02

## What this is
A headless micro-agent that autonomously navigates and completes job applications on Greenhouse-hosted job boards, exposed via a local REST API. Built as a 48-hour take-home for a stealth job-application platform team. The agent handles standard applicant fields, file uploads, and dynamic open-ended questions (via LLM), with human-like behavior to evade ATS bot detection.

## Problem
Modern ATS platforms (Greenhouse, Lever, Workday) deploy bot detection, dynamic DOMs, and honeypot fields to block automation. The parent product (JobPilot) needs a per-ATS execution layer that fills applications reliably without getting blocked. This project is the Greenhouse-specific submitter — one node in a future fleet of ATS adapters.

## Goals (v1)
- Expose `POST /apply` accepting `{ job_url, applicant, resume_path, dry_run }` as JSON
- Successfully fill standard fields (name, email, phone, location, LinkedIn, etc.) on the live Greenhouse forms in the take-home's sample list
- Upload a local PDF resume to the application form
- Detect at least one open-ended question, generate an answer via LLM, inject it into the correct field
- Stop one click before "Submit" by default (`dry_run=true`)
- Return a structured JSON response with success/failure and granular reasons
- Include a Loom video demonstrating end-to-end flow against a sample URL
- Run fully locally with documented setup; reviewer supplies their own LLM API key

## Non-goals
*The most important section in this spec — these are the things this project is explicitly NOT doing, even though they are tempting.*

- Multi-ATS support (Lever, Workday, Ashby) — Greenhouse only
- Bypassing interactive Cloudflare or hCaptcha challenges — return 503 with reason and stop
- Auto-filling EEO / demographic / protected-class questions — always select "Decline to self-identify"
- Submitting to live (real) job postings without explicit `dry_run=false`
- A queue, database, or persistent application history — single-shot per request
- A frontend, dashboard, or admin UI
- Proxies, residential IPs, or fingerprint randomization — not needed for Greenhouse
- LLM-driven browser navigation (browser-use, etc.) — see ADR-0001
- Resume-PDF parsing for autofilling fields beyond the JSON payload (stretch only)
- Concurrency / parallel applies — single-threaded; future design noted in README
- Production-grade observability (Prometheus, Sentry, OTEL) — structured logs to disk only
- Authentication on the API — local-only

## Success criteria
The agent runs against any 4 of the take-home's sample Greenhouse URLs (covering at least: direct `job-boards.greenhouse.io`, iframe-embedded via `?gh_jid=`, and the EU subdomain) and reaches the pre-submit state in under 60 seconds per application, returning a `200` with structured metadata. Each failure mode returns the appropriate status code (`400` / `422` / `503` / `500`) with a machine-readable reason.

## Users
- Direct: the take-home reviewers (Allan, Ziad, and team)
- Indirect: future engineers who'd extend this with adapters for other ATS platforms

## Constraints
- 48 hours from receipt of brief (received 2026-05-02)
- Must run locally on reviewer machines (no hosted services)
- Reviewers will pass their own LLM API keys via `.env`
- Must include a Loom demo video (max 2 min) showing curl/Postman → headless browser → success response
- Source code on GitHub with a clear README

## Assumptions
- Reviewers have Python 3.11+ and can run `pip install` and `playwright install`
- Reviewers have an Anthropic or OpenAI API key
- Sample job postings remain live and unchanged during the review window
- Greenhouse's `job-boards.greenhouse.io` DOM is stable across the sample list
- Reviewers will not actually submit applications during review — `dry_run=true` is the default

## Out of scope (for now, but probable next iterations)
- Lever, Workday, Ashby, SmartRecruiters adapters
- Browser pool for concurrent `/apply` calls
- A web UI or job-search dashboard
- Queue + retry orchestration
- Observability stack (Prom, Sentry)
- Resume content extraction for richer LLM context

## Open questions
- [ ] Will any sample posting be behind Cloudflare? Detect at runtime; fail-fast 503 if so.
- [ ] Default LLM model — Claude Haiku for cost. Make configurable via env.
- [ ] Should the demo show submission, or just pre-submit? Pre-submit on a live posting is safer; record `dry_run=false` against a personal Greenhouse trial board only.
- [ ] How to handle markdown resumes? Convert to PDF on the fly, or render to HTML and upload? Decide in Spec 002. Greenhouse only accepts PDF/DOC/DOCX uploads, so a markdown payload needs conversion somewhere — most likely a markdown → HTML → PDF step (e.g. weasyprint or markdown-pdf).
