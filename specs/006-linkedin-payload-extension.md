# Spec 006: LinkedIn URL payload extension — closing the brief's standard-fields contract

**Status:** Draft
**Phase:** 6 of 6 (per `specs/000-project-overview.md`)

## Problem
The take-home brief lists `LinkedIn` as a "standard applicant field" alongside name / email / phone / location. The `Applicant` schema in `src/api/schemas.py` carries the first four but omits LinkedIn, so every form in the verified set that exposes a LinkedIn URL input — confirmed for Modern Health (spec 003 gate 2), likely for Tucows + Transcarent — leaves the field blank. A reviewer running the demo against Modern Health sees an empty LinkedIn input on the screenshot and can reasonably ask: "if name / email / phone / location are filled and LinkedIn isn't, what's the difference?"

This is the last visible gap in the standard-fields contract before README + Loom. Spec 005 listed it under "What I'd do with more time" along with `custom_answers` and `home_address`; spec 006 promotes LinkedIn out of that list because it's the cheap brief-explicit one — the schema already pulls it from a single string in the payload, and shape-aware dispatch from spec 005 routes it without new infrastructure.

It's also the first live caller of spec 005's `detect_widget_shape` text_input branch. Valtech eligibility was the would-be caller and was correctly deferred at gate 4 (semantic-shape mismatch — `work_authorization` couldn't authoritatively answer Singapore eligibility), leaving the dispatch infrastructure shipped-but-uncalled. LinkedIn URL has the inverse property: a payload-fillable string semantically aligned with what the form asks for.

## Goals
- **Schema.** Add `linkedin_url: HttpUrl | None = None` to `Applicant`. Strict at request validation (rejects partial URLs and non-URL strings); matches `email: EmailStr` strictness for a "standard field" contract.
- **Adapter.** Add `"linkedin_url": r"linkedin"` to `LABELED_QUESTION_FIELDS`. Case-insensitive substring match against labels — covers "LinkedIn URL", "LinkedIn Profile", "LinkedIn", and similar phrasings. Shape-aware dispatch routes to the `text_input` branch automatically; no new code in the dispatcher.
- **Dispatch loop value coercion.** The current loop annotates `value: str | None`. After spec 006, `getattr(applicant, "linkedin_url")` returns a Pydantic `Url` object, not `str`. Loosen the local annotation to `str | HttpUrl | None` and convert to `str` at the type-into site. **Verify mypy-clean at gate 2** — Pydantic v2's `HttpUrl` is `pydantic_core.Url` under the hood and has had typing edge cases historically. If `str | HttpUrl | None` doesn't pass mypy, fallbacks (in order of preference): explicit `cast(str, ...)`; broaden to `object | None` with a runtime check; accept `Any | None`. Don't assume the simple annotation works without checking.
- **`OPEN_QUESTION_EXCLUSIONS` audit.** No change. The existing `[id*="linkedin"]` and `[name*="linkedin"]` entries stay. After spec 006, `fill_standard_fields` is the primary fill path for LinkedIn; the open-question exclusion remains as belt-and-suspenders against a hypothetical future LinkedIn-as-textarea variant. The fixture's `linkedin_url not in ids` assertion still holds (and now serves a documentation role rather than a functional gate, since the open-question candidate query is textareas-only and the fixture's element is an `<input>`).
- **Sample payload.** Add `"linkedin_url": "https://www.linkedin.com/in/jane-doe"` to `examples/payload.json`.
- **Unit tests.** Extend `tests/unit/test_widget_shape_dispatch.py` with a LinkedIn-label → text_input dispatch test (one labeled `<input>` for "LinkedIn URL"; assert the value gets typed). Extend `tests/unit/test_schemas.py` with a `HttpUrl` strictness case (`linkedin_url="linkedin.com/in/jane"` raises `ValidationError`).
- **E2E.** Update `test_modernhealth_happy_path.py`: payload gains `linkedin_url`, assertion bumps 9 → 10. Tucows / Transcarent / Valtech updated **only** if gate-1 inspection confirms a LinkedIn input on each form.

