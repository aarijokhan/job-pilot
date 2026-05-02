# Spec 003: Comboboxes and LLM-driven open-ended questions

**Status:** Draft
**Phase:** 3 of 6 (per `specs/000-project-overview.md`)

## Problem
After spec 002, `fill_basic_fields` covers the four required text fields plus optional `preferred_first_name`. Three gaps remain on every Modern Greenhouse form in the sample list before pre-submit is *real* (i.e. the form would actually validate):

1. **Comboboxes.** `react-select` widgets (`role="combobox"`) cover at minimum: `location_city` (deferred from spec 002), `work_authorization`. Both are required on the relevant sample forms and neither is fillable with the text-field strategy — `select_option` doesn't apply (not a native `<select>`) and `press_sequentially` alone leaves the listbox open with no committed selection.
2. **Open-ended questions.** Modern Health and most other sample forms include at least one textarea with a question-shaped label ("Why are you interested in working at…?", "Describe a time when…"). Spec 001 left `questions_answered` in `ApplyResponse` as a `0` placeholder for this work.
3. **The positive Classic signal.** Spec 002's implementation note predicted that `detect_platform`'s dispatch would become correctness-relevant once dropdown handling lands, because native `<select>` vs `role="combobox"` is the first signal where wrong-strategy actively fails (not just "works slowly"). Spec 003 activates that dispatch in `fill_standard_fields`.

Spec 003 ships a single `select_combobox` helper, an LLM client with provider dispatch and response caching, an open-ended question pipeline (enumerate → answer → fill) wired into the orchestrator, and the activation of `detect_platform` for the combobox callers.

## Goals
- `select_combobox(root, trigger_selector, value)` lives in `src/adapters/greenhouse.py`. Drives `react-select` widgets via the click-trigger → `press_sequentially` → key-commit pattern. Substring-matches `value` against rendered options (case-insensitive). Raises `FieldNotFound` if the trigger is absent or no option matches.
- `Applicant` gains two optional fields: `location_city: str | None` and `work_authorization: str | None`. Both follow the fill-conditionally rule (skip silently when payload value is missing or the form lacks the input).
- `fill_basic_fields` is renamed to `fill_standard_fields` and absorbs combobox dispatch internally. The orchestrator's call surface stays at one line; the function now branches on detected widget shape per field. `detect_platform` becomes load-bearing: Modern → combobox helper; Classic → `select_option(value=...)`.
- `src/agent/llm.py` (new) exposes an `LLMProvider` Protocol with `AnthropicProvider` and `OpenAIProvider` implementations, a `make_provider(settings)` factory, and an `LLMClient` that wraps a provider with an in-memory response cache keyed on `(sha256(question), sha256(applicant_payload))`. The `LLMClient` is constructed once in the FastAPI lifespan and held on `app.state.llm_client` — same lifetime shape as the existing `app.state.playwright`. Cache survives across requests within one Uvicorn process so dev-cycle iterations against the same form pay LLM cost once, not per request.
- `enumerate_open_questions(root) -> list[OpenQuestion]` lives in the adapter. Applies the hard-exclusion list first (standard-field IDs, cover-letter IDs, EEO/demographic section, anything with `role="combobox"`), then the label-shape filter (ends-with-`?`, starts-with-question-word, or required-and-prose-shaped-`>~50` chars).
- `fill_open_question(root, selector, answer)` reuses the existing `_type_into` pattern. Orchestrator owns the enumerate → answer → fill loop and increments `questions_answered`.
- `LLMError(AgentError)` lives in `src/exceptions.py`. Provider failures (network, auth, model error) raise `LLMError`; the orchestrator catches and logs, but does NOT abort the run — open-ended questions are best-effort in v1, and a partial pre-submit is more useful than a 500.
- Unit tests cover: combobox helper against a fixture (positive-match, miss, ambiguous), open-question enumeration (each exclusion + each label-shape rule), LLM cache (same input → cached answer with mocked provider).
- E2E updates: Modern Health and Valtech e2e tests assert `fields_filled == 6` (4 standard + location_city + work_authorization) and `questions_answered >= 1`. Tucows and Transcarent e2e assertions are set during the implementation spike based on a 60-second browser inspection of their forms (see Test plan).

