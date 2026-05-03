# Spec 007: `custom_answers` payload extension — closing the gap from "reaches pre-submit" to "completes the application"

**Status:** Draft
**Phase:** 7 of 7 (extends `specs/000-project-overview.md`)

## Problem
The brief's mission says the agent should "navigate and complete a live job application." Today the agent fills the standard contract (name / email / phone / location / work_auth / LinkedIn — closed by spec 006), declines EEO, and answers a curated set of textarea-shaped open questions via LLM. **Screening questions** ("Do you have 5+ years of PM experience?", "Do you have 3+ years of healthcare experience?", and similar combobox / select / short-text screening fields) are left blank. This is "reaches pre-submit," not "completes."

The architectural framing matters here. The agent is a *faithful relayer* — the applicant authors the answers; the agent moves them into the form. Today's `Applicant` schema is a fixed slot list (name, email, …); `custom_answers` generalises that to arbitrary labels while preserving the relayer principle. No LLM inference about employment-history facts; the EEO and GDPR boundaries remain hard policy in code, not payload-driven.

`custom_answers` is the executor-side contract: upstream systems (structured profile, resume parser, LLM-driven question matcher) generate the per-form answers; the agent routes them to widgets safely without ever computing or inferring applicant facts itself. This boundary preserves the faithful-relayer principle even as the contract scales to arbitrary screening questions — and it's why the field is dict-shaped rather than a more specific schema. The agent isn't designed for end-users hand-typing screening answers per posting; it's the safe-execution layer for whatever upstream system computes "what to answer."

Spec 006 promoted LinkedIn out of the "what I'd do with more time" list. Spec 007 promotes `custom_answers` for the same reason — it's the cheap structural change that closes the most visible product gap, and it's the right shape: substring-match against form labels, dispatch through spec 005's shape-aware routing, with explicit exclusions guarding the safety properties already in code.

## Goals
- **Schema.** Add `custom_answers: dict[str, str] = Field(default_factory=dict)` to `Applicant`. `default_factory=dict` rather than `Optional[dict] = None` because the None-vs-{} distinction has no semantic meaning for a supplementary-data dict and downstream code is cleaner without the None-check.
- **Adapter.** Add `fill_custom_answers(root, custom_answers) -> int`. For each `(key, value)` pair: resolve candidate elements via `root.get_by_label(re.compile(re.escape(key), re.IGNORECASE))` (treat the user-supplied key as a literal substring, not a regex), filter against the exclusion set, gate on match-count, dispatch by widget shape.
- **Adapter — `detect_widget_shape` extension.** Add `"textarea"` and `"unsupported"` return values to the literal type. `"unsupported"` covers `<input type="checkbox|radio|file|date">` (and date-time variants); `"textarea"` covers `<textarea>`. Existing call sites that only check `combobox` / `native_select` keep their fallthrough behavior — verify by grep that no branch silently breaks on the new values.
- **Adapter — LLM double-fill guard.** Extend `enumerate_open_questions` to skip any textarea whose `input_value()` is non-empty. Without this guard, a `custom_answers`-filled textarea would be picked up by the LLM loop and overwritten — silent correctness bug. This is the simplest of the two guard options (no orchestrator state-passing required).
- **Orchestrator.** Insert `fill_custom_answers` between `select_eeo_decline` and the open-question loop. Returned count adds into `fields_filled`. Standard fields run first (so they win on overlap); EEO declines second; custom answers third; LLM open questions last.
- **Sample payload.** Add a small `custom_answers` example to `examples/payload.json` (≤3 entries — documentation, not exhaustive coverage). Concrete keys/values land at gate 5 after gate 1 inspection records the live label phrasing.
- **Unit tests.** New `tests/unit/test_custom_answers.py` (fixture-driven, single Chromium launch) covering: text_input dispatch, combobox dispatch, native_select dispatch, textarea dispatch, ambiguous-match skip with structured warning, exclusion of standard / EEO / resume / GDPR labels, unsupported-shape skip with warning, and the LLM-loop pre-fill guard. Extend `tests/unit/test_schemas.py` with a `custom_answers` validation case (default `{}` accepted; non-string values rejected).
- **E2E.** Bump `fields_filled` per form **only after** gate 6 live verification confirms the per-form count. Counts are determined by gate 1 inspection — different forms have different screening-field surfaces.