## Non-goals
- **Other social profiles** (GitHub, Twitter, personal website). Each would be its own payload field with its own label regex; out of scope for spec 006.
- **LinkedIn URL canonicalization.** The payload's URL string is typed verbatim (modulo Pydantic's trailing-slash normalization). The agent does NOT scrub `?utm_*` params, expand short URLs, or coerce mobile-host URLs to desktop-host URLs.
- **Schema split for `work_authorization`.** Still parked under "What I'd do with more time" per spec 005 gate-4 finding.
- **`custom_answers` payload extension.** README scope.
- **`home_address` payload extension.** README scope.
- **LinkedIn presence as a required field.** `linkedin_url: HttpUrl | None = None` — payload owners can omit it and the agent skips silently per the existing fill-conditionally rule.
- **Activating the Classic `native_select` branch of shape-aware dispatch.** Still fixture-only verified. LinkedIn is universally a text input across the verified set.

## Proposed design

> **Note on line numbers.** Symbols below are referenced by name. Line numbers drift across commits — locate by symbol.

### Files to modify
- **`src/api/schemas.py`** — `Applicant` gains `linkedin_url: HttpUrl | None = None`.
- **`src/adapters/greenhouse.py`** — `LABELED_QUESTION_FIELDS` gains `"linkedin_url": r"linkedin"`. The dispatch loop in `fill_standard_fields` loosens its local `value` annotation from `str | None` to `str | HttpUrl | None` and stringifies (`str(value)`) before passing to the typing helpers.
- **`examples/payload.json`** — add `"linkedin_url": "https://www.linkedin.com/in/jane-doe"`.
- **`tests/unit/test_widget_shape_dispatch.py`** — add a LinkedIn-label dispatch test using the same fixture-driven pattern as the eligibility test. (Decision: extend the existing file rather than add a new `test_linkedin_dispatch.py` — same shape, same fixture pattern; a sibling file would just mean another Chromium boot.)
- **`tests/unit/test_schemas.py`** — add an `HttpUrl` strictness case asserting that `linkedin_url="linkedin.com/in/jane"` (no scheme) raises `ValidationError`.
- **`tests/e2e/test_modernhealth_happy_path.py`** — payload gains `linkedin_url`, comment updated, assertion 9 → 10.
- **`tests/e2e/test_iframe_embedded_dry_run.py`** (Tucows) — payload + assertion updated **only if** gate-1 inspection confirms a LinkedIn input.
- **`tests/e2e/test_legacy_domain_dry_run.py`** (Transcarent) — same conditional.
- **`tests/e2e/test_eu_subdomain_dry_run.py`** (Valtech) — same conditional.

### Files NOT to modify
- `OPEN_QUESTION_EXCLUSIONS` and `tests/fixtures/greenhouse_modern_open_questions.html` — the existing LinkedIn entries stay as belt-and-suspenders / documentation.
- `select_combobox`, `detect_widget_shape`, `_type_into` — no change. Spec 006 is a customer of spec 005's dispatch, not a refactor.

## Edge cases
- **Pydantic `HttpUrl` trailing-slash normalization.** `HttpUrl("https://linkedin.com/in/jane")` may stringify with a trailing slash. LinkedIn's canonical URLs typically don't have one. The agent types whatever `str(...)` produces; LinkedIn / Greenhouse server-side validation accepts both forms. Watchpoint, not a blocker.
- **Modern Health LinkedIn label phrasing.** Spec 003 gate 2 recorded "LinkedIn Profile (text URL)". The `r"linkedin"` substring matches. Verify exact phrasing at gate 1.
- **Multiple LinkedIn-shaped labels.** If a form has both "LinkedIn URL" and (hypothetically) "LinkedIn skills assessment", `get_by_label(...).first` resolves to the first match. The single `linkedin_url` payload field fills the first; a second goes unfilled. Acceptable for v1.
- **`linkedin_url` validates at request, not at type time.** A misconfigured payload returns 422 at `POST /apply` — the spec 005 `RequestValidationError` handler falls through to FastAPI's default 422 envelope (correct: this isn't a URL-allowlist failure). The agent never spins up a browser for an invalid LinkedIn URL.
- **Forms without a LinkedIn input.** Dispatch loop's `if await trigger.count() == 0: continue` is the existing fill-conditionally rule. LinkedIn skips silently if the form lacks the input.
- **LinkedIn input rendered as something other than `<input>`.** Default-safe-branch in `detect_widget_shape` returns `text_input` for unknown shapes, so the agent attempts `_type_into` regardless. Worst case: typing visibly misses on the screenshot — no silent failure.

