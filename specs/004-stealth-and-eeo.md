# Spec 004: Stealth, human behavior tuning, and EEO decline policy

**Status:** Draft
**Phase:** 4 of 6 (per `specs/000-project-overview.md`)

## Problem
After spec 003 the agent is functionally complete on the happy path: it fills standard fields, drives comboboxes, answers open-ended questions via LLM, and stops at pre-submit. Three concerns remain before the agent is presentable to a reviewer evaluating "modular infrastructure" *and* bot-detection bypass:

1. **The browser still looks like automation.** `src/agent/browser.py` carries the literal note "No stealth patches yet — Spec 004." `navigator.webdriver` is `true`, `playwright-stealth` is not installed, the user-agent advertises HeadlessChrome, viewport is the same 1280×800 every run, and there are no plugin/language/timezone overrides. Greenhouse itself does not aggressively probe — our four sample forms reach pre-submit today without any of this — but the take-home brief explicitly evaluates bot-detection bypass and a stealth-job-application-platform team will check `navigator.webdriver` first.
2. **Typing is uniformly fast.** All three `press_sequentially` call sites — `_type_into` (greenhouse.py:141), `select_combobox` (:172), `fill_open_question` via the same path (:366) — pass `delay=20`. Real humans don't type at a perfectly uniform 20ms cadence, and the lack of inter-field pauses (the agent jumps to the next field the instant the prior one's `Tab` blur fires) is itself a signal. The 20ms constant also has nowhere to live: it's duplicated in three places and tunable in zero.
3. **EEO is excluded but not handled.** Spec 003's `OPEN_QUESTION_EXCLUSIONS` keeps the LLM out of `#demographic-section`, but the demographic comboboxes themselves remain unfilled. The intended behavior — and the project's stated non-goal of autofilling protected-class data — is to *actively select* "Decline to self-identify" on every demographic combobox the form exposes. ADR-0002 (`dry_run` defaults to `true`) becomes load-bearing in spec 004 for a non-obvious reason: with stealth on, jitter on, and EEO actively answered, a dry_run screenshot becomes visually indistinguishable from a real submission, and the dry_run boolean is the only guardrail against accidentally applying to a sample URL. Spec 004 must not weaken that.

These three features travel together because they share an evaluation surface (the reviewer reading the demo + code) and a shared insertion shape (browser fingerprint, every typing call, every form interaction). Splitting them across specs would force three separate gate-and-eyeball cycles for what is one coherent "make the agent presentable" pass.

## Goals
- **Stealth.** `playwright-stealth` (or equivalent) applied to every `BrowserContext` produced by `src/agent/browser.py:new_context`. A real-looking user-agent, an `Accept-Language` consistent with `locale="en-US"`, a timezone (`America/New_York` default, configurable), and a small viewport jitter on context creation (still within a sensible desktop range — e.g. width ∈ [1280, 1440], height ∈ [800, 900]). After spec 004 ships, `bot.sannysoft.com` (or equivalent) shows green on `navigator.webdriver`, plugins, languages, WebGL vendor, and the basic Chrome property checks. This is a one-time visual gate, not an automated test.
- **Human behavior module.** New `src/agent/human.py` exposing:
  - `async def type_with_jitter(locator, text)` — wraps `press_sequentially` with a per-character delay drawn from `[settings.human_delay_min_ms, settings.human_delay_max_ms]` (default `[15, 25]` — see budget discussion below). Single uniform-random per char; not Markovian, not key-pair-aware — the diminishing-returns line for a take-home stops well before keystroke modeling.
  - `async def human_pause()` — `asyncio.sleep` for a small randomized interval (default `[80, 250]` ms). Called between distinct form interactions (after each field fill, before EEO selection, before resume upload).
  - `async def scroll_into_view_then_click(locator)` — wraps `locator.scroll_into_view_if_needed()` + `locator.click()`. Replaces the bare `.click()` calls in `select_combobox` and the upcoming `select_eeo_decline`. Real humans scroll a field into view before clicking; bare-click works on viewport-fitting forms but fails silently or fires off-element on tall forms.
  - **Determinism toggle.** `settings.human_jitter_enabled` (default `true`); when `false`, `type_with_jitter` collapses to `delay=20` and `human_pause` becomes a no-op. Unit tests set the env to `false` to keep timing deterministic; e2e tests run with jitter on to verify the bounds hold within the 60s budget.
