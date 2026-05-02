"""Unit tests for `detect_platform` against hand-rolled HTML fixtures.

These tests load the fixture HTML into a real Playwright Page (via the
`file://` protocol) so `detect_platform` runs against a true DOM rather than a
string-matched approximation. That requires Chromium to be installed:

    uv run playwright install chromium

The tests are NOT marked `e2e` — no live network. But the Chromium dependency
is the same as the e2e suite, so a fresh clone needs the install step before
running any tests in this repo.

Both fixtures assert "modern" by design: the Modern fixture via positive
detection, the no-signals fixture via the safety default. There is no
"classic" assertion because there is no positive Classic signal — see the
implementation note in specs/002-form-shapes.md.
"""

from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from src.adapters.greenhouse import detect_platform

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"
MODERN_FIXTURE = FIXTURES_DIR / "greenhouse_modern.html"
NO_SIGNALS_FIXTURE = FIXTURES_DIR / "greenhouse_no_signals.html"


async def _detect_against(html_path: Path) -> str:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(html_path.resolve().as_uri())
            return await detect_platform(page)
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_modern_fixture_detected_positively() -> None:
    assert await _detect_against(MODERN_FIXTURE) == "modern"


@pytest.mark.asyncio
async def test_no_signals_fixture_falls_through_to_safety_default() -> None:
    """Neither Modern signal present → returns "modern" by safety default.

    The Modern strategy works on real Classic pages too at a small per-char
    cost, while defaulting to "classic" would silently wrong-strategy a
    future GH variant. Spec 002 edge cases.
    """
    assert await _detect_against(NO_SIGNALS_FIXTURE) == "modern"