## Implementation order (gates)
1. **Gate 1 — fresh live form inspection.** Open Modern Health, Tucows, Transcarent, Valtech in a headed browser, OR re-run the spec 003 gate-5 inspector script against each. Do NOT rely on existing `artifacts/` screenshots — old screenshots show what got filled, not every input present; unfilled fields may be off-screen, label phrasing can't be reliably read at thumbnail size, and form contents can shift between runs. Confirm: LinkedIn input presence, exact label phrasing, input shape (text vs URL vs other). Record findings under Implementation findings. Sets the e2e assertion bumps.
2. **Gate 2 — schema + dispatch + fixture-driven unit tests.** Pure code, no live network. Smallest diff first. Verify mypy clean here — including the dispatch-loop annotation change. If `str | HttpUrl | None` doesn't pass, apply the cast/broaden fallbacks documented in Goals before continuing.
3. **Gate 3 — sample payload update.** `examples/payload.json` gains `linkedin_url`. Spot-check via `bash scripts/try.sh` against Modern Health locally — the `try.sh` flow exercises the full request path including `HttpUrl` validation.
4. **Gate 4 — live verification gate (load-bearing eyeball gate).** `bash scripts/try.sh` against Modern Health. Verify the screenshot shows the LinkedIn input filled with the payload URL. Pause for user OK before proceeding. Modern Health is the most-used demo form; if LinkedIn fills cleanly here, the dispatch works.
5. **Gate 5 — e2e assertion bumps.** Modern Health 9 → 10. Tucows / Transcarent / Valtech updated based on gate-1 findings.
6. **Gate 6 — final regression.** `uv run pytest -m "not e2e"` and `uv run mypy src` clean before claiming done.

## Test plan
- **Unit:** extended `test_widget_shape_dispatch.py` (LinkedIn dispatch path), extended `test_schemas.py` (`HttpUrl` strictness).
- **Manual E2E:** gate 4 — Modern Health screenshot showing LinkedIn filled.
- **Automated E2E:** Modern Health bumps to 10. Tucows / Transcarent / Valtech per gate-1 findings.
- **Regression:** `pytest -m "not e2e"` and `mypy src` clean.

## Open questions / to verify during implementation
- **Tucows / Transcarent / Valtech LinkedIn input presence.** Settled at gate 1.
- **Pydantic `HttpUrl` typing into a Greenhouse `<input type="url">` validation.** Most Greenhouse text inputs are `type="text"`; if Modern Health's LinkedIn input is `type="url"`, the browser may pre-validate before the Tab-press fires onBlur. `_type_into` should handle both cleanly (it just types and presses Tab). Verify at gate 4.
- **Trailing slash on the typed URL.** Inspect at gate 4. If LinkedIn / Greenhouse rejects a trailing-slash variant, drop with `str(value).rstrip("/")` at the dispatch site.
- **Dispatch-loop type annotation cleanliness.** Verify at gate 2 mypy. Apply cast/broaden fallback if needed.

## Implementation findings
*(Empty — populated as gates 1–6 execute.)*

## Implementation note
Spec 006 closes the brief's standard-fields contract: name / email / phone / location / LinkedIn are all payload-filled if the payload provides them, blank if not. The contract reframes the brief's "standard fields" as an explicit, schema-bounded set rather than a flexible "fill whatever the form asks for" — payload-shape-driven, not form-shape-driven. A reviewer can read `Applicant` and know exactly what the agent's standard-fields contract covers.

It's the closing functional spec. After spec 006 lands, the build is feature-complete and the next phase is README polish + Loom recording. Spec 005's "What I'd do with more time" list shrinks by one entry; `work_authorization` schema split, `custom_answers`, and `home_address` remain.