## Non-goals
- **LLM augmentation of `custom_answers` values.** The agent types whatever the payload provides verbatim. No "expand this terse answer" or "rewrite professionally." Out of scope — relayer-only.
- **Filling checkboxes, radio buttons, file inputs, date pickers via `custom_answers`.** Recognised explicitly via the new `unsupported` shape; the dispatcher logs `custom_answer_unsupported_shape` and skips. Adding these widget types is its own spec — each has a different semantic contract (consent vs. selection vs. upload vs. parsing).
- **GDPR / consent checkbox handling.** Hard policy exclusion in `fill_custom_answers`'s exclusion set. GDPR opt-in is legally caller-driven and the agent does not fill checkboxes anyway. Document this so reviewers know it's intentional, not an oversight.
- **Regex / glob keys in the dict.** Substring only, case-insensitive, treated as literal via `re.escape`. Power-user matching is a future spec.
- **`home_address` payload extension.** Listed under "what I'd do with more time" alongside `custom_answers` in spec 005. Out of scope here — a separate structured field.
- **Schema migration / backwards compatibility.** `default_factory=dict` makes the field optional from the caller's perspective; existing payloads remain valid without modification.
- **Standard-field override via `custom_answers`.** If the payload supplies `custom_answers["work_authorization"]` intending to override the standard-field path, the standard-field path runs first and the matching element is in the exclusion set by the time `fill_custom_answers` runs; that key logs `custom_answer_no_match`. Intentional — one source of truth per field, with overlapping payload data surfaced as a warning rather than a silent last-write-wins.

## Proposed design

> **Note on line numbers.** Symbols below are referenced by name. Line numbers drift across commits — locate by symbol.

### Files to modify
- **`src/api/schemas.py`** — `Applicant` gains `custom_answers: dict[str, str] = Field(default_factory=dict)`.
- **`src/adapters/greenhouse.py`** — new `fill_custom_answers(root, custom_answers)` helper; `detect_widget_shape` extended with `"textarea"` and `"unsupported"`; `enumerate_open_questions` adds the `input_value()` non-empty guard. Reuse `_type_into`, `select_combobox`, `_LABEL_RESOLVER_JS`, `_element_key`, `LABELED_QUESTION_FIELDS`, `EEO_LABEL_PATTERNS` — no parallel infrastructure.
- **`src/agent/orchestrator.py`** — `apply()` inserts the `fill_custom_answers` step (with a `step_started` timer and structured log line) after `select_eeo_decline` log, before the `if llm_client is not None:` open-question loop. Increments `fields_filled`.
- **`examples/payload.json`** — adds `custom_answers` with 1–3 illustrative pairs sourced from gate 1 Modern Health inspection.
- **`tests/unit/test_schemas.py`** — `custom_answers` default acceptance + non-string rejection cases.
- **`tests/unit/test_custom_answers.py`** (new) — fixture-driven dispatch + exclusion + guard tests. New file (rather than extending `test_widget_shape_dispatch.py`) because the surface is large enough to warrant its own fixture HTML and the test count would unbalance the existing file.
- **`tests/fixtures/greenhouse_custom_answers.html`** (new) — fixture covering the four shape branches plus exclusion-trap elements (a `#first_name` standard input, an EEO combobox, a resume `input[type="file"]`, a GDPR checkbox label, an `<input type="checkbox">` for the unsupported-shape branch).
- **`tests/e2e/test_modernhealth_happy_path.py`** — payload gains `custom_answers`, comment updated, assertion bumps per gate 6.
- **`tests/e2e/test_iframe_embedded_dry_run.py`** (Tucows) — payload + assertion conditional on gate 1 finding screening fields.
- **`tests/e2e/test_legacy_domain_dry_run.py`** (Transcarent) — same conditional.
- **`tests/e2e/test_eu_subdomain_dry_run.py`** (Valtech) — same conditional.

### Files NOT to modify
- `OPEN_QUESTION_EXCLUSIONS` — the existing exclusion list is not the mechanism here. `fill_custom_answers` builds its own exclusion set from `SELECTORS`, `LABELED_QUESTION_FIELDS`, `EEO_LABEL_PATTERNS`, `#demographic-section`, `input[type="file"]`, `button[type="submit"]`, and the new GDPR label pattern.
- `select_combobox`, `_type_into`, `_LABEL_RESOLVER_JS` — no change. Spec 007 is a customer of these helpers.
- `human.type_with_jitter` — reused for the textarea branch via the same pattern as `fill_open_question`.

