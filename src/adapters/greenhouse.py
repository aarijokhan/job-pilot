import re
from pathlib import Path
from typing import Literal, TypeAlias

from playwright.async_api import Frame, Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from src.api.schemas import Applicant
from src.exceptions import AgentError, FieldNotFound

UPLOAD_CONFIRM_TIMEOUT_MS = 30_000
COMBOBOX_OPTION_TIMEOUT_MS = 5_000

FormRoot: TypeAlias = Page | Frame

SELECTORS: dict[str, str] = {
    "first_name": "#first_name",
    "last_name": "#last_name",
    "email": "#email",
    "phone": "#phone",
    "preferred_first_name": "#preferred_name",
    "resume_input": 'input[type="file"]',
    "submit": 'button[type="submit"]',
    # Combobox triggers vary across employers; the two patterns below cover the
    # known shapes in the sample set. The combobox helper uses these as the
    # outer container; it then locates the typeable input inside.
    "location_city": '[name="job_application[location_city]"], #candidate-location',
    "work_authorization": '[name*="authorized"], [aria-label*="authorized"]',
}


async def detect_platform(root: FormRoot) -> Literal["classic", "modern"]:
    """Detect Greenhouse render platform via ADR-0003 signals.

    Defaults to "modern" when neither signal is present: the Modern strategy
    (per-char typing + Tab) works on real Classic pages too at a small per-char
    cost, while defaulting to "classic" would silently wrong-strategy any
    future GH variant we don't yet have a signal for. See spec 002 edge cases.
    """
    if await root.locator('form[data-discover="true"]').count() > 0:
        return "modern"
    if await root.locator('[class*="remix-css-"]').count() > 0:
        return "modern"
    return "modern"


IFRAME_ATTACH_TIMEOUT_MS = 5_000

# Match the Greenhouse iframe by host prefix on `src`, not by substring.
# Substring (`[src*="greenhouse.io"]`) false-positives on third-party iframes
# whose src includes a URL-encoded `parent=…greenhouse.io…` fragment — Modern
# Health embeds a Google API proxy iframe of exactly that shape, which would
# otherwise be picked as the form root. Comma-list the three known hosts.
GREENHOUSE_IFRAME_SELECTOR = (
    'iframe[src^="https://job-boards.greenhouse.io/"], '
    'iframe[src^="https://boards.greenhouse.io/"], '
    'iframe[src^="https://job-boards.eu.greenhouse.io/"]'
)


async def resolve_form_root(page: Page) -> FormRoot:
    """Return the Greenhouse iframe's content frame if present, else the page.

    Detection is by DOM (`GREENHOUSE_IFRAME_SELECTOR`), not URL pattern, so a
    future host that embeds GH the same way works without a code change.
    The iframe is often injected by parent-page JS after `domcontentloaded`,
    so we wait briefly for it to attach before falling back to `page`. The
    wait resolves immediately if the iframe is already attached, so direct
    URLs pay the full timeout only when there is no iframe at all.
    """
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


async def fill_basic_fields(root: FormRoot, applicant: Applicant) -> int:
    """Fill the standard text fields using the Modern strategy.

    Per-char typing + Tab fires the events React listens for so state commits
    and onBlur validation runs. `locator.press` (rather than `page.keyboard.press`)
    keeps the call safe on a `Frame`. The Modern strategy works on real Classic
    pages too at a small per-char cost, so spec 002 doesn't branch — see the
    implementation note in specs/002-form-shapes.md. `detect_platform` is still
    called: spec 003's dropdown handling will branch on the return value.

    Optional fields (currently only `preferred_first_name`) follow the
    fill-conditionally rule: skip silently when either the form lacks the input
    or the payload omits the value. `fields_filled` only counts what was actually
    typed.
    """
    # Called for forward-compat with spec 003's dropdown branch; result
    # is intentionally discarded — spec 002's text path doesn't dispatch.
    await detect_platform(root)
    filled = 0
    for field in ("first_name", "last_name", "email", "phone"):
        await _type_into(root, SELECTORS[field], getattr(applicant, field))
        filled += 1
    if applicant.preferred_first_name:
        sel = SELECTORS["preferred_first_name"]
        if await root.locator(sel).count() > 0:
            await _type_into(root, sel, applicant.preferred_first_name)
            filled += 1
    return filled


async def _type_into(root: FormRoot, selector: str, value: str) -> None:
    locator = root.locator(selector)
    await locator.click()
    await locator.press_sequentially(value, delay=20)
    await locator.press("Tab")


async def select_combobox(root: FormRoot, trigger_selector: str, value: str) -> None:
    """Drive a react-select-style combobox: click trigger, type to filter, click option.

    Works for both autocomplete-list (server-filtered, e.g. location_city) and
    static-options (client-filtered, e.g. work_authorization) shapes — both
    surface the same DOM contract: a `role="combobox"` trigger that, when
    clicked, exposes one or more `role="option"` items elsewhere in the form.

    `value` is matched case-insensitively against rendered option text via
    substring. Callers should pass a value specific enough to disambiguate when
    multiple options share a prefix (e.g. "I am authorized" rather than "Yes"
    when both "Yes, I am authorized" and "Yes, I require sponsorship" exist).

    Raises `FieldNotFound` if the trigger is missing or no option matches.
    """
    trigger = root.locator(trigger_selector).first
    try:
        await trigger.click()
    except PlaywrightTimeoutError as err:
        raise FieldNotFound(
            f"combobox trigger not found: {trigger_selector!r}"
        ) from err

    # react-select renders a typeable input inside the trigger; some variants
    # use role="combobox" on the input, others rely on the outer container.
    combobox_input = trigger.locator('input[role="combobox"]').or_(
        trigger.locator("input").first
    )
    await combobox_input.press_sequentially(value, delay=20)

    option = root.locator('[role="option"]').filter(
        has_text=re.compile(re.escape(value), re.IGNORECASE)
    ).first
    try:
        await option.wait_for(state="visible", timeout=COMBOBOX_OPTION_TIMEOUT_MS)
        await option.click()
    except PlaywrightTimeoutError as err:
        raise FieldNotFound(
            f"no combobox option matched {value!r} for {trigger_selector!r}"
        ) from err


async def upload_resume(root: FormRoot, path: str) -> None:
    """Upload the resume and wait for the filename chip — same on both platforms.

    Greenhouse runs an async parse after upload; the chip only renders once
    parse succeeds. Without this wait, a screenshot taken immediately after
    `set_input_files()` captures the in-progress UI rather than the final state.
    """
    await root.locator(SELECTORS["resume_input"]).first.set_input_files(path)
    filename = Path(path).name
    try:
        await root.get_by_text(filename, exact=True).first.wait_for(
            state="visible", timeout=UPLOAD_CONFIRM_TIMEOUT_MS
        )
    except PlaywrightTimeoutError as err:
        raise AgentError(
            f"resume upload did not confirm within "
            f"{UPLOAD_CONFIRM_TIMEOUT_MS // 1000}s — "
            f"Greenhouse parse step may have failed"
        ) from err


async def click_submit(root: FormRoot) -> None:
    await root.locator(SELECTORS["submit"]).first.click()
