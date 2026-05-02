# JobPilot Stealth Agent

## What this is

A headless micro-agent that autonomously navigates and completes job applications on Greenhouse-hosted job boards, exposed via a local REST API. Built as a 48-hour take-home for a stealth job-application platform team. The agent handles standard applicant fields, file uploads, and dynamic open-ended questions (via LLM), with human-like behavior to evade ATS bot detection. Modern ATS platforms deploy bot detection, dynamic DOMs, and honeypot fields to block automation; this project is the Greenhouse-specific submitter — one node in a future fleet of ATS adapters. It exposes a single endpoint, `POST /apply`, runs fully locally, and stops one click before "Submit" by default so a misfire against a real posting can't create a real application.

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                    # install dependencies
uv run playwright install chromium         # one-time browser install
cp .env.example .env                       # paste your Anthropic or OpenAI key
```

The Chromium install is required to run any tests, not just the live e2e
suite — the unit tests for `detect_platform` load fixture HTML into a real
Playwright Page so they exercise the same DOM API as production code.

## Run

```bash
uv run uvicorn src.api.main:app --reload   # API on :8000
bash scripts/try.sh                        # send a sample POST /apply
```

## Example request and response

<!-- TODO: fill in after spec 005 -->

## Status codes

<!-- TODO: fill in after spec 005 -->

## Design choices

<!-- TODO: fill in at hour 40+ -->

## What's been tested

<!-- TODO: fill in after specs 002 + 003 -->

## Non-goals

<!-- TODO: fill in at hour 40+ -->

## What I'd do with more time

<!-- TODO: fill in at hour 40+ -->
