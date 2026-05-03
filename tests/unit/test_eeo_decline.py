"""Unit tests for `select_eeo_decline` against two adversarial fixtures.

Both fixtures include a disability combo with BOTH "No, I do not have a
disability" and "I don't wish to answer" as available options. The decline
helper MUST land on the third option (decline). A substring matcher that
caught a fragment like "do not" would land on the negative answer instead —
that's the load-bearing regression these tests catch. Assertions are by
NAME (selected text), not by count, because count-only tests pass even when
the wrong option is selected.

The label-only fixture also includes a non-EEO "marketing preferences" combo
to confirm the label-pattern stage doesn't over-match.
"""

from pathlib import Path

import pytest
from playwright.async_api import Page, async_playwright

from src.adapters.greenhouse import select_eeo_decline

FIXTURE_SECTION = (
    Path(__file__).parent.parent / "fixtures" / "greenhouse_modern_eeo.html"
)
FIXTURE_LABEL_ONLY = (
    Path(__file__).parent.parent / "fixtures" / "greenhouse_modern_eeo_label_only.html"
)


async def _selected(page: Page, name: str) -> str:
    text = await page.locator(f'.selected[data-for="{name}"]').text_content()
    return text or ""


@pytest.mark.asyncio
async def test_select_eeo_decline_section_variant_picks_decline_by_name() -> None:
    """Section-wrapped: stage 1 catches all 4 combos via #demographic-section.

    By-name assertions per combo. The disability assertion is the load-bearing
    one — confirms the helper lands on "I don't wish to answer", NOT
    "No, I do not have a disability".
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(FIXTURE_SECTION.resolve().as_uri())

            declined = await select_eeo_decline(page)
            assert declined == 4

            # By-name: each combo's selected option, NOT just count.
            assert await _selected(page, "gender") == "Decline To Self Identify"
            assert await _selected(page, "race") == "Decline To Self Identify"
            assert await _selected(page, "veteran") == "I don't wish to answer"
            assert await _selected(page, "disability") == "I don't wish to answer"

            # Adversarial confirmation — the disability combo did NOT land on
            # the negative-answer option. Asserted explicitly so a regression
            # that drops to substring-fragment matching surfaces here.
            assert await _selected(page, "disability") != "No, I do not have a disability"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_select_eeo_decline_label_only_variant_uses_label_pattern_fallback() -> None:
    """No `#demographic-section`: stage 1 finds zero, stage 2 must catch all 4.

    Also asserts that the non-EEO "marketing preferences" combo is NOT selected
    — the label-pattern stage shouldn't over-match.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(FIXTURE_LABEL_ONLY.resolve().as_uri())

            declined = await select_eeo_decline(page)
            assert declined == 4

            assert await _selected(page, "gender") == "Decline To Self Identify"
            assert await _selected(page, "race") == "Decline To Self Identify"
            assert await _selected(page, "veteran") == "I don't wish to answer"
            assert await _selected(page, "disability") == "I don't wish to answer"

            # Negative control: marketing combo was untouched by the helper.
            assert await _selected(page, "marketing") == ""
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_select_eeo_decline_dedupes_section_and_label_paths() -> None:
    """Both stages run on the section variant. Each combo is in #demographic-section
    AND matches a label pattern. Without dedup, declined would be 8. With dedup,
    it's 4. The same applies to the per-combo selection — running twice on the
    same combo would type into a closed listbox and fail.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(FIXTURE_SECTION.resolve().as_uri())

            declined = await select_eeo_decline(page)
            # Exactly 4 — not 8. Both stages were executed; dedup kept the
            # count honest.
            assert declined == 4
        finally:
            await browser.close()