### `fill_custom_answers` — match-count gate

For each `(key, value)` pair:

1. Resolve candidate elements: `root.get_by_label(re.compile(re.escape(key), re.IGNORECASE))`.
2. Filter candidates against the exclusion set (built once per call — see below).
3. **Match-count branches:**
   - `0` filtered candidates → `log.warning("custom_answer_no_match", step="fill_custom_answers", key_preview=key[:80])`. Skip. (Includes the case where the key matched a standard / EEO / resume / GDPR field that got filtered out — surfaces overlap-with-standard-fields as a no-match warning by design.)
   - `2+` filtered candidates → `log.warning("custom_answer_ambiguous", step="fill_custom_answers", key_preview=key[:80], matched_count=N, matched_labels=[…cap 5])`. Skip. Visible incompleteness > fictional fills. The capped label list is critical — a generic "ambiguous" log doesn't tell the reviewer which labels collided; the actual labels do.
   - `1` filtered candidate → proceed to dispatch.
4. Dispatch on `detect_widget_shape(element)`:
   - `combobox` → `select_combobox(element, value)`.
   - `native_select` → `element.select_option(label=value)`.
   - `textarea` → `human.type_with_jitter(element, value)` then `element.press("Tab")`. Pattern mirrors `fill_open_question`.
   - `text_input` (default-safe) → `_type_into(element, value)`.
   - `unsupported` → `log.warning("custom_answer_unsupported_shape", step="fill_custom_answers", key_preview=key[:80], element_tag=…)`. Skip. No fill, no exception.
5. Increment count. `log.info("custom_answer_filled", step="fill_custom_answers", key_preview=key[:80], shape=…)`.

### Exclusion set (computed once per call)

The matcher must never touch:

- **Standard fields** — IDs `#first_name`, `#last_name`, `#email`, `#phone`, `#preferred_name`, plus elements resolved by the `LABELED_QUESTION_FIELDS` regex patterns (`location_city`, `work_authorization`, `linkedin_url`). `fill_standard_fields` owns these.
- **EEO** — anything inside `#demographic-section`, plus elements whose label matches any pattern in `EEO_LABEL_PATTERNS` (gender / race / hispanic / veteran / disab). `select_eeo_decline` owns these; the agent must never type substituted values into a protected-class field.
- **Resume** — `input[type="file"]`. Owned by `upload_resume`.
- **Submit** — `button[type="submit"]`. Owned by `click_submit`.
- **GDPR / consent** — labels matching `r"\b(gdpr|consent|terms|privacy policy|agree to)\b"`. Hard policy: GDPR opt-in is legally caller-driven and the agent does not fill checkboxes regardless.

Implementation: enumerate excluded elements up front, build a set of `_element_key(...)` strings, and filter the candidate list against that set before the match-count gate. Same dedup primitive `select_eeo_decline` already uses cross-stage.

### `detect_widget_shape` — `"unsupported"` branch enforcement

Today's implementation returns `text_input` for unknown shapes — the loud-failing default-safe-branch (per `feedback_default_safe_branch.md`). For checkbox / radio / file / date inputs this default is wrong: typing characters into a checkbox would produce a worse failure than the existing visible-miss behavior. The fix is concrete:

- Recognise `<input type="checkbox">`, `<input type="radio">`, `<input type="file">`, `<input type="date">` (plus `datetime-local`, `time`, `week`, `month`) via `tagName + type` evaluation in the same JS block that returns the existing shapes.
- Return `"unsupported"` for those.
- `text_input` remains the genuinely-unknown fallback.

`fill_custom_answers` is the only current caller that branches on `unsupported`. `fill_standard_fields` already enumerates a closed set of expected shapes (text_input / combobox / native_select for the labeled-question fields it owns) — its callsite isn't reachable for an unsupported shape because the standard fields are all known shapes. Verify by grep that no other call site needs an `unsupported` branch.

### `enumerate_open_questions` — pre-fill guard

After candidate textareas pass the existing exclusion + label-shape filters, add:

```python
if (await textarea.input_value()).strip():
    continue
```

Playwright's `input_value()` works on `<textarea>`. Without this guard, a custom_answers-filled textarea (e.g. a Tucows free-form screening question that the caller chose to author themselves) would be picked up by the LLM loop and overwritten — a silent correctness bug. The guard is order-dependent: `fill_custom_answers` must run before the LLM loop, and the LLM loop must check `input_value` *after* the existing label filters (cheap filters first).

