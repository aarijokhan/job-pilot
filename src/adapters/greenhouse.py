from pathlib import Path

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from src.api.schemas import Applicant
from src.exceptions import AgentError

UPLOAD_CONFIRM_TIMEOUT_MS = 30_000

SELECTORS: dict[str, str] = {
    "first_name": "#first_name",
    "last_name": "#last_name",
    "email": "#email",
    "phone": "#phone",
    "resume_input": 'input[type="file"]',
    "submit": 'button[type="submit"]',
}


async def fill_basic_fields(page: Page, applicant: Applicant) -> int:
    """Type each field character-by-character and Tab to commit.

    The Greenhouse job-boards.* surface is a Remix/React app — `page.fill()`
    sets the input value but doesn't fire the events React listens for, so
    state never commits. `press_sequentially` triggers real keystroke events,
    and Tab forces blur so any onBlur validation runs.
    """
    filled = 0
    for field in ("first_name", "last_name", "email", "phone"):
        value = getattr(applicant, field)
        locator = page.locator(SELECTORS[field])
        await locator.click()
        await locator.press_sequentially(value, delay=20)
        await page.keyboard.press("Tab")
        filled += 1
    return filled


async def upload_resume(page: Page, path: str) -> None:
    """Upload the resume and wait for the chip to confirm it parsed.

    Greenhouse runs an async parse step after upload; the filename chip only
    renders once parse succeeds. Without this wait, a screenshot taken
    immediately after `set_input_files()` captures the in-progress UI rather
    than the post-upload state. Same chip surface on classic and modern, so
    no platform branch is needed.
    """
    await page.locator(SELECTORS["resume_input"]).first.set_input_files(path)
    filename = Path(path).name
    try:
        await page.get_by_text(filename, exact=True).first.wait_for(
            state="visible", timeout=UPLOAD_CONFIRM_TIMEOUT_MS
        )
    except PlaywrightTimeoutError as err:
        raise AgentError(
            f"resume upload did not confirm within "
            f"{UPLOAD_CONFIRM_TIMEOUT_MS // 1000}s — "
            f"Greenhouse parse step may have failed"
        ) from err


async def click_submit(page: Page) -> None:
    await page.locator(SELECTORS["submit"]).first.click()
