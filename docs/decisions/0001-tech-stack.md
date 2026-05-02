# ADR 0001: Python + FastAPI + Playwright (deterministic selectors)

**Status:** Accepted
**Date:** 2026-05-02

## Context
The take-home spec is language-agnostic and lists Playwright, Puppeteer, browser-use, and LangChain as candidate frameworks. Need to pick a stack inside 48 hours that maximizes execution speed and minimizes integration friction across browser automation, an HTTP API, and LLM SDKs.

## Decision
- **Python 3.11** as the language
- **FastAPI + Uvicorn** for the API
- **Playwright (async API)** for browser automation
- **playwright-stealth** for anti-detection patches
- **Anthropic SDK** as the default LLM client (Claude Haiku for cost), OpenAI SDK as a configurable alternate
- **Deterministic selectors** in a Greenhouse adapter, NOT LLM-driven navigation

## Alternatives considered

- **TypeScript + Express + Playwright.** Equally valid and would give a single-language stack. Rejected on personal-fluency grounds; Pydantic validation and `pdfplumber` are slightly more polished than their JS equivalents. The architecture would be identical.
- **Puppeteer (Node).** Older API, no advantage over Playwright in 2026.
- **Selenium.** More detectable, slower, weaker auto-waiting. Rejected.
- **`browser-use` / LLM-driven navigation.** Tempting because it sounds impressive in a take-home and could in theory generalize across ATS platforms. Rejected for three reasons: (1) Greenhouse forms are highly structured and stable, so deterministic selectors are faster and more reliable; (2) LLM navigation is non-deterministic — the demo video can't be trusted to repeat; (3) the spec only requires the LLM for open-ended *questions*, not for *navigation*. Reaching for the simplest tool that works is the senior signal.

## Consequences
- **Positive:** Fast iteration, mature LLM SDKs, strong typing via Pydantic, Playwright's iframe handling is exactly what the sample URLs (Playlist, Instacart, Tucows) need.
- **Negative:** Reviewers must have Python 3.11 installed. Locked into Python's async model for any future concurrency work.
- **Lock-in:** Adding a new ATS requires writing a new adapter (selectors + form-shape detection). This is the *intended* lock-in — modularity at the adapter boundary.
