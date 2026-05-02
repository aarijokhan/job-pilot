# ADR 0003: Detect Greenhouse platform (Classic vs Modern) per page load

**Status:** Accepted
**Date:** 2026-05-02

## Context
Greenhouse runs two job-application platforms in production simultaneously:

- **Classic** — server-rendered HTML. Inputs commit on `value=` set; native `<select>` elements; no React. `page.fill()` works, native `select_option()` works.
- **Modern (Remix/React)** — single-page Remix app. Inputs are controlled React components; setting `value` directly does not fire the events React listens for, so state never commits. Dropdowns are `react-select` comboboxes (`role="combobox"`), not native `<select>`. Required fields validate on blur.

Both platforms live behind the same `job-boards.greenhouse.io` host. The HTML and selector IDs are similar enough (`#first_name`, `#last_name`, `#email`, `#phone`, `input[type="file"]`) that an adapter written for Classic *appears* to work against Modern — `page.fill()` succeeds without error and the `value` attribute is set — but the form will not submit because React's internal state was never updated. We hit this against Modern Health (Spec 001 e2e) before we figured out which platform we were on.

### Detection signal
The Modern platform exposes two reliable tells in the rendered DOM:

1. `data-discover="true"` on the form element (a Remix marker).
2. CSS classes matching `remix-css-*` anywhere on the page.

Either is sufficient. The adapter checks both for resilience against minor renderer changes.

## Decision
The Greenhouse adapter (`src/adapters/greenhouse.py`) detects the platform once on page load and dispatches to a per-platform strategy for the operations that actually differ:

| Operation       | Classic                         | Modern                                                                       |
|-----------------|---------------------------------|------------------------------------------------------------------------------|
| Text fields     | `page.fill(sel, value)`         | `locator.click()` → `press_sequentially(value, delay=20)` → `keyboard.press("Tab")` |
| Dropdowns       | `select_option(value=...)`      | combobox: click trigger → type to filter → keyboard `ArrowDown` / `Enter`     |
| File upload     | `input[type="file"].set_input_files(path)` | identical                                                          |
| Submit button   | `button[type="submit"]`         | identical (label may differ; selector is the same)                           |

Detection is implemented as a small `detect_platform(page) -> Literal["classic", "modern"]` helper at the top of the adapter; the public surface (`fill_basic_fields`, `upload_resume`, `click_submit`, future `select_dropdown`) reads the platform once and branches internally. Callers (the orchestrator) remain unaware.

## Alternatives considered

- **Always use the Modern strategy.** `press_sequentially` + `Tab` works on Classic too, just slower (per-char delay × every field). Rejected because (1) Classic is still the long tail of postings we'll see and the speed difference compounds across a fleet, (2) hiding the platform difference makes the next bug — when Greenhouse ships a third variant — harder to diagnose.
- **Branch on URL.** No. Both platforms live behind the same host; the same company can be on different platforms across postings. URL is not a signal.
- **Try Classic first, fall back to Modern on validation failure.** A retry-on-failure shape is appealing but it doubles the wall-clock cost of every Modern request and gives no diagnostic for *why* the first attempt failed. Detect-then-dispatch is cheaper and clearer.
- **Separate adapter files (`greenhouse_classic.py` / `greenhouse_modern.py`).** Considered for cleanliness. Rejected for now because the differences are localized to two operations (text fill, dropdowns); the rest of the surface is identical, and splitting would force the orchestrator to know which file to import. If Modern keeps diverging, this becomes the right move and the abstraction is already isolated to one module.

## Consequences

- **Positive:** The orchestrator stays platform-agnostic. Adding a new ATS (Lever, Workday) is still a new adapter file. Fixing a Modern-only quirk is one branch in one function.
- **Positive:** The platform detection is a stable, documented signal — future maintainers can grep for `data-discover` to find every place that branches.
- **Negative:** The adapter has two code paths instead of one. Test coverage doubles for the operations that branch (eventually we'll want fixture HTML for both platforms in `tests/fixtures/`).
- **Negative:** Detection adds one DOM query per request (~milliseconds). Negligible.
- **Lock-in:** If Greenhouse ships a third platform, this scales to N branches. At N=3 the right move is the separate-adapter-files alternative above.

## Notes
- Spec 001 hit this against Modern Health and patched only `fill_basic_fields` for the Modern path. The proper detect-and-dispatch pattern lands when Spec 002 adds dropdown handling, since dropdowns are where the divergence hurts most.
- Modern's `react-select` comboboxes need a different test strategy too: keyboard-driven option selection rather than `<option value=...>` lookup. Tests should drive comboboxes via `getByRole("combobox")` and keyboard events.