- **EEO decline policy.**
  - New `async def select_eeo_decline(root: FormRoot) -> int` in `src/adapters/greenhouse.py`. Returns the count of EEO comboboxes successfully declined.
  - Detection: two-stage. First, `#demographic-section [role="combobox"]` (the section-ID path — fast, deterministic, covers the majority case). Second, label-pattern fallback for forms whose demographic section uses a different ID or no wrapping section: any combobox whose associated label matches `EEO_LABEL_PATTERNS` (gender / race / ethnicity / hispanic / latino / veteran / disability — case-insensitive). Union the two sets, dedupe by element-handle, drive each with `select_combobox(root, trigger, "Decline")` (or the form's specific decline phrasing — see Implementation findings).
  - Per-combobox failure is non-fatal: log the miss with `step="eeo_decline"`, increment a skipped counter, continue. Honors the user's "default to safer-failing branch on dispatch" rule — silently typing the wrong demographic answer would be worse than skipping.
- **Orchestrator integration.** New step in `src/agent/orchestrator.py` between `fill_standard_fields` (line 48) and the open-question loop (line 58):
  ```python
  step_started = time.monotonic()
  declined = await greenhouse.select_eeo_decline(root)
  log.info("eeo_declined", step="select_eeo_decline", count=declined, duration_ms=_ms(step_started))
  fields_filled += declined
  ```
  Folded into `fields_filled` (rather than a new `eeo_declined` response field) to keep the response shape stable; the structured log carries the granular signal for any reviewer or operator who wants it.
- **Schema.** No `ApplyResponse` change. `Applicant` no longer needs to carry demographic fields (and never will — that's the policy).
- **Config.** `src/config.py` gains `human_delay_min_ms: int = 15`, `human_delay_max_ms: int = 25`, `human_pause_min_ms: int = 80`, `human_pause_max_ms: int = 250`, `human_jitter_enabled: bool = True`, `stealth_enabled: bool = True` (escape hatch for debugging), `timezone_id: str = "America/New_York"`. Also: `e2e_timeout_seconds: int = 120` for the jitter-on e2e budget — see Goals on the budget bump and gate 3 on calibration.
- **E2E budget bump.** Spec 004 raises the e2e per-test timeout from the implicit ~60s to **120s** as a secondary deliverable. Justification under "per-char overhead" below. Gate 3 measures actuals; if median run-time on Tucows lands well under 120s, narrow back in a follow-up.
- **Dependencies.** `playwright-stealth` added to `pyproject.toml`. Pinned to a known-good version (see Open questions on pin vs drift).
- **Unit tests.**
  - `tests/unit/test_human.py` — statistical bounds on `type_with_jitter` (delays drawn within bounds, jitter-disabled mode collapses to 20ms), `human_pause` similarly, `scroll_into_view_then_click` calls scroll-then-click in the right order against a Playwright fake.
  - `tests/unit/test_eeo_decline.py` — `tests/fixtures/greenhouse_modern_eeo.html` with three EEO comboboxes (gender, race, veteran). Assert all three decline-selected. A second fixture variant without `#demographic-section` (label-pattern fallback only) — assert still all three caught. A negative fixture (a non-EEO combobox accidentally label-matching `r"gender"` — e.g. an unrelated marketing question) is a documented test gap, not added; we accept the risk and surface in Implementation findings.
- **E2E.** No new e2e files. The existing four (Modern Health, Valtech, Tucows, Transcarent) must continue to pass with stealth + jitter on. Their `fields_filled` assertions will tick up by the count of EEO declines on each form (gate 5 inspection sets the per-form numbers — see Implementation order).

## Non-goals
- **Captcha solving.** Out of project scope per spec 000. Cloudflare/Turnstile/hCaptcha → 503 (spec 005's wiring; spec 004 doesn't touch).
- **Per-form / per-employer bot-detection-mode tuning.** Generic stealth only. If a sample form actively probes for headless tells beyond what `playwright-stealth` covers, that's spec 005+ territory or a documented limitation.
- **Granular error mapping** (`BotBlocked` → 503, `FieldNotFound` → 422, `LLMError` → soft-fail confirmed). Spec 005.
- **Proxies, residential IPs, fingerprint randomization at IP level.** Already a non-goal in spec 000; viewport jitter and locale variation are the spec 004 surface, IP rotation is not.
- **LLM-driven EEO answers.** Forever non-goal. Spec 003's `OPEN_QUESTION_EXCLUSIONS` and spec 004's `select_eeo_decline` together enforce: the LLM never sees a demographic field, and the decline value is hardcoded, not generated.
- **Mouse-movement simulation.** `scroll_into_view_then_click` is the only mouse-shaped helper. Bezier-curve mouse paths, hover dwells, etc. add complexity without a take-home-relevant detection win on Greenhouse. Out of scope; revisit if spec 005's URL allow-list adds an ATS that probes pointer events.
- **Keystroke-pair timing modeling.** Per-char uniform-random in `[15, 35]`ms is the helper; Markovian or key-pair-aware delays are diminishing returns past the take-home.
- **Persistent fingerprint pinning per applicant.** Each request gets fresh randomized viewport jitter; we don't store a "this applicant always has 1366×900" mapping. Single-shot agent (spec 000), single-shot fingerprint.
- **Disabling `dry_run` default.** ADR-0002 stays. Spec 004 introduces no path that bypasses the dry_run check.

## Proposed design

> **Note on line numbers.** Line numbers in this section reference the spec-003 close state. Spec 003 landed 10+ commits in `orchestrator.py` and `greenhouse.py` and the targets will drift further before spec 004 implementation begins. **Locate by symbol (function or constant name), not by line number.**

### Files to modify

**`src/agent/browser.py`**
Apply `playwright-stealth` to the new context. Add UA, Accept-Language, timezone, viewport jitter:
```python
from playwright_stealth import stealth_async
import random

async def new_context(playwright, *, headless=None):
    settings = get_settings()
    use_headless = settings.headless if headless is None else headless
    browser = await playwright.chromium.launch(headless=use_headless)
    try:
        viewport = {
            "width": random.randint(1280, 1440),
            "height": random.randint(800, 900),
        } if settings.stealth_enabled else {"width": 1280, "height": 800}
        context = await browser.new_context(
            viewport=viewport,
            locale="en-US",
            timezone_id=settings.timezone_id,
            user_agent=_real_chrome_ua(),
            extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
        )
        if settings.stealth_enabled:
            await stealth_async(context)
        context.set_default_timeout(settings.default_timeout_ms)
        try:
            yield context
        finally:
            await context.close()
    finally:
        await browser.close()
```
`_real_chrome_ua()` returns a recent stable Chrome string; pinned in code, not env-driven, because mismatched UA-vs-actual-Chromium-version is itself a tell.

**`src/agent/human.py` (new)**
```python
import asyncio, random
from playwright.async_api import Locator
from src.config import get_settings

async def type_with_jitter(locator: Locator, text: str) -> None:
    settings = get_settings()
    if not settings.human_jitter_enabled:
        await locator.press_sequentially(text, delay=20)
        return
    # Per-char uniform delay; one press_sequentially call with the median delay
    # is NOT equivalent — it would type at uniform cadence. Drive char-by-char.
    for ch in text:
        await locator.press(ch, delay=random.randint(
            settings.human_delay_min_ms, settings.human_delay_max_ms,
        ))

async def human_pause() -> None:
    settings = get_settings()
    if not settings.human_jitter_enabled:
        return
    await asyncio.sleep(random.randint(
        settings.human_pause_min_ms, settings.human_pause_max_ms,
    ) / 1000)

async def scroll_into_view_then_click(locator: Locator) -> None:
    await locator.scroll_into_view_if_needed()
    await locator.click()
```
Trade-off — `locator.press(ch, delay=…)` per-char is slower than `press_sequentially(text, delay=median)` because of the round-trip overhead per char, but it's the only way to get true per-char jitter via Playwright. The honest budget calculation, summed for Tucows (the worst case in the verified set):

| Component | Estimate |
|---|---|
| Typing — 3 textareas × ~120 words × ~5 chars/word × ~25ms median delay | ~45s |
| Per-char Playwright round-trip overhead — ~1800 chars × ~20ms | ~36s |
| LLM API calls — 3 textareas, sequential `answer_question` calls | ~10–15s |
| Combobox interactions — work_authorization × open + filter + click | ~3–5s |
| EEO declines (~3 demographic combos at click + type-decline + commit) | ~10–15s |
| Inter-field human pauses (~10 fields × ~165ms median) | ~2s |
| Standard fields, resume upload, screenshot, navigation | ~5s |
| **Total** | **~110–125s** |

This blows past the implicit ~60s e2e budget. Two responses: (1) drop `human_delay_max_ms` from the originally-proposed 35 to **25** so the typing-time component sits at the lower estimate, (2) bump the jitter-on e2e timeout to **120s** as a spec-004 deliverable. Gate 3 is the calibration step: measure actual wall-clock on Tucows; if the measurement lands well under 120s, narrow back in a follow-up commit. If it lands at or above 120s, the next levers (in order) are: drop `max_ms` to 20, drop the per-char `press(ch)` to chunked `press_sequentially` with per-word jitter (less faithful, much faster), or remove jitter from textareas only (open-question typing dominates the budget; standard fields are cheap regardless).

Two cheaper levers exist that the spec rejects: (a) parallelizing the LLM calls — would shave ~10s but breaks the sequential typing model and adds error-handling complexity for zero detection-bypass benefit; (b) removing `human_pause` between fields — saves ~2s and removes the most-human-shaped signal. Neither is worth it.

**`src/adapters/greenhouse.py`**
- Three call sites change: `_type_into:141`, `select_combobox:172`, `fill_open_question` (same `_type_into` shape) — replace `press_sequentially(value, delay=20)` with `await human.type_with_jitter(locator, value)`. Also: route the bare `.click()` in `select_combobox:166` and `select_combobox:179` through `scroll_into_view_then_click`.
- Add `EEO_LABEL_PATTERNS` constant near `COMBOBOX_FIELDS`:
  ```python
  EEO_LABEL_PATTERNS = (
      r"gender",
      r"\brace\b|ethnicit",
      r"hispanic|latin",
      r"veteran",
      r"disab",
  )
  EEO_DECLINE_VALUES = (
      "Decline To Self Identify",
      "I don't wish to answer",
      "I prefer not to disclose",
      "Prefer not to answer",
      "Decline to self-identify",
  )
  ```
  Decline phrasing varies per Greenhouse template. Order matters: the most common phrasings on Greenhouse today are "Decline To Self Identify" (note capitalization, no hyphen — race/ethnicity sections) and "I don't wish to answer" (veteran/disability sections), so they lead the tuple. The function tries values in order; the first that produces a matching `role="option"` wins. Every entry is a full standalone decline phrase — no partial-phrase entries (see Edge cases on the disability-section trap).
- Add `select_eeo_decline(root) -> int`:
  ```python
  async def select_eeo_decline(root: FormRoot) -> int:
      triggers: list[Locator] = []
      # Stage 1: section-ID path.
      section_combos = root.locator('#demographic-section [role="combobox"]')
      for i in range(await section_combos.count()):
          triggers.append(section_combos.nth(i))
      # Stage 2: label-pattern fallback. Union, dedupe by element handle.
      seen_handles = set()
      for t in triggers:
          seen_handles.add(await t.element_handle())
      for pattern in EEO_LABEL_PATTERNS:
          candidate = root.get_by_label(re.compile(pattern, re.IGNORECASE)).first
          if await candidate.count() == 0:
              continue
          handle = await candidate.element_handle()
          if handle in seen_handles:
              continue
          seen_handles.add(handle)
          triggers.append(candidate)
      declined = 0
      for trigger in triggers:
          for value in EEO_DECLINE_VALUES:
              try:
                  await select_combobox(root, trigger, value)
                  declined += 1
                  break
              except FieldNotFound:
                  continue
          else:
              # No decline phrasing matched — log and skip. Default-safe:
              # never type a substituted value into a demographic field.
              ...  # logger handled at orchestrator
      return declined
  ```
- Extend `OPEN_QUESTION_EXCLUSIONS`: replace the bare `"#demographic-section *"` line with also-label-pattern exclusions, so a label-pattern-matched EEO field is excluded from the LLM pipeline even when no `#demographic-section` wrapper exists. Implementation: `enumerate_open_questions` already does ancestor-aware filtering; extend it to also reject candidates whose resolved label matches any `EEO_LABEL_PATTERNS` entry.

**`src/agent/orchestrator.py`**
Insert between line 54 and 56:
```python
step_started = time.monotonic()
declined = await greenhouse.select_eeo_decline(root)
fields_filled += declined
log.info("eeo_declined", step="select_eeo_decline", count=declined, duration_ms=_ms(step_started))
await human.human_pause()
```
Also: route `enumerate_open_questions` and `upload_resume` through a `human_pause()` call between them (so the agent doesn't jump from "answer last question" to "upload resume" with zero think-time).

**`src/config.py`** — add the six new settings listed under Goals.

**`pyproject.toml`** — add `playwright-stealth` (see Open questions on pin choice).

**`tests/fixtures/greenhouse_modern_eeo.html`** — three `role="combobox"` triggers labeled "Gender", "Race / Ethnicity", "Veteran Status", each with a "Decline to self-identify" option among others. A second variant without the `#demographic-section` wrapper to exercise the label-pattern fallback.

**`tests/unit/test_human.py`** — set `HUMAN_DELAY_MIN_MS=10`, `HUMAN_DELAY_MAX_MS=12` via env, type a 20-char string, assert total elapsed ∈ [200, 240]ms (with slack); assert jitter-disabled mode hits exactly 20ms × n + tolerance. Tiny statistical surface, not a flake risk.

**`tests/unit/test_eeo_decline.py`** — load both fixture variants, assert `select_eeo_decline` returns 3, assert each combobox shows the decline option committed.

### What does NOT change
- `select_combobox` signature — same `(root, trigger, value)`.
- `OPEN_QUESTION_EXCLUSIONS` shape — additive only, per spec 003 line 267.
- `ApplyRequest` / `ApplyResponse` schemas.
- `detect_platform` and the iframe / EU / legacy machinery from spec 002.
- `LLMClient` and the open-question pipeline from spec 003.
- ADR-0002. Dry-run stays the default; spec 004 introduces no opt-out path.

## Edge cases
- **Stealth probe shows yellow on a single check (e.g. WebGL vendor).** `playwright-stealth` covers the high-value tells (`navigator.webdriver`, plugins, languages, Chrome props). A residual yellow on WebGL or canvas is acceptable for a take-home; document and move on.
- **Stealth library lags Playwright.** `playwright-stealth` is community-maintained and historically lags by 1–2 minor Playwright versions on patches. Pin Playwright + `playwright-stealth` together to the last verified-compatible pair. See Open questions.
- **Jitter pushes Tucows past the e2e budget.** Tucows is the current worst case (3 textareas, ~120 words each, ~5 chars/word). The full budget breakdown (per-char Playwright round-trip, LLM calls, EEO declines, pauses) is in the per-char overhead trade-off block above; spec 004 ships with `human_delay_max_ms = 25` and a 120s e2e timeout to accommodate the realistic upper bound. Gate 3 measures actuals; the first lever if the measurement still misses is to drop `human_delay_max_ms` to 20, then to chunk per-word instead of per-char, then to remove jitter from textareas only — not to remove jitter entirely.
- **EEO combobox has no "Decline" option.** Some forms phrase it "I don't wish to answer" or, rarely, no decline at all. The function tries `EEO_DECLINE_VALUES` in order and skips the field if none match. Logged at WARN; counts toward neither `fields_filled` nor a failure. Honors default-safe-branch.
- **Disability sections require full decline-phrase match.** Greenhouse's standard disability question — "Do you have a disability?" — has options like "Yes, I have a disability", "No, I do not have a disability", and "I don't wish to answer". The decline is the third option; **"No, I do not have a disability" is NOT a decline** — it's an active negative health declaration the agent has no business asserting on the applicant's behalf. Substring matching on partial phrases ("no", "not", "do not") would catch the wrong option here. `select_combobox` does case-insensitive substring match on the full `value` argument, so this is only safe as long as `EEO_DECLINE_VALUES` ships only full standalone decline phrases (e.g. "I don't wish to answer", "Decline To Self Identify"). Discipline: **never add a partial-phrase entry to `EEO_DECLINE_VALUES` to "be more flexible"** — every entry must be a full decline phrase that cannot collide with an affirmative or negative option. If a future form's decline phrasing isn't covered, append the full new phrase to the tuple, don't widen with a fragment.
- **Label-pattern fallback false-positives.** Pattern `r"gender"` could match an unrelated combobox (rare on Greenhouse; recruiters don't ask non-EEO gender-shaped questions). The decline-phrasing match in stage 2 acts as a second filter — a non-EEO combobox won't have "Decline to self-identify" among its options, so `select_combobox` raises `FieldNotFound` and the field is skipped. Two-gate filter: pattern match AND decline-phrasing-found.
- **Stealth disabled via env.** `STEALTH_ENABLED=false` reverts to spec 003 behavior (hardcoded viewport, no UA override, no `stealth_async`). Used for debugging and for unit tests where the stealth init adds noise. Intentionally documented; not a default.
- **Honeypot demographic fields.** Some Greenhouse forms include a hidden EEO combobox to trap bots that auto-decline blindly. The `display:none` / off-screen filter in spec 003 already handles this for textareas; extend the same filter to EEO combobox detection so we don't decline a hidden field. Detection check: skip any trigger where `await trigger.is_visible()` is false.
- **`navigator.webdriver` patched but `--enable-automation` flag still set.** Chromium's automation flag survives some stealth implementations. Verify in gate 1; if needed, launch with `args=["--disable-blink-features=AutomationControlled"]`.
- **Viewport jitter narrows on small screens.** A reviewer on a 13" laptop running headed mode may see the form rendered at 1440×900 awkwardly. Headed mode is dev-only; default headless is unaffected. Documented.

## Implementation order (gates)
This sequence honors the user's verify-before-ship rule: stealth and EEO both need eyeball gates before downstream code can rely on them.

1. **`playwright-stealth` install + browser.py wiring + visual gate.** Apply stealth, set UA / locale / timezone / viewport-jitter. Run `bash scripts/try.sh` against `https://bot.sannysoft.com` with a custom URL (or any equivalent probe). Take a screenshot. Verify: `navigator.webdriver` green, plugins green, languages green, WebGL not red, Chrome property checks green. This is the only gate before the rest can be built on top.
2. **`src/agent/human.py` extracted + unit tests pass.** Pure refactor at this gate: replace the three `delay=20` call sites in `greenhouse.py` with `human.type_with_jitter` calls *in jitter-disabled mode*. All existing unit tests must still pass with byte-equivalent timing. This is the regression checkpoint before any randomness lands.
3. **Jitter on + bounds-test the four e2es.** Flip `HUMAN_JITTER_ENABLED=true`, set the e2e per-test timeout to 120s, run the four existing e2es. Verify each reaches pre-submit. **Measure actual wall-clock per test** and record it under Implementation findings — that measurement is the calibration input for whether to keep `human_delay_max_ms = 25` / 120s budget, narrow back, or escalate to the cheaper jitter strategies (chunk per-word, textareas-only jitter). If Tucows lands above 120s with `max_ms = 25`, drop to 20 before any other lever.
4. **EEO fixture-driven unit test passes.** `select_eeo_decline` against `tests/fixtures/greenhouse_modern_eeo.html` (both variants). All three EEO combos declined; both detection stages exercised.
5. **EEO live eyeball gate.** Identify a sample form with a visible demographic section (Modern Health may have one — spec 003's gate 5 inspection didn't surface it, so this gate includes a 60-second browser inspection of all four sample forms before wiring). Run the orchestrator end-to-end with EEO selection enabled. Take the dry_run screenshot. Verify each demographic combobox shows "Decline to self-identify" (or whichever phrasing matched) committed.
6. **Wire orchestrator + update e2es.** Update `fields_filled` assertions per gate-5 findings. Verify all four e2es still hit pre-submit.
7. **`pytest -m "not e2e"` and `mypy src` must pass before claiming done.**

## Test plan
- Unit: `test_human.py` (jitter bounds, deterministic toggle, scroll-then-click order), `test_eeo_decline.py` (both fixture variants). All run without network or browser.
- Manual: gate 1 visual stealth probe against `bot.sannysoft.com`. Gate 5 visual EEO selection on a live sample form with a demographic section. Both screenshots saved to `artifacts/spec-004/` for the demo write-up.
- Automated E2E: existing four e2es with stealth and jitter on. `fields_filled` assertions updated per gate-5 EEO findings.
- Regression: `pytest -m "not e2e"` and `mypy src` clean.

## Open questions / to verify during implementation
- **Determinism vs randomness in tests.** The proposal: jitter is opt-in at the test layer via `HUMAN_JITTER_ENABLED=false` (deterministic 20ms cadence) for unit tests, and on for e2e tests with a conservative upper bound (`max_ms = 25`) and a 120s per-test timeout. The unit tests for `test_human.py` itself flip jitter on but with tight bounds (`[10, 12]`) so the statistical assertion is essentially deterministic. Gate 3 is the calibration step on Tucows (worst case in the verified set); the lever order if it misses is `max_ms` 25 → 20, then per-word chunking, then textareas-only jitter, then removing `human_pause`, then removing the jitter envelope. The 120s budget is the secondary deliverable spec 004 ships if calibration confirms it; if gate 3 measures lower, narrow back in a follow-up.
- **EEO field detection: section-ID vs label-pattern.** The proposal is *both*, unioned. Section-ID (`#demographic-section [role="combobox"]`) is fast and deterministic but only catches forms that use that specific section ID. Label-pattern (gender / race / veteran / disability / hispanic) is slower and carries false-positive risk but catches forms whose demographic section uses a different ID or no wrapping section. The two-gate filter — pattern match AND decline-phrasing-among-options — keeps the false-positive risk low (a non-EEO combobox won't have "Decline to self-identify" as an option, so it'll skip). Verify in gate 5 against all four sample forms; if one form's demographic section uses a unique ID (e.g. `#self_identify`, `#voluntary_disclosure`), add it to a `EEO_SECTION_SELECTORS` tuple rather than relying on label-pattern alone.
- **`playwright-stealth` pin vs drift.** The library is community-maintained and historically lags Playwright by 1–2 minor versions on patches; an unpinned `playwright>=1.49` paired with a floating `playwright-stealth` is a known broken combination over time. The proposal: pin both together to the last release-pair I verified working (e.g. `playwright==1.49.x` and `playwright-stealth==2.0.x` — exact pin determined at gate 1). Document the upgrade discipline ("when bumping Playwright, also bump and re-verify playwright-stealth") in CLAUDE.md so a future maintainer knows the pair is load-bearing. Considered alternative: hand-roll the four `navigator.webdriver`-shaped patches inline in `browser.py` and skip the dep. Rejected — the maintenance cost of tracking Chromium changes ourselves exceeds the cost of pinning a third-party library that already does it.
- **Per-char `locator.press(ch)` overhead.** True per-char jitter requires per-char round-trips (Playwright's `press_sequentially` accepts only a single delay constant). Each round-trip is ~20ms of overhead on top of the typing delay — the dominant component of the budget breakdown above. Gate 3 measures the actual hit on Tucows; if the e2e exceeds the 120s budget even at `max_ms = 25`, the fallback is to chunk per-word: `press_sequentially(word, delay=jittered)` per word, with a different `delay=` per word. Less faithful to keystroke timing (uniform within a word), much cheaper (one round-trip per word vs per char). Documented as a planned lever, not the default.
- **Decline phrasing drift across forms.** `EEO_DECLINE_VALUES` ships with three phrasings. If gate 5 surfaces a form using a fourth, append rather than refactor — the tuple is order-iterated and substring-matched, identical to spec 003's `COMBOBOX_FIELDS` discipline.
- **Visible-honeypot collision.** Honeypot detection (`is_visible()` filter) is in scope; the trickier case is a *real* EEO field deliberately hidden until a parent expander is clicked. Untested in our verified set; documented as a Spec 005 watchpoint rather than handled defensively here.

## Implementation findings (recorded as gates execute)

- **Gate 1 (stealth library choice).** PyPI maintenance check: `playwright-stealth` (Berstend port) v2.0.3 last released 2026-04-04 (~30 days stale); `tf-playwright-stealth` (AgentQL fork) v1.2.0 last released 2025-06-13 (~11 months stale). Original chosen for active maintenance — fork was the contingency, not needed. v2 API shape: `await Stealth().apply_stealth_async(context)` per-context (replaces v1's `stealth_async(context)`). UA pinned to `Chrome/131.0.0.0` to match Chromium 131 that Playwright 1.49 ships — UA-vs-binary mismatch is itself a tell. Defensive `--disable-blink-features=AutomationControlled` flag passed to `chromium.launch()` per spec edge case.

- **Gate 1 (probe results).** Visited `bot.sannysoft.com` with stealth on. All five high-value tells green: `navigator.webdriver` missing, `WebDriver Advanced` passed, Chrome runtime present, `Plugins Length` = 3, `Languages` = `en-US,en`, WebGL vendor `Intel Inc.`, WebGL renderer `Intel Iris OpenGL Engine`. Screenshot at `artifacts/spec-004/stealth_probe.png`.

- **Gate 3 (Tucows median timing).** Three runs with `HUMAN_JITTER_ENABLED=true`, `human_delay_max_ms=25`: 78.21s, 75.10s, 79.60s. Median 78.21s, spread 4.50s — comfortably inside the 120s budget. Other forms (single run): Modern Health 9.33s, Valtech 11.30s, Transcarent 9.47s. Tucows ticked up to 79.88s post-EEO at gate 6 (still inside budget).

- **Gate 3 (regression #1 — `scroll_into_view_then_click` on iframe forms).** First Tucows run failed with `Locator.scroll_into_view_if_needed: Timeout 14995ms exceeded` waiting for the element to be "stable". Iframe-embedded forms can fail the stability check while still being clickable, because `click()` does its own implicit scroll as part of actionability checks. **Fix:** bounded the explicit scroll at 2s and tolerate `PlaywrightTimeoutError` — `click()` covers correctness. The "human-shaped" pre-scroll is now additive cadence rather than load-bearing correctness.

- **Gate 3 (regression #2 — per-char jitter required `press_sequentially(ch)` + `asyncio.sleep`).** Initial implementation used `locator.press(ch, delay=N)`, which had two bugs: (a) `delay` on `press()` is keystroke-hold duration, NOT inter-stroke gap — so jitter wasn't actually firing; (b) `press()` rejects multi-byte characters and Tucows surfaced this when an LLM answer contained an em-dash (`—`). **Fix:** switched to per-char `press_sequentially(ch)` with `asyncio.sleep(jittered_delay)` for the inter-stroke gap. Em-dash regression test added (`test_type_with_jitter_enabled_handles_multibyte_characters`). The bug would have shipped silently and crashed on the first production request whose LLM answer contained curly quotes or em-dashes — gate verification caught exactly the kind of bug it's designed to catch.

- **Gate 4 (latent `select_combobox` bug — `:visible` filter).** EEO is the first multi-combobox caller in the codebase. The existing `select_combobox` did `root.locator('[role="option"]').filter(has_text=...).first` — picks the first DOM match regardless of visibility. Worked silently when only one combobox was on the page; broke as soon as EEO opened a second combo with shared option text ("Decline To Self Identify" present on both gender and race) — `.first` would point into the closed gender listbox while race was active, and `wait_for(state="visible")` timed out forever. **Fix:** `:visible` pseudo-selector on the option locator. Latent bug exposed only by introducing a new multi-combobox use case — evidence for gate-verification value across feature additions.

- **Gate 5 (EEO multi-attempt loop refactor — open-once-scan).** Original spec design used a multi-attempt loop with `FieldNotFound` between `EEO_DECLINE_VALUES` values. Each failed attempt cost ~5s of timeout waiting AND corrupted react-select state via repeated open/close. For Tucows' 5 combos × ~3–4 failed attempts per combo, this produced **142s of EEO step alone** — pushing the e2e well over budget and producing flaky behavior. Refactored to **open-once-scan**: open each combobox listbox once, enumerate all visible options, match against `EEO_DECLINE_VALUES` in memory (regex alternation), click the first matching option. **200× improvement (142s → ~600ms)** AND structurally more robust — no state corruption possible because the listbox is only manipulated once per combobox. The architectural insight: when checking N candidate values against M concrete options, scanning M is fundamentally cheaper than typing-and-waiting for each of N.

- **Gate 5 (`EEO_DECLINE_VALUES` extended with three live-form phrasings).** Three independent forms, three variants of the same intent — Greenhouse phrasing fragmentation is real:
  - **"Decline to disclose"** — Tucows (all 5 combos: Gender / 2SLGBTQ+ / Disability / Veteran / ethnicity multi-select)
  - **"I do not want to answer"** — Transcarent disability (variant of "wish" → "want"; substring miss against the existing "I don't wish to answer")
  - **"I do not wish to answer"** — Modern Health pronouns (expanded form, no contraction; substring miss against "I don't wish to answer" because of apostrophe vs space)
  
  All three are full standalone decline phrases — appended per the spec discipline (never partial fragments). Substring-safety verified against each form's full option list before adding.

- **Gate 5 (inspection-vs-live gap on Modern Health).** Headless inspection probe with `wait_until="domcontentloaded"` + `networkidle` wait + scroll-to-bottom did NOT see `#demographic-section` on Modern Health. Live runs (after `fill_standard_fields` interaction) found 4 EEO combos. The section appears at runtime after the form is interacted with — Remix lazy-renders parts of the form. The gate's eyeball verification was load-bearing: pure DOM inspection would have under-counted EEO scope across the verified set. Future maintainers verifying EEO presence should run the orchestrator end-to-end, not a static probe.

- **Gate 5 (Tucows EEO step time).** Pre-refactor: ~142s with `declined=0` (failed multi-attempt loop). Post-refactor: ~600ms with `declined=5`. Tucows e2e total wall-clock at gate 6: 79.88s — including the 5 EEO declines, 3 LLM-answered textareas, work_authorization combo, and 4 standard fields.

- **Gate 6 (what is intentionally NOT filled — three categories).** Per-form audit during the gate-5 eyeball inspection surfaced several un-filled fields. Categorized:

  1. **Safety guardrails — yes/no employment-qualification screening.** Sponsorship combos (Transcarent "require sponsorship for visa", Valtech equivalent), previous-employment screens (Tucows "Have you worked previously for tucows or any subsidiaries"). Spec 003 gate-6 implementation findings already noted these as deliberately-not-wired: "auto-answering yes/no questions about employment qualifications carries misrepresentation risk that auto-answering 'why do you want to work here' does not." These remain non-goals for spec 004 and future specs — the applicant must answer themselves.

  2. **Safety guardrails — GDPR / consent (legal red zone).** Tucows "By submitting my application I consent to the collection, use…", Valtech "Review Valtech Recruitment Privacy Policy". Auto-clicking consent comboboxes on the applicant's behalf is not just out-of-scope, it's an active no-go — consent has legal force and must be the applicant's own action. Permanent non-goal across all specs.

  3. **Spec-005 deferrals — payload routing.** Two payload-shaped gaps:
     - **Home Address (Transcarent)** — text input. The `Applicant` schema has no `home_address` field; nothing to fill. Needs spec 005 schema extension.
     - **Valtech "Are you eligible to work in Singapore?"** — same label phrasing renders as a `react-select` combobox on Modern Health/Tucows/Transcarent but as a plain `<input type="text">` on Valtech. Already documented in spec 003 gate-6 findings as the dispatch-axis mismatch. Needs shape-aware dispatch (text-input vs combo) which is broader payload routing scope — spec 005.

  EEO scope clarification: gate-5 verification was scoped to demographic combos (gender / race / hispanic / veteran / disability / pronouns), which is correct. The decline discipline (full standalone phrases, never partial fragments, never negative answers) applies ONLY to demographic combos. The other unfilled fields above are not EEO and weren't expected to be in scope for spec 004.

- **Cross-spec gate-discipline tally.** The verify-before-ship gate pattern (specs 001–004) has now caught **six production-relevant bugs** that would have shipped silently otherwise:
  1. Spec 001 — `page.fill` doesn't commit React state on Modern Greenhouse (gate: live screenshot verification)
  2. Spec 002 — `set_input_files` race vs Greenhouse's async parse (gate: upload-confirm wait)
  3. Spec 003 — LLM fabrication trap on "How did you hear about this job?" single-line input (gate: LLM eyeball + DOM-signal narrowing)
  4. Spec 004 — `locator.press(delay=N)` was keystroke-hold not inter-stroke gap, plus rejects multi-byte chars (gate 3 em-dash regression)
  5. Spec 004 — `select_combobox`'s `.first` matched closed listbox options on multi-combobox pages (gate 4 EEO fixture)
  6. Spec 004 — EEO multi-attempt loop corrupted react-select state, 200× slower than open-once-scan (gate 5 Tucows live run)

  Pattern: each bug was latent and would not have surfaced in unit tests alone. Unit fixtures simulate one combobox; live forms have many. Unit tests use ASCII strings; LLM output has em-dashes. Headless inspection without form interaction misses lazy-rendered sections. The eyeball gates aren't ceremonial — they catch the gap between "the code works in isolation" and "the code works in production."

## Implementation note
Spec 004 is the last "make the agent presentable" spec before spec 005's error-mapping pass. After this lands, the agent looks human, types human, refuses to autofill protected-class data, and still defaults to dry_run. ADR-0002 is the load-bearing guardrail and `OPEN_QUESTION_EXCLUSIONS` is the load-bearing extension surface — neither is rewritten here, both grow.

The `human.py` module is intentionally narrow (three helpers). Adding mouse-curve simulation, hover dwell, or keystroke-pair modeling is a future spec, not a creep target — Greenhouse's bot detection surface doesn't reward that complexity, and the take-home brief evaluates judgment as much as feature count.
