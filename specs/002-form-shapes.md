# Spec 002: Form shapes — platform detection, iframe, EU & legacy domains

**Status:** Draft
**Phase:** 2 of 6 (per `specs/000-project-overview.md`)

## Problem
Spec 001 hits one Modern Greenhouse URL with one strategy. The take-home's sample list has 20 URLs across four families:

| Family | Host pattern | Sample |
|---|---|---|
| Direct | `job-boards.greenhouse.io/{co}/jobs/{jid}` | Modern Health (Spec 001) |
| Iframe-embedded | company URL with `?gh_jid={jid}` rendering a GH `<iframe>` | Playlist, Instacart, Tucows |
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

## Non-goals
- Combobox / `react-select` dropdowns — Spec 003 (dropdowns travel with open-ended questions on the same Modern forms).
- LLM-driven open-ended question answering — Spec 003.
- Stealth patches, human-behavior tuning — Spec 004.
- EEO / "Decline to self-identify" handling — Spec 004.
- Granular error-code mapping beyond Spec 001's 200 / 500 — Spec 005.
- Concurrency, browser pooling.
- Per-platform separate adapter files — ADR-0003 says rebuild this when N=3 platforms exist, not yet.

## Proposed design

### Files to modify
- `src/adapters/greenhouse.py`
  - Add `FormRoot = Page | Frame` type alias.
  - Add `async def detect_platform(root: FormRoot) -> Literal["classic", "modern"]`.
  - Add `async def resolve_form_root(page: Page) -> FormRoot`.
  - Change `fill_basic_fields(page, applicant)` → `fill_basic_fields(root, applicant)`. Internally: `platform = await detect_platform(root)`; branch text-input strategy. **Note:** the Modern strategy (`press_sequentially` + `Tab`) works on Classic too, so the Classic branch is a small optimisation (`root.fill(sel, value)`) rather than a correctness fix. We document and ship the dispatch anyway because (a) ADR-0003 commits to the pattern, (b) Spec 003's dropdown branch will be a correctness fix and reuses the same dispatch shape, (c) per-character typing on Classic compounds across a fleet.
  - Same signature change for `upload_resume(root, path)` and `click_submit(root)`. Neither needs a platform branch.
- `src/agent/orchestrator.py`
  - One new line after `page.goto(...)`: `root = await greenhouse.resolve_form_root(page)`.
  - All three adapter calls take `root`. Screenshot still uses `page`.
- `tests/fixtures/`
  - `greenhouse_classic.html` — saved snapshot of one Classic application page.
  - `greenhouse_modern.html` — saved snapshot of Modern Health (current e2e target).
- `tests/unit/test_platform_detection.py` (new)
  - `detect_platform` returns `"classic"` for the classic snapshot, `"modern"` for the modern one.
  - Negative case: stripped HTML with neither signal defaults to `"modern"` (the conservative path; the Modern strategy works on Classic pages too, so unknown variants fail safe rather than silently wrong-strategy).
- `tests/e2e/`
  - `test_iframe_embedded_dry_run.py` — one `?gh_jid=` URL (Playlist 4624518006 is the smallest payload of the three).
  - `test_eu_subdomain_dry_run.py` — Valtech 4807710101.
  - `test_legacy_domain_dry_run.py` — Transcarent 5842527004.
  - Each asserts the same shape as Spec 001's e2e: `status="success"`, `stopped_at="pre_submit"`, `fields_filled >= 4`, screenshot exists.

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
async def resolve_form_root(page: Page) -> FormRoot:
    iframe = page.locator('iframe[src*="greenhouse.io"]').first
    if await iframe.count() == 0:
        return page
    handle = await iframe.element_handle()
    frame = await handle.content_frame()
    if frame is None:
        return page  # iframe present but content not yet attached; fall back
    await frame.wait_for_load_state("domcontentloaded")
    return frame
```

The iframe path is chosen by DOM inspection, not URL parsing, so a future host that embeds GH the same way works without code change.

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

## Open questions
- [ ] Do we have a known **Classic** Greenhouse URL among the 20 samples? Spec 001's survey didn't classify each. **Action during implementation:** quick spike — `curl` each sample and grep for `data-discover` / `remix-css-`. If at least one Classic URL exists, add a fourth e2e test for it (`test_classic_dry_run.py`). If none exists, document in the spec that Classic is unverified against live samples and rely on the unit fixture for coverage.
- [ ] Classic HTML fixture source. **Default:** hand-construct a minimal HTML stub with the expected selectors and *no* Modern signals — that's exactly what `detect_platform` needs to assert against, it's small and stable, and it doesn't block implementation on a URL search. **Upgrade if cheap:** if the spike above turns up a real Classic posting, swap the snapshot in for realism. Don't gate the spec on finding one.
- [ ] Should `resolve_form_root` also `wait_for_selector('form')` before returning? Argument for: avoids a race where `detect_platform` runs before the form is in the DOM. Argument against: the orchestrator's next call (`fill_basic_fields`) will wait on its own selectors and surface a clearer error. Defer; revisit if flaky.

## Implementation note
This spec deliberately ships the platform-dispatch refactor even though the text-input branch is a near no-op. The shape is the deliverable. Spec 003 plugs dropdown handling into the same dispatch with no additional refactoring cost.

---

After this spec is implemented, Spec 003 adds `react-select` combobox support and the LLM client for open-ended questions. Spec 004 adds stealth + EEO. Spec 005 hardens error mapping and adds the URL allow-list.