### Orchestrator wiring

```
fill_standard_fields → log "filled"            (fields_filled += standard_filled)
select_eeo_decline   → log "eeo_declined"      (fields_filled += eeo_declined)
fill_custom_answers  → log "custom_filled"     (fields_filled += custom_filled)   ← NEW
[LLM loop on enumerate_open_questions]         ← now respects pre-fill guard       (questions_answered += …)
human_pause
upload_resume
[click_submit if not dry_run]
```

## Edge cases
- **Caller supplies `custom_answers["work_authorization"]`.** Standard-field path runs first and consumes the element; exclusion set drops it; `custom_answer_no_match` warning. Intentional precedence — see Non-goals.
- **Caller supplies a key matching no form label.** `custom_answer_no_match` warning. Visible incompleteness; the screenshot will not show an answer for that field. Acceptable per the existing fill-conditionally rule.
- **Caller supplies a key matching multiple labels.** Ambiguous-match warning with the matched labels (cap 5) so the caller can disambiguate by picking a more specific substring. No element filled.
- **Form has a `<input type="checkbox">` whose label happens to match a custom_answers key.** `unsupported` shape, warning logged, skipped. The existing `text_input` default-safe-branch would have typed text into the checkbox — that's why the explicit `unsupported` branch is required, not optional.
- **Combobox option doesn't exist.** `select_combobox` is the surface here; review at gate 3 whether it loud-fails on a no-match filter or silently no-ops. If it currently silently no-ops, add a loud-fail before relying on it for `custom_answers` (a silent no-op would hide answer typos from the reviewer).
- **Native_select option doesn't exist.** Playwright's `select_option(label=...)` raises `TimeoutError` on no-match. Acceptable — surfaces as a 500 with screenshot in `artifacts/{run_id}/`.
- **Caller-supplied dict with a non-string value.** Pydantic `dict[str, str]` rejects at request validation, returns 422 via FastAPI's default envelope.
- **Form has zero `custom_answers`-eligible fields.** Loop iterates zero times, returns 0. No-op. No log spam (no candidates means no per-key warnings either; the dict was empty or the gate-1 inspection was wrong).
- **Caller supplies an empty dict.** `default_factory=dict` produces `{}`; `fill_custom_answers` returns 0 immediately. No log lines.

## Implementation order (gates)
1. **Gate 1 — fresh live form inspection.** Open Modern Health, Tucows, Transcarent, Valtech in a headed browser (or rerun the spec 003 gate-5 inspector script against each). Do NOT rely on existing `artifacts/` screenshots — old screenshots show what got filled, not every input present, and screening fields may sit below the fold. For each form, enumerate every fillable element that is NOT standard / EEO / resume / submit / GDPR / open-question-textarea. Record per-field: label text (verbatim, for picking a substring key), widget shape, required flag. Output a short table per form. This determines (a) the sample-payload contents and (b) the precise per-form e2e count bumps. Skipping this gate makes line bumps wrong.
2. **Gate 2 — schema change.** `Applicant.custom_answers`. `mypy src` + `pytest tests/unit/test_schemas.py` clean. Smallest diff.
3. **Gate 3 — adapter implementation.** Add `fill_custom_answers`, extend `detect_widget_shape` (`"textarea"` + `"unsupported"`), add `enumerate_open_questions` non-empty guard. After each: `pytest -m "not e2e"` + `mypy src` clean. Verify by grep that no existing caller of `detect_widget_shape` breaks on the new shape values.
4. **Gate 4 — orchestrator wiring.** Insert step. `pytest -m "not e2e"` + `mypy src` clean. **No e2e bumps yet** — the count assertions still match the pre-spec-007 surface because no payload supplies `custom_answers`.
5. **Gate 5 — sample payload update.** `examples/payload.json` gains `custom_answers` with the gate-1-confirmed Modern Health screening keys. Spot-check via `bash scripts/try.sh` against Modern Health locally — the `try.sh` flow exercises the full request path including dict validation.
6. **Gate 6 — live verification gate (load-bearing eyeball gate).** `bash scripts/try.sh` against Modern Health with `dry_run=true`. Verify by inspecting the `artifacts/{run_id}/` screenshot AND the structured log:
    - Each gate-5 `custom_answers` key visibly fills its target field on the screenshot.
    - The structured log shows `custom_answer_filled` lines with the expected `shape=…` values.
    - No `custom_answer_ambiguous` for the curated keys.
    - No `custom_answer_unsupported_shape` for the curated keys.
    - The LLM loop log shows zero textarea overwrites (any pre-filled textarea is skipped by the new guard).
    - EEO is still declined; standard fields still filled; resume still uploaded.

    Pause for user OK before proceeding. **Do not bump e2e assertions until this passes by eyeball.**