## Non-goals
- **EEO "Decline to self-identify" call sites.** The combobox helper handles them mechanically, but the *policy* (always decline, never autofill protected-class data) is a separate concern that lands in spec 004 alongside the rest of bot-mitigation work. Spec 003's exclusion list keeps the orchestrator out of the EEO section entirely.
- **Cover-letter generation.** Excluded by ID from the open-question pipeline. A reviewer might consider cover letters in scope for "LLM-driven open-ended", but they're a different prompt shape (long-form, structured, role-aware) than the question pipeline and deserve their own spec.
- **Per-employer custom screening fields beyond textareas/combos** (LinkedIn URL, GitHub, salary expectations, GDPR consent). The LLM pipeline will pick up question-shaped textareas; the rest needs Spec 004's broader payload-vs-prompt routing.
- **Resume parsing for richer LLM context.** v1 prompt receives applicant name + the question text only. Role title from the job posting and resume bullet extraction are stretch / spec 005+.
- **Stealth, human behavior tuning, EEO policy.** Spec 004.
- **Granular error-code mapping beyond Spec 001.** Spec 005 — `LLMError` is added now, but it's caught and logged, not mapped to a 5xx.
- **Persistent LLM cache.** In-memory only. Reviewer-run-to-reviewer-run reuse is not a goal.
- **Multi-provider failover.** A single provider per process; switch via `LLM_PROVIDER` env.
- **Multi-page application flows.** Out of project scope (per spec 000).
- **Native `<select>` location_city / work_authorization on Classic.** The dispatch ships and is fixture-testable, but no live Classic sample in our set has these fields wired, so the Classic branch is unverified live. Document the limitation.

## Proposed design

### Files to modify

**`src/api/schemas.py`**
- `Applicant` gains `location_city: str | None = None` and `work_authorization: str | None = None`. Both `str | None`: the payload owner controls the match string; the combobox helper does case-insensitive substring matching against rendered options. Avoids an adapter-side enum-to-phrasing table that would break on Greenhouse phrasing drift.

**`src/adapters/greenhouse.py`**
- `SELECTORS` gains:
  - `location_city: '[name="job_application[location_city]"], #candidate-location'` (try both — sample forms vary)
  - `work_authorization: '[name*="authorized"], [aria-label*="authorized"]'` (label-driven; the field's question wording is consistent across employers but the input id isn't)
- New `OPEN_QUESTION_EXCLUSIONS` module constant: a tuple of selector fragments that disqualify an input/textarea from the open-question pipeline. Initial entries:
  ```python
  OPEN_QUESTION_EXCLUSIONS = (
      "#first_name", "#last_name", "#email", "#phone", "#preferred_name",
      '[name*="cover_letter"]',
      '#demographic-section *',  # spec 004 territory
      '[role="combobox"]',
      '[id*="linkedin"]', '[name*="linkedin"]',  # text URL, not a question
  )
  ```
  Designed for spec 004 to extend rather than rewrite.
- Rename `fill_basic_fields` → `fill_standard_fields`. Body extended to also drive the two new combobox fields after the text fields. Per-field shape:
  ```python
  for field in ("first_name", "last_name", "email", "phone"):
      await _type_into(root, SELECTORS[field], getattr(applicant, field))
      filled += 1
  if applicant.preferred_first_name and await root.locator(SELECTORS["preferred_first_name"]).count():
      await _type_into(root, SELECTORS["preferred_first_name"], applicant.preferred_first_name)
      filled += 1
  platform = await detect_platform(root)
  for field in ("location_city", "work_authorization"):
      value = getattr(applicant, field)
      if not value:
          continue
      sel = SELECTORS[field]
      if await root.locator(sel).count() == 0:
          continue
      if platform == "modern":
          await select_combobox(root, sel, value)
      else:
          await root.locator(sel).select_option(label=value)  # classic native select
      filled += 1
  return filled
  ```
  `detect_platform` is finally load-bearing: spec 002's implementation note pointed exactly here.
- New `async def select_combobox(root, trigger_selector, value) -> None`:
  ```python
  trigger = root.locator(trigger_selector).first
  await trigger.click()
  # react-select renders the listbox after click; the input role inside is what accepts text
  combobox_input = trigger.locator('input[role="combobox"]').or_(trigger.locator('input').first)
  await combobox_input.press_sequentially(value, delay=20)
  # Listbox options have role="option"; pick the first that contains value (case-insensitive)
  option = root.locator('[role="option"]').filter(has_text=re.compile(re.escape(value), re.I)).first
  try:
      await option.wait_for(state="visible", timeout=5_000)
      await option.click()
  except PlaywrightTimeoutError as err:
      raise FieldNotFound(f"no combobox option matched {value!r} for {trigger_selector!r}") from err
  ```
  Single helper for both autocomplete-list (location_city: server-filtered) and static-options (work_authorization: client-filtered) shapes. Both surface the same DOM contract (`role="option"` items appear after typing).
