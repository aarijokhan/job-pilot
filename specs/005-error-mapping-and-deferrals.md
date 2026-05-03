# Spec 005: Error code mapping, URL allowlist, shape-aware dispatch, and defensive exclusions

**Status:** Draft
**Phase:** 5 of 6 (per `specs/000-project-overview.md`)

## Problem
After spec 004 the agent is functionally complete, EEO-safe, and presentable. Three brief-required behaviors and two carry-forward deferrals remain before the final polish window closes:

1. **Every failure returns 500.** `src/api/main.py` has a single `AgentError` exception handler returning 500 "internal", so `FieldNotFound` (combobox-option miss, payload-vs-form mismatch) returns 500 today even though it's a payload-mapping error, and there is no `BotBlocked` class for a future bot-detection raise to land in. The take-home brief evaluates granular failure-mode reporting — spec 000's success criteria reads "Each failure mode returns the appropriate status code" with a 400 / 422 / 503 / 500 table.
2. **Non-Greenhouse URLs spin up a browser.** `ApplyRequest.job_url` is `HttpUrl`-only — any RFC-valid URL passes Pydantic, then the orchestrator opens a Playwright context, navigates, and only fails on timeout. The brief-correct behavior, and spec 000's domain non-goal ("Greenhouse only"), is to fail-fast at request validation before any browser work.
3. **Spec 003 deferred shape-aware dispatch.** `COMBOBOX_FIELDS` assumes uniform widget shape across employers; Valtech renders "Are you eligible to work in Singapore?" as a plain `<input type="text">` where Modern Health / Tucows / Transcarent render the same intent as a `react-select` combobox. Spec 003 gate-6 found this and recorded Valtech's eligibility as a known unfilled field — the deferred fix is to detect element shape at runtime and dispatch to `select_combobox` / `select_option` / `_type_into` accordingly. Picks up Valtech `fields_filled` 6 → 7.
4. **Defense-in-depth against future factual-question fabrication.** Spec 003 gate-6 caught an LLM trying to fabricate a "How did you hear about this job?" answer; the fix was to narrow `enumerate_open_questions` to textareas only, since Greenhouse no-code-builder employers can render factual prompts as either text inputs or textareas. Today the textareas-only narrowing is the only guard. If a future Greenhouse form renders a salary or how-did-you-hear question as a textarea, the LLM will fabricate. Spec 005 adds an explicit label-pattern exclusion as belt-and-suspenders.

These five items travel together because they share a "polish before ship" theme and a tight blast radius: each is a small, focused diff into a module already exercised by specs 001–004, and each closes a specific gap a reviewer would notice on first read.

## Goals
- **Error mapping in `src/api/main.py`.**
  - `FieldNotFound → 422` with `error="field_not_found"`. Brief-correct mapping for "a required field couldn't be mapped from payload" per spec 000's failure table.
  - `BotBlocked → 503` with `error="bot_blocked"` and `signal` (which detection fired). Adds a new `BotBlocked(AgentError)` class to `src/exceptions.py`. Spec 005 declares the class and wires the handler; **detection logic is intentionally deferred** (see Non-goals + Open questions). The 503 mapping is the brief-required contract; populating it with a probe is future work.
  - `LLMError`: no handler change. Spec 003's orchestrator catch keeps it from reaching the handler, and that's the right behavior — open-ended questions are best-effort and a partial pre-submit is more useful than a 5xx. Confirmed in handler with a one-line comment so future maintainers don't add a dead `LLMError` handler.
  - `AgentError` (base) → 500 fallback unchanged.
  - Bare `Exception` → 500 fallback unchanged.