7. **Gate 7 — e2e assertion bumps + unit tests.** Bump `fields_filled` per form by the count gate 6 confirmed (per-form, not blanket). Land `tests/unit/test_custom_answers.py` covering the four shape dispatches, ambiguous-match skip, exclusion set, unsupported-shape skip, and the LLM double-fill guard.
8. **Gate 8 — final regression.** `uv run pytest -m "not e2e"` clean, `uv run mypy src` clean before claiming done.

## Test plan
- **Unit:** new `tests/unit/test_custom_answers.py` (fixture-driven, single Chromium launch) — text_input / combobox / native_select / textarea dispatch; ambiguous-match skip with structured warning capture; exclusion of standard / EEO / resume / GDPR labels; unsupported-shape skip; LLM-loop pre-fill guard. Extended `tests/unit/test_schemas.py` for `custom_answers` validation.
- **Manual E2E:** gate 6 — Modern Health screenshot showing screening fields filled, structured log clean.
- **Automated E2E:** Modern Health bumps to a count confirmed at gate 6. Tucows / Transcarent / Valtech bumps conditional on gate 1 + gate 6 findings.
- **Regression:** `pytest -m "not e2e"` and `mypy src` clean.

## Open questions / to verify during implementation
- **Modern Health screening-question label phrasing.** Settled at gate 1.
- **Whether Tucows / Transcarent / Valtech have any `custom_answers`-eligible fields.** Settled at gate 1. If a form has none, no e2e bump there; the test still proves the field-default `{}` path is no-op.
- **`select_combobox` behavior on a no-match filter.** Reviewed at gate 3 — if it silently no-ops, add a loud-fail before relying on it for `custom_answers`.
- **`detect_widget_shape` `unsupported` JS evaluation.** The `tagName + type` check needs to handle case-sensitivity and the missing `type` attribute (HTML default for `<input>` is `text`). Verify at gate 3 with the fixture.
- **Whether `enumerate_open_questions` already-non-empty guard surfaces any test-fixture regression.** The existing fixture has empty textareas; the guard should not change any current-state assertion. Verify at gate 3.

## Implementation findings

### Gate 1 — live form inspection (2026-05-03)

Probe: `scripts/probe_custom_answers_candidates.py` (local-only — `scripts/probe_*.py` is gitignored; the gate-1 inspection scripts are kept out of the shipped repo per the existing convention for ad-hoc verification tooling). Scopes inputs to non-chrome elements (drops `header / nav / [role="search"]` and `*-filter` ids), dedupes react-select hidden inner inputs by class-`select` ancestor, classifies into standard / EEO / resume / GDPR / LLM-textarea / candidate / hidden / page-chrome.

**Modern Health** (`/jobs/8465250002`, the e2e + sample-payload URL) — 6 candidates:
| Required | Shape       | Label                                                                   |
|---|---|---|
| * | combobox    | `Country*`                                                              |
| * | combobox    | `Do you have at least 5 years of professional Product Marketing experience? *` |
| * | combobox    | `Have you spent at least 3 years working in the healthcare industry?*` |
| * | text_input  | `Have completed any Product Marketing Certification programs? If you have, please list or describe.` |
|   | text_input  | `Website`                                                               |
|   | text_input  | `How did you hear about this job?`                                      |

The 5-year PM combo and 3-year healthcare combo (the user's reference targets) are present and required. "How did you hear about this job?" is a text_input here — the LLM exclusion still applies (LLM shouldn't fabricate sources) but the caller-supplied custom_answers path is legitimate for it.

**Tucows** — 4 candidates: `Country*`, `Have you previously worked for Tucows…`, `How did you hear about the opportunity?*`, `What are your salary expectations?*`. Three of four are required; "salary expectations" being a required text_input is exactly the case the LLM exclusion was added for — the caller can now supply it.

**Transcarent** — 8 candidates: `Country*`, `School`, `Degree`, `Discipline`, `End date year`, `Website`, `Home Address*`, `Will you now or in the future require sponsorship for employment visa status?*`. The education-history group (School / Degree / Discipline / End date) is per-row dynamic — `school--0` etc. — caller would need to supply per-row keys to fill multiple education entries; out of scope for v1 (single-row only).

