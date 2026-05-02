"""Unit tests for `enumerate_open_questions` against a hand-rolled fixture.

One end-to-end assertion test that drives every label-shape rule and every
exclusion category through a single Chromium launch (the per-test browser
launch overhead would dominate runtime if split into 13 separate tests).
"""

from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from src.adapters.greenhouse import enumerate_open_questions

FIXTURE = (
    Path(__file__).parent.parent / "fixtures" / "greenhouse_modern_open_questions.html"
)


@pytest.mark.asyncio
async def test_enumerate_open_questions_matches_filter_and_exclusion_rules() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(FIXTURE.resolve().as_uri())
            qs = await enumerate_open_questions(page)
            triples = [
                (await q.locator.evaluate("el => el.id"), q.label, q.max_words)
                for q in qs
            ]
        finally:
            await browser.close()

    ids = {row[0] for row in triples}
    by_id = {row[0]: row for row in triples}

    # Each label-shape rule fires positively (textareas only).
    assert "q_ends_with_q" in ids, "ends-with-? rule should fire"
    assert "q_describe" in ids, "starts-with-question-word rule should fire"
    assert "q_required_prose" in ids, "required + prose >50 rule should fire"
    assert "q_technical" in ids, "ends-with-? on a textarea should fire"

    # Label-shape filter rejects when no rule matches.
    assert "q_short" not in ids, "short label without question word must be filtered"
    assert "q_required_short" not in ids, (
        "required without prose length must be filtered"
    )

    # Text inputs are NEVER candidates — DOM signal honored. Even if the
    # label is question-shaped, the text-input candidate is dropped before
    # the shape filter runs. Catches the Modern Health "How did you hear
    # about this job?" fabrication trap surfaced at gate 6.
    assert "q_text_input" not in ids, (
        "text inputs must be filtered regardless of label shape"
    )

    # Each exclusion category drops candidates even with question-shaped labels.
    assert "cover_letter_text" not in ids, "cover_letter exclusion must apply"
    assert "recaptcha" not in ids, "g-recaptcha-response exclusion must apply"
    assert "linkedin_url" not in ids, "linkedin id exclusion must apply"
    assert "first_name" not in ids, "standard-field exclusion must apply"
    assert "combo_q" not in ids, "role=combobox exclusion must apply"
    assert "demo_q" not in ids, "#demographic-section ancestor exclusion must apply"

    # max_words heuristic.
    assert by_id["q_technical"][2] == 200, "technical label triggers 200 cap"
    assert by_id["q_describe"][2] == 120, "non-technical label uses default 120"
    assert by_id["q_ends_with_q"][2] == 120