- New `async def enumerate_open_questions(root) -> list[OpenQuestion]`. Returns a list of `(selector, label, max_words)` tuples. Algorithm:
  1. Locate every `textarea`, plus every `input[type="text"]` not already in `OPEN_QUESTION_EXCLUSIONS`.
  2. For each candidate, resolve its label (associated `<label for=…>`, then `aria-labelledby`, then closest preceding `<label>` sibling).
  3. Apply the label-shape filter:
     - ends with `?`, OR
     - first word matches `{why, what, how, describe, tell, explain}` (case-insensitive), OR
     - element is `required` AND label length > 50 chars (catches prose questions without question words; flagged as the most-likely-to-misfire heuristic).
  4. `max_words`: 200 if label contains `{technical, engineering, experience with, project}`, else 120.
- New `async def fill_open_question(root, selector, answer) -> None` — thin wrapper over `_type_into`.

**`src/agent/llm.py` (new)**
```python
class LLMProvider(Protocol):
    async def complete(self, prompt: str, *, max_tokens: int) -> str: ...

class AnthropicProvider:
    def __init__(self, api_key: str, model: str): ...
    async def complete(...) -> str: ...

class OpenAIProvider:
    def __init__(self, api_key: str, model: str): ...
    async def complete(...) -> str: ...

def make_provider(settings: Settings) -> LLMProvider: ...

class LLMClient:
    def __init__(self, provider: LLMProvider): ...
    async def answer_question(
        self, question: str, applicant: Applicant, *, max_words: int = 120
    ) -> str:
        # cache key: (sha256(question), sha256(applicant.model_dump_json()))
        # length cap enforced both in prompt and post-hoc trim to nearest sentence
        ...
```
Prompt shape (single universal template, parameterised by `max_words`):
```
You are filling out a job application as {applicant.first_name} {applicant.last_name}.
Answer the following question concisely (under {max_words} words). Be specific,
honest, and avoid filler. Do not invent specific employers, dates, or projects.

Question: {question}

Answer:
```
Tradeoff: a single universal prompt is simpler than per-question-type templates and avoids brittle classification. The "do not invent specifics" guard is what keeps un-grounded answers from hallucinating prior employers — verified manually before locking in.

