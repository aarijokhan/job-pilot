from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from playwright.async_api import BrowserContext, Playwright

from src.config import get_settings


@asynccontextmanager
async def new_context(
    playwright: Playwright, *, headless: bool | None = None
) -> AsyncIterator[BrowserContext]:
    """Open a fresh BrowserContext. No stealth patches yet — Spec 004."""
    settings = get_settings()
    use_headless = settings.headless if headless is None else headless
    browser = await playwright.chromium.launch(headless=use_headless)
    try:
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
