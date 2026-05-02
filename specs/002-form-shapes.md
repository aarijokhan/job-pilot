# Spec 002: Form shapes — platform detection, iframe, EU & legacy domains

**Status:** Draft
**Phase:** 2 of 6 (per `specs/000-project-overview.md`)

## Problem
Spec 001 hits one Modern Greenhouse URL with one strategy. The take-home's sample list has 20 URLs across four families:

| Family | Host pattern | Sample |
|---|---|---|
| Direct | `job-boards.greenhouse.io/{co}/jobs/{jid}` | Modern Health (Spec 001) |
| Iframe-embedded | company URL with `?gh_jid={jid}` rendering a GH `<iframe>` | Tucows (the only `?gh_jid=` sample that actually iframes — see "Open questions") |
| EU subdomain | `job-boards.eu.greenhouse.io/{co}/jobs/{jid}` | Valtech |
| Legacy | `boards.greenhouse.io/{co}/jobs/{jid}` | Transcarent |

Orthogonally, Greenhouse runs two rendering platforms (Classic server-rendered vs Modern Remix/React) — see ADR-0003. The adapter currently bakes in the Modern text strategy; nothing detects the platform or branches.

Spec 002 makes the adapter shape-aware on two axes — **URL family** (which determines whether the form lives on the page or inside an iframe) and **render platform** (which determines how to commit input state) — without touching the orchestrator's call sequence beyond a one-line frame handoff.

## Goals
- `detect_platform(root) -> Literal["classic", "modern"]` lives in `src/adapters/greenhouse.py` and uses the ADR-0003 signals: `data-discover="true"` on the form, or any element with a class matching `remix-css-*`.
- `resolve_form_root(page) -> Page | Frame` lives in the same module: returns the Greenhouse iframe's content frame when one is present, else the page itself. Detection is by `iframe[src*="greenhouse.io"]`, not by URL pattern, so it generalises beyond the three known iframe samples.
- `fill_basic_fields`, `upload_resume`, `click_submit` accept `Page | Frame` (alias `FormRoot`). Each public function calls `detect_platform(root)` internally and dispatches; callers stay platform-unaware.
- The orchestrator gains exactly one new line after `page.goto(...)`: `root = await greenhouse.resolve_form_root(page)`. All adapter calls take `root`, not `page`. The final screenshot is still taken on `page` (the iframe parent).
- Unit tests cover `detect_platform` against saved HTML fixtures for both platforms — no network required.
- E2E tests cover at least one URL from each new family: one iframe URL, the Valtech EU URL, the Transcarent legacy URL. Each marked `@pytest.mark.e2e` (skipped by default).
- Extend the standard-fields surface beyond Spec 001's four: add `preferred_first_name` as an optional `Applicant` field with a fill-conditionally rule (fill only when both the form has the input *and* the payload has a value; otherwise skip silently).

## A note on `stopped_at="pre_submit"`
`stopped_at="pre_submit"` is **positional**, not validation-checked: it means the orchestrator stopped before clicking submit, not that the form is in a submittable state. `fields_filled` counts how many fields the adapter wrote successfully, not whether Greenhouse's required-field validation would pass. Real submit-readiness for any of the four sample forms depends on combobox fields (country, location_city, EEO) and per-employer required custom questions (LinkedIn, salary, consent, work-auth, GDPR). Both classes are spec 003+ territory; the e2e tests in this spec verify the adapter's reach to pre-submit, not the form's validity at that point.

## Non-goals
- Combobox / `react-select` dropdowns — Spec 003 (dropdowns travel with open-ended questions on the same Modern forms).
- `location_city` payload field — known requirement, but the underlying input on Valtech is `role="combobox"` with `aria-autocomplete="list"`. It's structurally identical to four other combobox fields in the project (`country` on every form, the EEO dropdowns, the work-authorization dropdown). Spec 003 ships a single combobox helper that handles all five; building a one-off helper here would be duplicative and would need to be torn out.
- LLM-driven open-ended question answering — Spec 003.
- Stealth patches, human-behavior tuning — Spec 004.
- EEO / "Decline to self-identify" handling — Spec 004.
- Granular error-code mapping beyond Spec 001's 200 / 500 — Spec 005.
- Concurrency, browser pooling.
- Per-platform separate adapter files — ADR-0003 says rebuild this when N=3 platforms exist, not yet.

## Proposed design

### Files to modify
- `src/api/schemas.py`
  - `Applicant` gains `preferred_first_name: str | None = None`. Optional, no validation beyond the type — the adapter decides whether to fill it.