- **URL allowlist in `src/api/schemas.py`.**
  - Two-tier explicit allowlist:
    - `_DIRECT_GREENHOUSE_HOSTS = frozenset({"job-boards.greenhouse.io", "job-boards.eu.greenhouse.io", "boards.greenhouse.io", "boards.eu.greenhouse.io"})` — the four families verified across specs 001–004.
    - `_ALLOWED_EMBEDDER_HOSTS = frozenset({"boards.tucows.com"})` — known iframe embedders. Today only Tucows; future embedders extend the set.
  - Validator passes if `host in _DIRECT_GREENHOUSE_HOSTS` OR (`host in _ALLOWED_EMBEDDER_HOSTS` AND `gh_jid` query param present). The `gh_jid` check is a sanity gate on an already-allowed embedder host, **not** a universal admission key — `?gh_jid=fake` does not bypass the host check, so `attacker.evil.com/?gh_jid=fake` rejects.
  - Hostname extracted via `HttpUrl.host` (Pydantic round-trips trailing slashes / ports / scheme variants cleanly before the allowlist check — never string-parse the URL).
  - `http://` rejected explicitly with `ValueError("url_must_be_https")` rather than upgraded silently. Silent upgrade hides a misconfigured payload from the reviewer; explicit reject is honest.
  - Pydantic v2 `@field_validator("job_url")` raises `ValueError("url_not_greenhouse")` or `ValueError("url_must_be_https")`.
