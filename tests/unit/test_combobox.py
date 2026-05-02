"""Unit tests for `select_combobox` against a hand-rolled react-select stub.

Loads the fixture into a real Playwright Page (via `file://`) so the helper
runs against a true DOM. Same Chromium dependency as the other unit tests:

    uv run playwright install chromium
"""

from pathlib import Path

import pytest
from playwright.async_api import Page, async_playwright

from src.adapters.greenhouse import select_combobox
from src.exceptions import FieldNotFound

FIXTURE = Path(__file__).parent.parent / "fixtures" / "greenhouse_modern_combobox.html"


async def _load_fixture(page: Page) -> None:
    await page.goto(FIXTURE.resolve().as_uri())


@pytest.mark.asyncio
async def test_select_combobox_picks_matching_option() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            await select_combobox(page, page.locator("#combo"), "I am authorized")
            selected = await page.locator("#selected").text_content()
            assert selected is not None
            assert "Yes, I am authorized to work in this country" in selected
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_select_combobox_is_case_insensitive() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            await select_combobox(page, page.locator("#combo"), "REQUIRE SPONSORSHIP")
            selected = await page.locator("#selected").text_content()
            assert selected is not None
            assert "No, I require sponsorship" in selected
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_select_combobox_raises_when_no_option_matches() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            with pytest.raises(FieldNotFound, match="no combobox option matched"):
                await select_combobox(
                    page, page.locator("#combo"), "completely-unmatched-text"
                )
        finally:
            await browser.close()