**Valtech** — 0 candidates. Probe returns only 3 page-chrome elements and 0 application-form inputs; the application form was already noted as eligibility-deferred in spec 005 gate-4 (commit `ef1ed6b`). No e2e bump expected.

### Implications for sample payload (Gate 5)

`examples/payload.json` should add Modern Health's three required screening-question keys plus `Country` to demonstrate the universal-field case. Substring keys (chosen for specificity, not full label matching):

```json
"custom_answers": {
  "Country": "United States",
  "5 years of professional Product Marketing experience": "Yes",
  "3 years working in the healthcare industry": "Yes",
  "Product Marketing Certification programs": "Yes — completed Pragmatic Institute PMM in 2022."
}
```

Substring `"5 years of professional Product Marketing experience"` is specific enough not to collide with the 3-year healthcare label. Cert-programs key uses a substring of the prompt, not the literal `?` form, so `re.escape` doesn't matter here — but the test plan still covers a `?`-containing key.

### Implications for e2e count bumps (Gate 7)

- **Modern Health**: +4 (`Country*` + 5-yr PM + 3-yr healthcare + cert programs). Bumps `fields_filled` 10 → 14, assuming all four fill cleanly at gate 6.
- **Tucows / Transcarent / Valtech**: no bump. Their e2e payloads do not include `custom_answers` and their tests assert the existing counts.

### Gate 6 — live verification (2026-05-03)

**Run 1** with `custom_answers["Country"]` produced `fields_filled=13` (one short) and the structured log surfaced:

```
custom_answer_ambiguous  key_preview="Country"
                         matched_count=2
                         matched_labels=["Country*", "Phone*"]
```

The substring `Country` matched both Modern Health's intended `Country*` combobox AND the `intl-tel-input` phone widget's hidden country-code combobox (whose accessible name `Country` resolves via Playwright's `get_by_label`, while the DOM-ancestor label resolver surfaces the wrapping `<label>Phone*</label>`). The ambiguous-match skip behavior fired exactly as designed — surfaced the collision in structured logs with `matched_labels`, refused to fictionalize a fill.

**Caller-side fix** (more specific key: `Country*`) resolved without any adapter change. **Run 2** produced `fields_filled=14` with all four `custom_answer_filled` lines and zero warnings:

```
custom_answer_filled  key_preview="Country*"                                      shape=combobox
custom_answer_filled  key_preview="5 years of professional Product Marketing…"   shape=combobox
custom_answer_filled  key_preview="3 years working in the healthcare industry"   shape=combobox
custom_answer_filled  key_preview="Product Marketing Certification programs"     shape=text_input
custom_filled         count=4                                                     duration_ms=2523
```

This is evidence the design's surfacing contract works in production: an upstream system hitting this collision would see the warning in logs (with the actual matched labels capped at 5), iterate the key specificity, and proceed. The dict-shape and the `matched_labels`-in-warning structure are doing real work; this gate would have failed silently with a generic "ambiguous" message.

The finding belongs to a new gate-verification category — *design-working-as-intended* (vs. implementation bug or spec assumption error). First instance across the build; worth naming explicitly in the README's reflective section.

Considered but rejected (path B): adapter-side exclusion for elements inside `intl-tel-input` widgets. Rejected as scope creep — one third-party widget on one form, hard-coding it puts Greenhouse-third-party-widget knowledge in the wrong locus of responsibility (the executor, not the upstream answer-generator). Future forms with different phone libraries would need their own exclusions; whack-a-mole. The caller-side fix preserves the executor/upstream separation: agent routes safely, upstream owns key specificity. Same boundary as "the agent doesn't know if the applicant is eligible to work in Singapore."

## Implementation note
Spec 007 closes the gap from "reaches pre-submit" to "completes the application" without compromising the safety architecture. The applicant authors the answers; the agent relays them. Standard fields remain a hardcoded-strict subset (rejected URLs and emails fail at request validation); EEO and GDPR remain hard policy in code; LLM remains scoped to free-form prose.

After spec 007 lands, the build is feature-complete on the structured-data axis. The remaining ~10h of clock goes to README polish + Loom recording. Spec 005's "what I'd do with more time" list shrinks by one entry; `home_address` and the `work_authorization` schema split remain.