- `src/adapters/greenhouse.py`
  - Add `FormRoot = Page | Frame` type alias.
  - Add `async def detect_platform(root: FormRoot) -> Literal["classic", "modern"]`.
  - Add `async def resolve_form_root(page: Page) -> FormRoot`.
  - Change `fill_basic_fields(page, applicant)` → `fill_basic_fields(root, applicant)`. Uses the Modern strategy (`press_sequentially` + `Tab`) unconditionally for now. `detect_platform` is still called so the dispatch infrastructure is exercised end-to-end, but the return value is intentionally discarded — see the implementation note below.
  - After the four required fields, conditionally fill `preferred_first_name` (selector `#preferred_name`). The fill-conditionally rule: skip silently when the payload value is missing OR the form doesn't have the input. Both checks must pass before typing. Increments `fields_filled` only when actually filled.
  - Same signature change for `upload_resume(root, path)` and `click_submit(root)`. Neither needs a platform branch.
- `src/agent/orchestrator.py`
  - One new line after `page.goto(...)`: `root = await greenhouse.resolve_form_root(page)`.
  - All three adapter calls take `root`. Screenshot still uses `page`.
- `examples/payload.json`
  - Adds `preferred_first_name` to the `applicant` block so `bash scripts/try.sh` exercises the conditional fill on forms that have the input (Valtech does; Modern Health doesn't — the conditional skip is what's verified there).
- `tests/fixtures/`
  - `greenhouse_modern.html` — hand-rolled minimal stub carrying both Modern signals (`data-discover` on the form, `remix-css-*` on a link). Asserts positive Modern detection.
  - `greenhouse_no_signals.html` — hand-rolled minimal stub with neither signal. Asserts the safety default (`"modern"`). Named for what it tests, not for "Classic" — there is no positive Classic signal, so a separate "classic fixture" would imply a code distinction the adapter doesn't make.
- `tests/unit/test_platform_detection.py` (new)
  - `detect_platform` returns `"modern"` for the Modern fixture (positive detection) and `"modern"` for the no-signals fixture (safety default). Both assertions are `"modern"` by design: there is no positive Classic signal to assert against — see the implementation note below.
- `tests/e2e/`
  - `test_iframe_embedded_dry_run.py` — Tucows 7664050003. Originally planned against Playlist (smallest payload of the three `?gh_jid=` samples), but probing showed Playlist and Instacart don't actually iframe-embed Greenhouse — Tucows is the only sample that does. See "Open questions".
  - `test_eu_subdomain_dry_run.py` — Valtech. Brief's `4807710101` was closed by 2026-05-02 (`?error=true`, same shape as Thumbtack in spec 001); swapped to live `4770631101` on the same EU host.
  - `test_legacy_domain_dry_run.py` — Transcarent 5842527004.
  - Each asserts the same shape as Spec 001's e2e: `status="success"`, `stopped_at="pre_submit"`, `fields_filled == 4`, screenshot exists.

### Detection logic
```python
async def detect_platform(root: FormRoot) -> Literal["classic", "modern"]:
    # ADR-0003 signals. Either is sufficient.
    if await root.locator('form[data-discover="true"]').count() > 0:
        return "modern"
    if await root.locator('[class*="remix-css-"]').count() > 0:
        return "modern"
    # Neither signal present. Default to "modern" — the Modern strategy
    # (press_sequentially + Tab) works on real Classic pages too, just
    # slower per character. A future GH variant we don't yet have a
    # signal for will silently get the wrong strategy if we default the
    # other way; spec 001 burned twice on silent wrong-state failures
    # (uncommitted page.fill, premature set_input_files return). Prefer
    # slow-and-right over fast-and-occasionally-wrong.
    return "modern"
```

### Iframe resolution
```python
GREENHOUSE_IFRAME_SELECTOR = (
    'iframe[src^="https://job-boards.greenhouse.io/"], '
    'iframe[src^="https://boards.greenhouse.io/"], '
    'iframe[src^="https://job-boards.eu.greenhouse.io/"]'
)
IFRAME_ATTACH_TIMEOUT_MS = 5_000


async def resolve_form_root(page: Page) -> FormRoot:
    iframe = page.locator(GREENHOUSE_IFRAME_SELECTOR).first
    try:
        await iframe.wait_for(state="attached", timeout=IFRAME_ATTACH_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        return page
    handle = await iframe.element_handle()
    if handle is None:
        return page
    frame = await handle.content_frame()
    if frame is None:
        return page
    await frame.wait_for_load_state("domcontentloaded")
    return frame
```

Two non-obvious choices the implementation forced:

1. **Host-prefix selector, not substring.** The original spec draft used `iframe[src*="greenhouse.io"]`. That false-positives on third-party iframes whose `src` includes a URL-encoded `parent=…greenhouse.io…` fragment — Modern Health embeds a Google API proxy iframe of exactly that shape, which would otherwise be picked as the form root. Anchoring on the host prefix and comma-listing the three known Greenhouse hosts is precise without losing the "DOM-detected, not URL-parsed" property: any future page that embeds GH on one of these three hosts still works without a code change.
2. **Brief `wait_for(state="attached")` instead of an immediate count check.** Greenhouse-embedded pages (Tucows) inject the iframe via parent-page JS *after* `domcontentloaded`, so an immediate count check returns 0 and we'd fall back to `page` incorrectly. The wait resolves immediately when the iframe is already attached, so direct/EU/legacy URLs only pay the full timeout when there's no Greenhouse iframe at all (which is correct — they don't have one). 5s is empirically enough for the Tucows case.

### EU and legacy domains
No code branch needed. Both serve the same form HTML as direct `job-boards.greenhouse.io`; the existing selectors and flow apply unchanged once `resolve_form_root` returns the right context (a `Page` in both cases). The only deliverable for these families is the e2e test that proves the assumption.

`ApplyRequest.job_url` is already typed as `HttpUrl` with no domain restriction, so no schema change is needed (Spec 005 will add a strict allow-list).

## Edge cases
- Iframe present but `content_frame()` returns `None` (timing) → fall back to `page`. The subsequent selector lookup will fail loudly with `FieldNotFound` rather than silently filling a non-existent form. Acceptable for v1.
- Page has multiple `greenhouse.io` iframes (unlikely in the sample set but possible on aggregator pages) → take the first. Document the limitation.
- `detect_platform` finds neither signal (e.g. GH ships a third platform variant or strips current markers) → defaults to `"modern"`, which works on real Classic pages too at a small per-character cost. The opposite default would silently wrong-strategy a future variant — that's the failure mode Spec 001 hit twice (`page.fill` not committing React state, `set_input_files` returning before the chip rendered). Slow-and-right beats fast-and-occasionally-wrong here.
- iframe samples that are also EU or legacy (none in current sample set, but mixing axes is allowed by design).

## Test plan
- Unit: `tests/unit/test_platform_detection.py` against the two fixture HTMLs.
- Manual E2E: `bash scripts/try.sh` swapping in one URL per family, verify each screenshot shows a filled form.
- Automated E2E (live network, opt-in): three new tests under `tests/e2e/`.
- Regression: existing Modern Health e2e must still pass with the refactored adapter.
- `pytest -m "not e2e"` and `mypy src` must pass.

## Open questions / findings during implementation

- **Classic-URL spike was inconclusive.** The planned `curl + grep` sweep across all 12 direct URLs returned only one apparent CLASSIC (Grammarly), but inspection showed Grammarly's response was a 12KB SPA shell with no form HTML at all — the absence of Modern markers reflects the page being JS-rendered, not actually being Classic. Reliable per-URL classification would require booting a browser per URL, which exceeded the spike budget. No Classic e2e was added; Classic is unverified against live samples and the no-signals unit fixture remains the only Classic-adjacent coverage.
- **Two of the three `?gh_jid=` samples are not iframe-embedded.** Probing Playlist, Instacart, and Tucows: only Tucows embeds the form via `<iframe src="https://job-boards.greenhouse.io/embed/job_app?…">`. Playlist's parent page never reaches `networkidle` (heavy JS, can't probe cheaply); Instacart's parent page surfaces zero Greenhouse iframes. The brief's grouping of all three as one family is at least loose — they may use different rendering shapes (JS-injected inline form, deferred fetch, click-to-reveal). Tucows is the iframe e2e target; Playlist and Instacart need a separate spec.
- **Iframe selector is host-prefix, not substring.** Documented above in "Iframe resolution" — Modern Health embeds a Google API proxy iframe with `parent=…greenhouse.io…` in its src, which the original substring selector false-positively matched.

## Implementation note
Spec 002 keeps `detect_platform`'s dispatch shape in place but doesn't branch on it yet — there is no positive Classic signal to trigger a Classic branch, and inventing one (e.g. "absence of Modern markers means Classic") would conflict with the safety default we explicitly chose: unknowns return `"modern"` because the Modern strategy works on real Classic pages too. A "classic" return value is therefore unreachable in spec 002, so a Classic dispatch branch in `fill_basic_fields` would be dead code.

`detect_platform` is still called inside `fill_basic_fields` and its result intentionally discarded. The function is fully exercised end-to-end (it's covered by the unit fixtures) and the dispatch site is a one-line edit away from being load-bearing.

Spec 003 adds the positive Classic signal — native `<select>` vs `role="combobox"` — when dropdown handling makes the branch correctness-relevant, and at that point `fill_basic_fields` (and the new dropdown helpers) start branching on the return value.

---

After this spec is implemented, Spec 003 adds `react-select` combobox support and the LLM client for open-ended questions. Spec 004 adds stealth + EEO. Spec 005 hardens error mapping and adds the URL allow-list.
