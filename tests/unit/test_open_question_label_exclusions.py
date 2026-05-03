"""Spec 005: OPEN_QUESTION_LABEL_EXCLUSIONS — defense-in-depth factual filter.

Spec 003 gate-6 narrowed `enumerate_open_questions` to textareas-only after
catching an LLM trying to fabricate a "How did you hear about this job?"
answer — Greenhouse's no-code form builder lets employers render factual
prompts as either short text inputs OR long textareas, and the textareas-
only filter coincidentally caught every factual case in the verified set.

Spec 005 adds an explicit label-pattern filter so a future Greenhouse
template that renders salary / how-did-you-hear / current-employer prompts
as textareas can't re-open the trap. The four cases below are textareas
that pass every prior filter (DOM, exclusion list, EEO, label shape) and
are dropped solely because their resolved label matches a factual pattern.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from src.adapters.greenhouse import (
    OPEN_QUESTION_LABEL_EXCLUSIONS,
    enumerate_open_questions,
)

FIXTURE = (
    Path(__file__).parent.parent / "fixtures" / "greenhouse_modern_open_questions.html"
)


@pytest.mark.asyncio
async def test_factual_label_textareas_are_dropped() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(FIXTURE.resolve().as_uri())
            qs = await enumerate_open_questions(page)
            ids = {await q.locator.evaluate("el => el.id") for q in qs}
        finally:
            await browser.close()

    # The four factual textareas pass every prior filter (textarea DOM,
    # not in OPEN_QUESTION_EXCLUSIONS, not EEO-shaped, label is question-
    # shaped) and are excluded ONLY by OPEN_QUESTION_LABEL_EXCLUSIONS.
    # If any of these slip through, the label-pattern filter is broken.
    assert "q_salary" not in ids, "salary expectations must be dropped"
    assert "q_how_did_you_hear" not in ids, "how-did-you-hear must be dropped"
    assert "q_current_employer" not in ids, "current employer must be dropped"
    assert "q_notice_period" not in ids, "notice period must be dropped"


def test_label_exclusions_pattern_groups_match_intended_phrasings() -> None:
    """Pure-regex test: each pattern group catches the labels grounded in
    spec 003 gate-5 inventories, and does NOT match nearby non-factual
    prompts. Guards against an over-narrowing edit that would leave the
    runtime check passing on the fixture but silently failing on a live
    form whose phrasing differs.
    """
    import re

    pattern = re.compile("|".join(OPEN_QUESTION_LABEL_EXCLUSIONS), re.IGNORECASE)

    # Positive: factual labels that MUST be excluded.
    assert pattern.search("What are your salary expectations?")
    assert pattern.search("What is your salary requirement per month in SGD?")
    assert pattern.search("Please describe your compensation expectations")
    assert pattern.search("How did you hear about this job?")
    assert pattern.search("Where did you hear about us?")
    assert pattern.search("How do you find new opportunities?")
    assert pattern.search("What is your current employer?")
    assert pattern.search("Describe your current role")
    assert pattern.search("What is your notice period?")
    assert pattern.search("Please share your start date and end date.")

    # Negative: open-ended prompts that share words but are NOT factual.
    # If the regex over-matches these, real LLM-answerable questions get
    # silently dropped — the false-negative case the user explicitly
    # warned against when discussing pattern group 4 ("tell us about
    # yourself"). False-negatives on the LLM pipeline are worse than
    # false-positives on the factual filter, but each pattern still has
    # to be tight enough to leave open-ended prompts alone.
    assert pattern.search("How much experience do you have with React?") is None, (
        "the dropped 'how much' fragment would have caused this false-positive"
    )
    assert pattern.search("Why do you want this role?") is None
    assert pattern.search("Describe a challenge you overcame.") is None
    assert pattern.search("What excites you about this team?") is None
