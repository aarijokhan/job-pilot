"""Spec 005: detect_widget_shape + fill_standard_fields shape-aware dispatch.

Verifies the helper classifies all three shapes correctly, and that the
dispatch loop in fill_standard_fields routes through the right helper for
each. Loads a hand-rolled fixture into a real Playwright page (via file://)
so the helper runs against a true DOM — same Chromium dependency as
test_combobox.py and test_eeo_decline.py.

The default-safe-branch contract (unknown shape → text_input) is a key
property: regressing it back to e.g. "raise on unknown" or "default combobox"
breaks the Valtech case silently.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.async_api import Page, async_playwright

from src.adapters.greenhouse import (
    LABELED_QUESTION_FIELDS,
    detect_widget_shape,
    fill_standard_fields,
)
from src.api.schemas import Applicant

FIXTURE = Path(__file__).parent.parent / "fixtures" / "greenhouse_modern_widget_shapes.html"


async def _load_fixture(page: Page) -> None:
    await page.goto(FIXTURE.resolve().as_uri())


@pytest.mark.asyncio
async def test_detect_widget_shape_returns_combobox_for_react_select() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            trigger = page.locator("#combo_input")
            assert await detect_widget_shape(trigger) == "combobox"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_detect_widget_shape_returns_native_select_for_select_tag() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            trigger = page.locator("#native_select")
            assert await detect_widget_shape(trigger) == "native_select"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_detect_widget_shape_returns_text_input_for_plain_input() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            trigger = page.locator("#text_eligibility")
            assert await detect_widget_shape(trigger) == "text_input"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_detect_widget_shape_default_safe_branch_for_unknown() -> None:
    # An element with neither role=combobox nor SELECT tagName must default
    # to text_input — the loud-failing tolerant fallback (a div is the worst-
    # case "I don't know what this is"). Regressing this branch silently
    # breaks Valtech and any future no-code-builder shape mismatch.
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content(
                '<!DOCTYPE html><html><body><div id="weird">x</div></body></html>'
            )
            assert await detect_widget_shape(page.locator("#weird")) == "text_input"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_labeled_question_fields_regex_matches_eligible_to_work() -> None:
    # Ground-truth check: the broadened work_authorization pattern has to
    # match Valtech's literal label "Are you eligible to work in Singapore?".
    # Pure regex test, no DOM — guards against an over-narrowing edit.
    import re

    pattern = LABELED_QUESTION_FIELDS["work_authorization"]
    assert re.search(pattern, "Are you eligible to work in Singapore?", re.IGNORECASE)
    assert re.search(pattern, "Authorized to work in the US?", re.IGNORECASE)
    # Negative case: general-eligibility label must NOT match.
    assert re.search(pattern, "Eligible for stock options", re.IGNORECASE) is None
    assert re.search(pattern, "Relocation eligibility", re.IGNORECASE) is None


@pytest.mark.asyncio
async def test_fill_standard_fields_types_into_text_input_for_eligibility() -> None:
    """End-to-end dispatch test: payload work_authorization = 'Yes' lands in
    the plain text input via the text_input branch (not the combobox path).
    """
    # Fixture has a label-less standard-field section, so we add the four
    # required-field inputs inline so fill_standard_fields doesn't crash.
    # Use a fresh page rather than mutating the fixture.
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content(
                """<!DOCTYPE html><html><body>
                <input id="first_name" />
                <input id="last_name" />
                <input id="email" />
                <input id="phone" />
                <label for="elig">Are you eligible to work in Singapore?</label>
                <input id="elig" type="text" />
                </body></html>"""
            )
            applicant = Applicant(
                first_name="Jane",
                last_name="Doe",
                email="jane@example.com",
                phone="+15551234567",
                work_authorization="Yes",
            )
            filled = await fill_standard_fields(page, applicant)
            # 4 standard + 1 eligibility text_input = 5
            assert filled == 5
            assert await page.locator("#elig").input_value() == "Yes"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_fill_standard_fields_types_linkedin_url_into_text_input() -> None:
    """Spec 006: payload linkedin_url (HttpUrl) lands in a labeled text input
    via the text_input branch. Confirms str() coercion of HttpUrl works at
    the dispatch site, and that the dynamic-id label-resolution path picks
    the right element.

    Uses a `question_NNN`-shaped id to mirror what gate-1 inspection found
    on every verified-set form.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content(
                """<!DOCTYPE html><html><body>
                <input id="first_name" />
                <input id="last_name" />
                <input id="email" />
                <input id="phone" />
                <label for="question_999">LinkedIn Profile*</label>
                <input id="question_999" type="text" />
                </body></html>"""
            )
            applicant = Applicant(
                first_name="Jane",
                last_name="Doe",
                email="jane@example.com",
                phone="+15551234567",
                linkedin_url="https://www.linkedin.com/in/jane-doe",
            )
            filled = await fill_standard_fields(page, applicant)
            # 4 standard + 1 linkedin_url text_input = 5
            assert filled == 5
            typed = await page.locator("#question_999").input_value()
            # str(HttpUrl) may add a trailing slash; assert hostname + path
            # rather than exact equality so the test isn't fragile to
            # Pydantic's normalization choices.
            assert "linkedin.com/in/jane-doe" in typed
            assert typed.startswith("https://")
        finally:
            await browser.close()


def test_labeled_question_fields_includes_linkedin() -> None:
    # Sanity check that LABELED_QUESTION_FIELDS gained the linkedin_url entry
    # with the expected pattern. Catches a future spec accidentally removing
    # it during a refactor.
    import re

    assert "linkedin_url" in LABELED_QUESTION_FIELDS
    pattern = LABELED_QUESTION_FIELDS["linkedin_url"]
    # Exact phrasings observed at gate-1 inspection across all four forms.
    assert re.search(pattern, "LinkedIn Profile*", re.IGNORECASE)
    assert re.search(pattern, "LinkedIn Profile", re.IGNORECASE)
    assert re.search(pattern, "LinkedIn URL", re.IGNORECASE)
    assert re.search(pattern, "linkedin", re.IGNORECASE)