- **Status code mapping for URL allowlist failures: HTTP 400, not 422.** URL allowlist rejection is a request-shape error (the URL is outside the agent's domain); `FieldNotFound` is a payload-vs-form mapping error. Spec 000's failure table assigns 422 to "required field couldn't be mapped" — URL allowlist rejection is not field mapping, so 400 is more semantically accurate. Implementation: a custom `RequestValidationError` handler in `main.py` inspects validator error codes; returns 400 with `error="bad_request"` and `reason="url_not_greenhouse"` (or `"url_must_be_https"`) for URL-validator failures, falls through to FastAPI's default 422 for any other Pydantic failure.
- **Shape-aware dispatch in `src/adapters/greenhouse.py`.**
  - Rename `COMBOBOX_FIELDS` → `LABELED_QUESTION_FIELDS`. Same shape (`dict[str, str]`), broader semantic — the values now land on whatever widget the employer happened to render, not exclusively comboboxes. Rename rolls into the same commit as the dispatch fix; a standalone rename commit would be a reviewer-puzzle.
  - New helper `async def detect_widget_shape(locator: Locator) -> Literal["combobox", "native_select", "text_input"]`. Inspects `role` (combobox), `tagName` (`SELECT` → native select), and `type` attribute. **Default-safe-branch** (per the user's "loud-failing fallback" rule): unknown shape returns `"text_input"` — `_type_into` either lands the value visibly or surfaces a wrong-shape miss in the screenshot, vs. `select_combobox` which times out silently for ~5s on a non-listbox.
  - `fill_standard_fields` dispatch loop branches on the detected shape:
    - `combobox` → `select_combobox(root, trigger, value)`.
    - `native_select` → `trigger.select_option(label=value)`.
    - `text_input` → `_type_into(...)` resolved from the locator. Picks up Valtech eligibility.
  - `LABELED_QUESTION_FIELDS` extends the existing `work_authorization` regex from `r"authoriz"` to `r"authoriz|eligible to work"`. The "to work" disambiguator preserves the work-status intent without admitting general-eligibility false positives ("eligible for stock options", "relocation eligibility"). Verified against spec 003 gate-6: Valtech's literal label is "Are you eligible to work in Singapore?" — the broadened regex matches via `get_by_label`. No new payload field, no schema churn.
  - Updates Valtech e2e: `fields_filled == 7` (was 6).
- **`OPEN_QUESTION_LABEL_EXCLUSIONS` in `src/adapters/greenhouse.py`.**
  - New module constant: tuple of label-pattern regexes that disqualify a textarea from the LLM pipeline regardless of the textareas-only narrowing.
  - Hooks into `enumerate_open_questions` next to the existing EEO label-pattern drop. Same shape — additive constant, future specs append rather than rewrite, per the discipline established in spec 003's `OPEN_QUESTION_EXCLUSIONS`.
  - Pattern groups (grounded in spec 003 gate-5 form inventories):
    - **Salary / compensation:** `r"salary|compensation|pay (range|expectation)"`. Covers Tucows "What are your salary expectations?" and Valtech "What is your salary requirement per month in SGD?". Dropped the looser `r"how much"` fragment to avoid false-positives on "how much experience do you have with X" technical prompts.
    - **How-did-you-hear:** `r"how did you hear|where did you hear|how (did|do) you (find|learn about)"`. Covers Modern Health's single-line "How did you hear about this job?" against the case where a future employer renders the same question as a textarea.
    - **Current employer / dates:** `r"current (employer|company|role)|end date|start date|notice period"`. Makes spec 003's deliberate Valtech "availability and notice period" under-detection structural rather than coincidental.
  - **Not shipping:** "tell us about yourself" pattern. No verified-set instance, and the phrasing more often introduces an open-ended prompt than a factual one — speculative additions carry false-negative risk on real open-ended questions. Wait for evidence.
- **Unit tests.**
  - `tests/unit/test_error_mapping.py` — three handler tests via FastAPI `TestClient`: route raises `FieldNotFound` → 422 + body shape; raises `BotBlocked("cloudflare")` → 503 with `signal`; raises generic `AgentError` → 500.
  - `tests/unit/test_url_allowlist.py` — table-driven: each of the four direct hosts passes; `boards.tucows.com/?gh_jid=…` passes; `boards.tucows.com` *without* `gh_jid` rejects (sanity-gate proof); `attacker.evil.com/?gh_jid=fake` rejects with `reason="url_not_greenhouse"` (query-param-injection bypass attempt); representative non-Greenhouse hosts (lever.co, workday.com, example.com) reject; `http://job-boards.greenhouse.io/...` rejects with `reason="url_must_be_https"`. Status-code assertions: each rejection returns **400**, not 422.
  - `tests/unit/test_widget_shape_dispatch.py` — fixture HTML with three labeled fields (combobox, native select, text input). Assert `detect_widget_shape` returns the right literal for each. Assert `fill_standard_fields` lands the value through the right helper for each shape.
  - `tests/unit/test_open_question_label_exclusions.py` — extend `tests/fixtures/greenhouse_modern_open_questions.html` (or add a variant) with textareas labeled "What is your salary expectation?", "How did you hear about this job?", "What is your current employer?", "What is your notice period?". Assert `enumerate_open_questions` drops them all.
- **E2E.** Update `tests/e2e/test_eu_subdomain_dry_run.py` (Valtech): `fields_filled == 7`. Existing Modern Health / Tucows / Transcarent assertions unchanged (none of those forms have a text-input eligibility field — they all use comboboxes for work-authorization).

## Non-goals
- **`custom_answers` payload extension.** Per-employer custom-question routing belongs in the README's "What I'd do with more time" section, not this spec.
- **`home_address` payload extension.** Same — README scope, not 005.
- **LLM "do not invent specifics" guard expansion.** Moot. The fabrication trap surfaced in spec 003 gate-6 is structurally closed by the textareas-only narrowing plus `OPEN_QUESTION_LABEL_EXCLUSIONS`; widening the prompt would be belt-and-suspenders on belt-and-suspenders.
- **Markdown-formatting prompt tightening.** Moot. LLM output is clean across spec 003 + 004 gates; the one Tucows H1 instance was a Q1 cosmetic, not a recurring problem.
- **New URL families beyond the four already verified.** Adding `eu.boards.greenhouse.io` or any new family is a future-spec scope and requires a verified e2e — extending `_DIRECT_GREENHOUSE_HOSTS` without one would re-introduce the "non-Greenhouse spins up a browser" problem in disguise.
- **Captcha solving.** Out of project scope per spec 000. `BotBlocked → 503` is *report-and-stop*, not *solve*.
- **`BotBlocked` detection logic (probe).** Spec 005 declares the class and wires the 503 mapping but ships **no detection probe**. A Cloudflare body-marker probe (e.g. `"Just a moment..." in await page.title()`) ships untested code on a pattern that drifts; no verified-set form actually triggers Cloudflare today, so the probe would be live-unverified at ship. Detection is a future-spec hook on a now-existing exception class. Documented as deliberate scope discipline.
- **Persistent or env-driven URL allowlist config.** The allowlist is a hardcoded module constant in `schemas.py`. Env-driven allowlist is a future scope.
- **Refactoring `select_combobox`'s internal trigger-shape detection.** The new `detect_widget_shape` helper lives at the dispatch layer; `select_combobox`'s existing tagName check (line ~203, "is the combobox trigger an `<INPUT>`?") stays where it is — different concern (trigger-element shape *inside* a combobox vs. outer-field shape).
- **Activating the Classic dispatch branch of `detect_platform`.** Still dead code. No verified-set form exercises it; the `native_select` branch in shape-aware dispatch is fixture-only verified.

## Proposed design

> **Note on line numbers.** Symbols below are referenced by name. Line numbers in any inline ground-truth note (e.g. "around line 155") drift with each commit — locate by symbol, not by line.

### Files to modify

**`src/exceptions.py`**
```python
class BotBlocked(AgentError):
    """Raised when Cloudflare / Turnstile / hCaptcha / honeypot detection fires.

    Spec 005 declares the class and wires the 503 mapping; detection logic
    (which page-title / body markers count as a signal) is a future-spec hook.
    """
    def __init__(self, signal: str):
        self.signal = signal
        super().__init__(f"bot detection fired: {signal}")
```

**`src/api/schemas.py`**
```python
_DIRECT_GREENHOUSE_HOSTS = frozenset({
    "job-boards.greenhouse.io",
    "job-boards.eu.greenhouse.io",
    "boards.greenhouse.io",
    "boards.eu.greenhouse.io",
})
_ALLOWED_EMBEDDER_HOSTS = frozenset({"boards.tucows.com"})

class ApplyRequest(BaseModel):
    job_url: HttpUrl
    # ...

    @field_validator("job_url")
    @classmethod
    def _check_greenhouse_host(cls, v: HttpUrl) -> HttpUrl:
        if v.scheme != "https":
            raise ValueError("url_must_be_https")
        host = (v.host or "").lower()
        if host in _DIRECT_GREENHOUSE_HOSTS:
            return v
        if host in _ALLOWED_EMBEDDER_HOSTS and "gh_jid=" in (v.query or ""):
            return v
        raise ValueError("url_not_greenhouse")
```

**`src/api/main.py`**
- Replace the single `AgentError` handler with three handlers (order matters — most-specific first):
  ```python
  @app.exception_handler(FieldNotFound)
  async def _handle_field_not_found(request, err):
      return JSONResponse(status_code=422, content={"error": "field_not_found", ...})

  @app.exception_handler(BotBlocked)
  async def _handle_bot_blocked(request, err):
      return JSONResponse(status_code=503, content={"error": "bot_blocked", "signal": err.signal, ...})

  @app.exception_handler(AgentError)
  async def _handle_agent_error(request, err):
      # LLMError is caught at orchestrator level (spec 003) and never reaches here.
      return JSONResponse(status_code=500, content={"error": "internal", ...})
  ```
- Add a `RequestValidationError` handler that distinguishes URL-allowlist failures from generic field-shape failures:
  ```python
  @app.exception_handler(RequestValidationError)
  async def _handle_request_validation(request, err):
      for e in err.errors():
          msg = str(e.get("ctx", {}).get("error", e.get("msg", "")))
          if msg in ("url_not_greenhouse", "url_must_be_https"):
              return JSONResponse(status_code=400, content={"error": "bad_request", "reason": msg})
      # Fall through to FastAPI's default 422 shape for any other validation failure
      return await request_validation_exception_handler(request, err)
  ```

**`src/adapters/greenhouse.py`**
- Rename `COMBOBOX_FIELDS` → `LABELED_QUESTION_FIELDS`. Update `work_authorization` value to `r"authoriz|eligible to work"`.
- New `async def detect_widget_shape(locator: Locator) -> Literal["combobox", "native_select", "text_input"]` near `select_combobox`. Single round-trip JS evaluator that reads `role`, `tagName`, and `type` and returns one of the three literals. Default-safe fallback: any shape that doesn't match `combobox` or `SELECT` returns `text_input`.
- Refactor `fill_standard_fields`'s dispatch loop: replace the platform-conditional branch (`if platform == "modern": select_combobox else: select_option`) with a shape-aware branch driven by `detect_widget_shape`. The `detect_platform` call is no longer load-bearing in this loop — leave the call in place as a no-op for now (it stays useful for `select_combobox`'s internals). Per the "smallest diff" rule, don't rip `detect_platform` out in this commit; that's a separate cleanup if it ever stops being used elsewhere.
- New `OPEN_QUESTION_LABEL_EXCLUSIONS: tuple[str, ...]` constant near the existing `EEO_LABEL_PATTERNS`. Three pattern groups (salary, how-did-you-hear, current-employer-or-dates) per Goals.
- Hook `OPEN_QUESTION_LABEL_EXCLUSIONS` into `enumerate_open_questions` immediately after label resolution, before `_is_question_shaped` — same shape and location as the existing EEO label-pattern drop. Implementation: one regex alternation compiled once at module load (`_OPEN_QUESTION_EXCLUSION_RE = re.compile("|".join(...), re.I)`), then `if _OPEN_QUESTION_EXCLUSION_RE.search(label): continue`.

**`src/agent/orchestrator.py`** — no structural change. The orchestrator already catches `LLMError` (spec 003); spec 005 does not catch `FieldNotFound` or `BotBlocked` — propagation to the handler is the desired behavior so the brief-correct status code fires.

**`tests/unit/`**
- `test_error_mapping.py` (new) — `TestClient` against a tiny test app that mounts the spec-005 handlers and a route that re-raises a passed exception. Three cases: `FieldNotFound`, `BotBlocked("cloudflare")`, generic `AgentError`. Asserts status code + body shape.
- `test_url_allowlist.py` (new) — table-driven via Pydantic instantiation (no FastAPI needed for the validator tests; one FastAPI integration test confirms the 400 status code).
- `test_widget_shape_dispatch.py` (new) — fixture HTML with three labeled fields. Assert `detect_widget_shape` returns the right literal; assert `fill_standard_fields` routes through the right helper (mock the three call sites; verify which one was hit per shape).
- `test_open_question_label_exclusions.py` (new) — extend the open-questions fixture; assert `enumerate_open_questions` drops the four representative labels.

**`tests/fixtures/`**
- `greenhouse_modern_widget_shapes.html` (new) — three labeled fields exercising each `detect_widget_shape` branch.
- Extend existing `greenhouse_modern_open_questions.html` (or add a `_factual_textareas.html` variant) with the four representative factual-question labels.

**`tests/e2e/`**
- `test_eu_subdomain_dry_run.py` — assert `fields_filled == 7`.
- Other e2es unchanged.

### What does NOT change
- `select_combobox` signature and internals.
- `Applicant` schema — no new payload fields.
- `OPEN_QUESTION_EXCLUSIONS` (the existing selector-list constant) — `OPEN_QUESTION_LABEL_EXCLUSIONS` is a separate label-pattern constant; both stay.
- `detect_platform` — still returns `"modern"` unconditionally (Classic detection remains dead code, documented in spec 003).
- ADR-0002. `dry_run` defaults to `true`.
- Stealth, human-behavior helpers, EEO selection from spec 004.

## Edge cases
- **Allowlist + iframe-embedded.** Naive `?gh_jid=` admission would let `attacker.evil.com/?gh_jid=fake` through. Two-tier explicit allowlist (direct + embedder) closes this — the `gh_jid` check is a sanity gate on an *already-allowed* embedder host, not a universal admission key. Future embedders extend `_ALLOWED_EMBEDDER_HOSTS`; query-param injection cannot bypass the host check.
- **`http://` URLs.** Rejected explicitly. Silent http→https upgrade hides misconfigured payloads from the reviewer; the agent's job is to be honest about what it received.
- **`detect_widget_shape` on Classic forms (unverified live).** No Classic sample in the verified set exercises the `native_select` branch. Fixture-tested only; if a future spec adds a Classic e2e, add a live verification gate then.
- **Default-safe-branch in `detect_widget_shape`.** Per the user's dispatch-defaults rule: unknown shapes return `text_input`, the loud-failing tolerant fallback. `_type_into` either lands the value visibly in the screenshot or misses visibly; `select_combobox` on a non-listbox times out silently for ~5s and produces no diagnostic.
- **`work_authorization` regex tightening.** Considered `r"authoriz|eligible"` — rejected because it would match unrelated labels like "eligible for stock options" or "relocation eligibility". Shipped pattern `r"authoriz|eligible to work"` preserves the work-status intent while constraining the surface; verified against Valtech's "Are you eligible to work in Singapore?".
- **`OPEN_QUESTION_LABEL_EXCLUSIONS` false-positives.** The "current employer / dates" pattern includes `notice period`, which catches Valtech's deliberate-under-detection field — turning a coincidence into structural intent. The salary regex deliberately drops the looser `how much` fragment to avoid colliding with technical-experience prompts. If a future form surfaces a question that gets wrongly excluded, append a more specific pattern; never rewrite the constant in place.
- **`BotBlocked` raised but no detection logic ships.** The 503 mapping fires only when something raises `BotBlocked`. Spec 005 ships zero raises — the class is a parking spot for future Cloudflare/honeypot detection. Documented as deliberate scope discipline; reviewers see a defined contract that any future detection probe slots into without refactoring.
- **`RequestValidationError` handler order.** FastAPI's default validation handler returns 422; the spec-005 override must be registered (so it wins) and must fall through cleanly for any non-URL validator failure (so a future required-field rename still 422s correctly). The handler test covers both paths.
- **`LLMError` propagating to the handler.** Should not happen — spec 003's orchestrator catches it. If it ever does (e.g. raised from outside the open-question loop in a future spec), the base `AgentError` handler returns 500. That's correct fallback behavior; no special-case needed.

## Implementation order (gates)
The five items have no inter-dependencies; the order minimizes blast radius and front-loads verification.

1. **`BotBlocked` class + three exception handlers + `test_error_mapping.py`.** Pure code, no live network. Smallest diff first; verifies the handler shape before any feature work depends on it.
2. **URL allowlist validator + `RequestValidationError` handler + `test_url_allowlist.py`.** Pure code, no browser. Includes the `attacker.evil.com/?gh_jid=fake` and `boards.tucows.com` (no gh_jid) negative cases that prove the sanity-gate is gating, not admitting.
3. **`detect_widget_shape` + `LABELED_QUESTION_FIELDS` rename + `fill_standard_fields` dispatch refactor + `test_widget_shape_dispatch.py`.** Fixture-tested. The rename rolls into this commit per the resolved-decisions section of the plan.
4. **Live verification gate (load-bearing eyeball gate per memory `feedback_verify_before_ship`).** Run `bash scripts/try.sh` against Valtech with a payload setting `work_authorization="Yes"`. Verify the screenshot shows Valtech's eligibility text input filled with "Yes". Then run against Modern Health with `work_authorization="I am authorized"` — verify the work_authorization combobox still shows a committed selection (combobox path, not text-fill). Same regression check on Tucows and Transcarent. This is the load-bearing gate: fixture tests can't catch a dispatch regression that flips Modern Health from combobox to text input.
5. **`OPEN_QUESTION_LABEL_EXCLUSIONS` constant + hook in `enumerate_open_questions` + `test_open_question_label_exclusions.py`.** Fixture-only verification is sufficient; no verified-set form has a salary-shaped textarea (per spec 003 gate-5: salary expectations are rendered as text-input on every form that asks). Defense-in-depth doesn't need a live trigger.
6. **Update `test_eu_subdomain_dry_run.py`** — `fields_filled == 7`.
7. **`uv run pytest -m "not e2e"` and `uv run mypy src` clean before claiming done.** Per CLAUDE.md.

## Test plan
- **Unit:** four new test files (error mapping, URL allowlist, widget shape dispatch, label exclusions). All fixture-driven, no network, no browser.
- **Manual E2E:** gate 4 — Valtech screenshot + the three regression checks (Modern Health, Tucows, Transcarent).
- **Automated E2E:** existing four e2es; only Valtech's assertion ticks (6 → 7).
- **Regression:** `pytest -m "not e2e"` and `mypy src` clean.

## Open questions / to verify during implementation
- **`work_authorization` payload value for Valtech.** Modern Health expects descriptive strings ("I am authorized to work for any employer..."), Tucows/Transcarent expect `"Yes"`/`"No"`, Valtech (text input) accepts free-form. Spec 003 gate-6 already documented per-form payload divergence as a known limitation. Spec 005's text-input branch types the payload value verbatim into Valtech's input; whatever the e2e payload value is becomes the form's value. Verify the e2e payload sets `work_authorization="Yes"` (or whatever phrasing reads natural for a free-text eligibility answer) before locking the assertion. **A future spec (or `custom_answers`) is the right home for per-form payload value mapping; spec 005 does not solve it.**
- **`detect_widget_shape` on the Greenhouse Classic native-select branch.** No verified live form exercises it. Implementation ships with fixture-only coverage and a documented limitation. If a Classic e2e ever lands, add a live gate then.
- **`RequestValidationError` handler precedence.** Verify FastAPI registers the override so it wins over the default. If the override doesn't fire, the URL allowlist returns 422 (FastAPI default) instead of 400 — the test asserts 400 specifically, so a precedence regression fails loudly.
- **`HttpUrl.host` on URLs with embedded credentials or unusual ports** (e.g. `https://user:pass@boards.tucows.com:8080/?gh_jid=…`). Pydantic v2's `HttpUrl.host` strips userinfo and port from the host attribute, so the allowlist check sees just the hostname. Worth a unit test if the credentials-in-URL shape is plausible; today's reviewers won't send one but it's cheap insurance against an exotic payload.
- **Dropping `detect_platform` from `fill_standard_fields`.** After shape-aware dispatch, the platform-conditional branch in this loop is unused. Spec 005 leaves the `detect_platform` call in place to keep the diff small and because `select_combobox` may use it indirectly. If it's truly dead by ship, remove in a separate refactor commit; don't roll it into the dispatch fix.

## Implementation findings (recorded as gates execute)

- **Gate 4 (Valtech eligibility deferred to schema split).** Spec 005 originally promised Valtech `fields_filled` 6 → 7 via shape-aware dispatch picking up the eligibility text input. Gate-4 verification surfaced a semantic concern: Valtech's "Are you eligible to work in Singapore?" is a per-region factual question that the existing `work_authorization` payload field — designed for US-style descriptive answers like "I am authorized to work for any employer" — doesn't authoritatively answer. Filling it would require fictional test data or a schema split (`work_authorization` vs `role_eligibility`), neither of which is in spec 005's scope. Valtech eligibility stays unfilled; the shape-aware dispatch infrastructure ships unchanged and is verified by `tests/unit/test_widget_shape_dispatch.py`. It will fire correctly on any future text-input field whose intent is semantically aligned with existing payload data. The schema split is recorded under "What I'd do with more time" in the README.
- **Gate-discipline tally update.** The verify-before-ship gate pattern caught its seventh production-relevant issue across specs 001–005: spec 005 gate 4 caught the agent asserting Singapore work eligibility on an applicant-in-SF's behalf via a broadened regex match. Unit tests (fixture-driven shape dispatch) passed cleanly; the issue was visible only in the live-form context where the payload-vs-question semantic mismatch became obvious. Pattern: each gate-caught issue lived in the gap between "the code works in isolation" and "the code does the right thing in production."

## Implementation note
Spec 005 is the closing functional spec. After it lands, the agent maps every brief-required failure to the brief-required status code, refuses non-Greenhouse URLs at the door, fills Valtech's eligibility field structurally, and is hardened against future factual-question fabrication. The remaining work is README polish and the Loom recording — neither requires further code changes to `src/`.

`OPEN_QUESTION_LABEL_EXCLUSIONS` is the third additive constant on the open-question pipeline (after `OPEN_QUESTION_EXCLUSIONS` and `EEO_LABEL_PATTERNS`). The discipline established in spec 003 ("safer to under-detect than over-detect; future specs append, never rewrite") holds across all three. If a future spec adds a fourth, the same shape applies.

The two-tier URL allowlist is a deliberate small piece of security hygiene. Spec 000's "Greenhouse only" non-goal is the policy; `_DIRECT_GREENHOUSE_HOSTS` + `_ALLOWED_EMBEDDER_HOSTS` is the enforcement. A reviewer evaluating "modular infrastructure" sees that adding a new ATS adapter (Lever) means a new adapter file *and* an extension to the host allowlist — no other security surface to consider.