**`src/api/main.py`**
- Lifespan adds `app.state.llm_client = LLMClient(make_provider(settings))` alongside the existing Playwright init. Same teardown shape (no async close needed for the cache; the dict is GC'd with the app).
- The `/apply` route passes `app.state.llm_client` to the orchestrator alongside `app.state.playwright`.

**`src/agent/orchestrator.py`**
- Function signature gains `llm_client: LLMClient` parameter (passed in from the route, same shape as `playwright`). No per-request construction — cache lives on the app.
- After `fill_standard_fields`, before `upload_resume`, add:
  ```python
  questions = await greenhouse.enumerate_open_questions(root)
  questions_answered = 0
  for q in questions:
      try:
          answer = await llm_client.answer_question(q.label, req.applicant, max_words=q.max_words)
          await greenhouse.fill_open_question(root, q.selector, answer)
          questions_answered += 1
      except LLMError as err:
          log.warning("llm_failed", step="answer_question", question=q.label[:80], err=str(err))
  ```
- `ApplyResponse(questions_answered=questions_answered, ...)` instead of `0`.

**`src/exceptions.py`**
- `class LLMError(AgentError): ...`
- `class FieldNotFound(AgentError): ...` (used by `select_combobox`; spec 005 will map to 422 but for now it surfaces as `AgentError` → 500)

**`src/config.py`** — no changes (LLM settings already present from earlier scaffolding: `llm_provider`, `llm_model`, `anthropic_api_key`, `openai_api_key`).

**`pyproject.toml`** — add `anthropic` and `openai` to deps.

**`tests/fixtures/`**
- `greenhouse_modern_combobox.html` — minimal stub: a `role="combobox"` trigger with `role="option"` items appearing on click. Drives the `select_combobox` helper for unit tests without booting a live form.
- `greenhouse_modern_open_questions.html` — textareas with each label shape (question-mark, question-word, prose-and-required) plus excluded inputs (cover_letter, an EEO section, a combobox). Drives `enumerate_open_questions` to assert filtering correctness.

**`tests/unit/`**
- `test_combobox.py` — load fixture, assert positive match, no-match raises `FieldNotFound`, case-insensitive substring match.
- `test_open_question_enumeration.py` — load fixture, assert each exclusion category drops, each label-shape rule fires, `max_words` heuristic returns 200 for technical labels.
- `test_llm_cache.py` — wire a fake provider that increments a counter; call `answer_question` twice with same args, assert provider invoked once. Call with different applicant, assert invoked again.

**`tests/e2e/`**
- Update `test_apply_modern_health_dry_run.py` (spec 001's existing e2e): assert `fields_filled == 6` (was 5 after spec 002), `questions_answered >= 1`.
- Update `test_eu_subdomain_dry_run.py` (Valtech, from spec 002): same assertions if Valtech's form has the comboboxes; otherwise hold at 5/0 and document.
- **Tucows and Transcarent: 60-second browser inspection during the implementation spike — open each form, look for `role="combobox"` widgets and question-shaped textareas. Two outcomes:**
  - **If they have these fields:** update assertions to match (likely 6/1 or 7/2). Becomes part of this spec's deliverable.
  - **If they don't:** spec affirmatively states "Tucows and Transcarent's forms have no comboboxes or open-ended questions; 5/0 reflects actual form structure, not a coverage gap" and this section is updated to reflect that finding.
  - This avoids the unchecked-assumption gap that bit spec 002 (Modern Health's form had combobox fields the spec didn't anticipate). Don't ship without the 2-minute look.

### Activation of `detect_platform`
Spec 002 deferred the dispatch because text-field strategy is uniform (Modern strategy works on Classic too). Comboboxes break that: `react-select` requires the click-type-Enter shape; native `<select>` requires `select_option`. Spec 003 wires `detect_platform`'s return value through `fill_standard_fields` so the combobox loop branches correctly. The text-field loop above the branch still ignores the platform — uniform strategy remains correct there.

This delivers exactly what spec 002's implementation note predicted: "Spec 003 adds the positive Classic signal — native `<select>` vs `role="combobox"` — when dropdown handling makes the branch correctness-relevant."

## Edge cases
- **Combobox listbox doesn't open on click.** Some `react-select` variants need a focus-then-click sequence. The helper does `click()` which focuses + activates; if a sample form needs a different sequence we'll add it as a documented per-form quirk, not a generic complication.
- **Multiple options match the value.** Helper picks the first visible `role="option"`. For `work_authorization` ("Yes" matches "Yes, I am authorized…" and "Yes, I will require sponsorship"), order matters. Document that the payload value should be specific enough to disambiguate (e.g. "I am authorized" rather than "Yes").
- **No options appear after typing** (autocomplete server returned nothing). `wait_for(state="visible", timeout=5_000)` raises `PlaywrightTimeoutError` → wrapped to `FieldNotFound`. The orchestrator currently doesn't catch `FieldNotFound` for combobox failures — they abort the run. Acceptable for v1; spec 005 may make combobox failures non-fatal alongside open-question failures.
- **Open-question label resolution returns empty string.** Skip the question (no label = can't tell if it's a question). Counted as filtered, not failed.
- **LLM returns text longer than `max_words`.** Post-hoc trim to the nearest sentence boundary at-or-before the word count. Verified visually that this doesn't truncate mid-thought on the Modern Health "why us" question.
- **LLM provider misconfigured** (e.g. `LLM_PROVIDER=anthropic` but no `ANTHROPIC_API_KEY`). `make_provider` raises `LLMError` at orchestrator startup; caught and the run continues with `questions_answered=0`. The agent still reaches pre-submit on the standard fields.
- **Cache key collision across requests with same applicant.** A `dict` on the `LLMClient` instance lives for the lifetime of the Uvicorn process (held on `app.state.llm_client`). Same applicant + same question across requests returns the cached answer — desirable for dev iteration. The key includes a sha256 of the full applicant payload, so a payload edit invalidates correctly. The key does NOT include the model name; if the model changes mid-process the stale answers persist until restart. Acceptable for v1; document as a known sharp edge.

## Implementation order (gates)
The pieces have a forced order because two of them need eyeball verification before downstream code can rely on them. Follow this sequence:

1. **Combobox helper + unit tests against fixture** — pure code, no live network. Fast feedback.
2. **`select_combobox` against Modern Health live** — `bash scripts/try.sh` with a payload containing `location_city` and `work_authorization`. Check the screenshot: both comboboxes show committed selections (chip rendered, not just text in input). If react-select needs `keyboard.press("Enter")` instead of `option.click()`, swap now — see open questions.
3. **LLM client + unit tests with a fake provider** — pure code, no real LLM call.
4. **LLM eyeball gate (NEW — required before wiring into orchestrator).** Run `LLMClient.answer_question` against Modern Health's "why us" question with a sample applicant. Read the output by hand. Reject and tighten the prompt if it:
   - Hallucinates prior employers, projects, or dates
   - Fabricates specific accomplishments not derivable from name + question
   - Reads as robotic / template-shaped
   The unit tests check that *something* got typed; they don't check answer quality. Visual review is the only gate that catches hallucination, and it has to happen before orchestrator wiring or every downstream e2e screenshot is suspect. Same shape as the screenshot-eyeball gate from spec 001.
5. **Tucows + Transcarent 60-second browser inspection** — see test plan. Set assertions based on actual form structure.
6. **Wire orchestrator + update e2es** — only after gates 2 and 4 pass.
7. **Run `pytest -m "not e2e"` and `mypy src`** — must pass before claiming done.

## Test plan
- Unit: three new test files (combobox, enumeration, LLM cache). All run without network or browser via fixtures + a fake provider.
- Manual E2E: `bash scripts/try.sh` against Modern Health with a payload that includes `location_city` and `work_authorization`. Verify the screenshot shows both comboboxes selected and at least one textarea filled with non-empty, non-hallucinated LLM output (per gate 4 above).
- Automated E2E: updated Modern Health and Valtech e2es; Tucows and Transcarent updated per their inspection outcome. All `@pytest.mark.e2e` (skipped by default).
- Regression: existing e2es from spec 001 + 002 must still pass after the rename `fill_basic_fields` → `fill_standard_fields`.
- `pytest -m "not e2e"` and `mypy src` must pass before claiming done.

## Open questions / to verify during implementation
- **react-select keyboard sequence — `click → type → Enter` vs `click → type → ArrowDown → Enter`.** The spec ships with click-type-then-click-the-option to avoid keyboard ambiguity, but on some `react-select` versions a `keyboard.press("Enter")` after typing is more reliable than a click (the option's bounding box can shift mid-render). Verify on Modern Health before locking in. If the click-the-option path fails, swap to `combobox_input.press("Enter")` after waiting for the option to be visible.
- **LLM context richness.** Current prompt receives applicant name + question text only. Should it also receive a role title parsed from the page `<title>` (would help "why us" answers)? Recommendation: skip for v1 — the universal prompt with the "do not invent specifics" guard produces grounded-enough answers, and parsing role titles adds a brittle dependency on Greenhouse page-title format. Surface as a stretch for spec 005.
- **Caching scope — process-lifetime in-memory.** Cache lives on `app.state.llm_client` (lifespan-scoped, like `app.state.playwright`). Survives across requests within one Uvicorn process; flushed on restart. Persisting to disk was considered and rejected — adds a cache-invalidation surface (applicant change, question-text change, model change) not worth the dev-cycle saved. The Uvicorn-lifetime scope is the right tradeoff: dev iteration against the same form pays LLM cost once per process, and reviewers can flush by restarting the server.
- **`location_city` selector variance.** The two selectors in the SELECTORS entry (`[name="job_application[location_city]"]` and `#candidate-location`) cover the two known shapes but may not cover all sample forms. If a sample form has a third shape we'll widen the selector, not branch on URL family.
- **Native `<select>` Classic path is unverified live.** The fallback `select_option(label=...)` ships in `fill_standard_fields` but no Classic sample in our verified set exercises it. Documented as a known limitation; if a Classic sample with these fields surfaces in spec 005's URL allow-list work, add an e2e then.

## Implementation note
Spec 003 finally activates `detect_platform`'s dispatch in `fill_standard_fields`. This was forecast in spec 002's implementation note. The dispatch is now load-bearing for the two combobox callers; the text-field loop above it remains uniform-strategy.

The `OPEN_QUESTION_EXCLUSIONS` constant is intentionally over-broad on first ship — it's safer to under-detect open questions (skip something we should have answered) than to over-detect (LLM-fill a field that shouldn't be touched). Spec 004 (EEO) and spec 005 (broader payload routing) will both extend this list rather than rewrite it.

The combobox helper is Greenhouse-Modern-shaped (assumes `role="combobox"` trigger + `role="option"` items, a contract `react-select` honors). If a future ATS adapter (Lever, Workday) needs comboboxes with a different DOM contract, that's a new helper in that adapter — not a generalisation here.

---

After this spec is implemented, Spec 004 adds stealth patches, human-behavior tuning, and the EEO "Decline to self-identify" policy on top of the combobox helper. Spec 005 hardens error mapping (`FieldNotFound` → 422, `BotBlocked` → 503, `LLMError` → soft-fail confirmed) and adds the URL allow-list.
