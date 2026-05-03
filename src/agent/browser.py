import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from playwright.async_api import BrowserContext, Playwright, ViewportSize
from playwright_stealth import Stealth

from src.config import get_settings

# Recent stable Chrome on macOS — major version pinned to match the Chromium
# that Playwright 1.49 ships (Chromium 131). Mismatched UA-vs-actual-binary is
# itself a detection tell, so this stays in code, not env.
_REAL_CHROME_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@asynccontextmanager
async def new_context(
    playwright: Playwright, *, headless: bool | None = None
) -> AsyncIterator[BrowserContext]:
    """Open a fresh BrowserContext, optionally with stealth fingerprint patches.

    When `settings.stealth_enabled` is true (default): applies playwright-stealth
    (`navigator.webdriver`, plugins, languages, Chrome props, WebGL vendor, etc.),
    sets a real Chrome UA, an `Accept-Language` header consistent with locale,
    a configured timezone, and a small viewport jitter. The Chromium launch
    flag `--disable-blink-features=AutomationControlled` removes the automation
    banner some stealth implementations leave behind.

    When stealth is disabled (test/debug only): reverts to spec 003 behavior —
    fixed 1280x800 viewport, no UA override, no stealth patches. Used by the
    unit-test conftest to keep browser launches cheap and deterministic.
    """
    settings = get_settings()
    use_headless = settings.headless if headless is None else headless
    launch_args = (
        ["--disable-blink-features=AutomationControlled"]
        if settings.stealth_enabled
        else []
    )
    browser = await playwright.chromium.launch(headless=use_headless, args=launch_args)
    try:
        if settings.stealth_enabled:
            viewport: ViewportSize = {
                "width": random.randint(1280, 1440),
                "height": random.randint(800, 900),
            }
            context = await browser.new_context(
                viewport=viewport,
                locale="en-US",
                timezone_id=settings.timezone_id,
                user_agent=_REAL_CHROME_UA,
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            )
            await Stealth().apply_stealth_async(context)
        else:
            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                locale="en-US",
            )
        context.set_default_timeout(settings.default_timeout_ms)
        try:
            yield context
        finally:
            await context.close()
    finally:
        await browser.close()
