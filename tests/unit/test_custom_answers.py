"""Spec 007: fill_custom_answers + the LLM double-fill guard.

Fixture-driven (single Chromium launch per test, matching the rest of the
unit suite). Tests three things:

  1. The four shape branches dispatch correctly (combobox / native_select /
     textarea / text_input).
  2. The match-count gates fire correctly (no_match, ambiguous,
     unsupported_shape).
  3. The exclusion set drops standard / EEO / resume / GDPR fields, and
     enumerate_open_questions skips textareas that custom_answers already
     filled.

Assertions are on `CustomAnswerOutcome` records (the adapter's structured
return value), not log lines — the orchestrator is what turns outcomes
into log lines, and that translation is integration-test territory.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.async_api import Page, async_playwright

from src.adapters.greenhouse import (
    CustomAnswerOutcome,
    detect_widget_shape,
    enumerate_open_questions,
    fill_custom_answers,
)

FIXTURE = (
    Path(__file__).parent.parent / "fixtures" / "greenhouse_custom_answers.html"
)


async def _load_fixture(page: Page) -> None:
    await page.goto(FIXTURE.resolve().as_uri())


def _by_key(outcomes: list[CustomAnswerOutcome], key: str) -> CustomAnswerOutcome:
    for o in outcomes:
        if o.key == key:
            return o
    raise AssertionError(f"no outcome for key={key!r} in {[o.key for o in outcomes]}")


@pytest.mark.asyncio
async def test_fill_combobox_dispatch() -> None:
    """A custom_answers key matching a combobox label routes to
    select_combobox and the chosen option text commits to the sink."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page,
                {"5+ years of professional Product Marketing": "Yes"},
            )
            o = _by_key(outcomes, "5+ years of professional Product Marketing")
            assert o.status == "filled"
            assert o.shape == "combobox"
            assert (
                await page.locator("#pm_combo_sink").text_content()
            ) == "Yes"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_fill_native_select_dispatch() -> None:
    """Native <select> dispatch picks by visible label.

    Key includes a literal `?` to verify re.escape — without it, the `?` in
    the regex would make the previous char optional, broadening the match.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page,
                {"What degree do you hold?": "Master's"},
            )
            o = _by_key(outcomes, "What degree do you hold?")
            assert o.status == "filled"
            assert o.shape == "native_select"
            assert (
                await page.locator("#degree_select").input_value()
            ) == "MS"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_fill_textarea_dispatch() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page,
                {"Why are you interested": "Mission alignment + team."},
            )
            o = _by_key(outcomes, "Why are you interested")
            assert o.status == "filled"
            assert o.shape == "textarea"
            assert (
                await page.locator("#why_textarea").input_value()
            ) == "Mission alignment + team."
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_fill_text_input_dispatch() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"Website": "https://janedoe.dev"}
            )
            o = _by_key(outcomes, "Website")
            assert o.status == "filled"
            assert o.shape == "text_input"
            assert (
                await page.locator("#website_input").input_value()
            ) == "https://janedoe.dev"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_no_match_when_substring_misses() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"a phrase that appears nowhere": "value"}
            )
            o = _by_key(outcomes, "a phrase that appears nowhere")
            assert o.status == "no_match"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_ambiguous_match_skips_with_matched_labels() -> None:
    """Key 'marketing' matches both the PM experience combo label AND the
    marketing-focus text input label. Adapter must skip and report both."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"marketing": "Yes"}
            )
            o = _by_key(outcomes, "marketing")
            assert o.status == "ambiguous"
            assert len(o.matched_labels) >= 2
            # Both labels should appear (capped at 5; we have 2 here).
            joined = " | ".join(o.matched_labels).lower()
            assert "product marketing" in joined
            assert "marketing channel" in joined
            # Visible incompleteness > fictional fill: the targets must
            # remain empty after an ambiguous skip.
            assert (
                await page.locator("#pm_experience_combo").input_value()
            ) == ""
            assert (
                await page.locator("#marketing_focus_input").input_value()
            ) == ""
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_unsupported_shape_skips_with_warning_status() -> None:
    """An <input type='date'> is in the explicit unsupported set — must
    be skipped with status=unsupported_shape, never typed into. The
    text_input default-safe-branch would have typed characters into a
    date input, which is the failure mode the explicit branch prevents."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"Earliest available start date": "2026-06-01"}
            )
            o = _by_key(outcomes, "Earliest available start date")
            assert o.status == "unsupported_shape"
            assert o.shape == "unsupported"
            # Date input remains empty — never typed into.
            assert (await page.locator("#start_date").input_value()) == ""
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_excludes_standard_field_id() -> None:
    """A key matching the 'First name' label must NOT touch #first_name —
    that field is owned by fill_standard_fields. The exclusion-set drop
    leaves zero candidates → no_match, by design (one source of truth)."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"First name": "Jane"}
            )
            o = _by_key(outcomes, "First name")
            assert o.status == "no_match"
            assert (await page.locator("#first_name").input_value()) == ""
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_excludes_eeo_field_in_demographic_section() -> None:
    """A key matching 'Gender' inside #demographic-section must be dropped
    — select_eeo_decline owns those, the agent must never type a
    substituted value into a protected-class field."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"Gender": "Female"}
            )
            o = _by_key(outcomes, "Gender")
            assert o.status == "no_match"
            assert (
                await page.locator("#gender_combo_sink").text_content()
            ) == ""
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_excludes_resume_input() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"Resume / CV": "ignored"}
            )
            o = _by_key(outcomes, "Resume / CV")
            assert o.status == "no_match"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_excludes_gdpr_consent_label() -> None:
    """Hard-policy: GDPR / consent labels are off-limits regardless of
    widget shape. The pattern matches 'consent' substring in the label."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            outcomes = await fill_custom_answers(
                page, {"consent to data processing": "I agree"}
            )
            o = _by_key(outcomes, "consent to data processing")
            assert o.status == "no_match"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_detect_widget_shape_returns_textarea() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            assert (
                await detect_widget_shape(page.locator("#why_textarea"))
            ) == "textarea"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_detect_widget_shape_returns_unsupported_for_date_input() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)
            assert (
                await detect_widget_shape(page.locator("#start_date"))
            ) == "unsupported"
            assert (
                await detect_widget_shape(page.locator("#gdpr_check"))
            ) == "unsupported"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_enumerate_open_questions_skips_prefilled_textarea() -> None:
    """The LLM double-fill guard: if custom_answers (or any prior step)
    has typed into a textarea, enumerate_open_questions must drop it from
    the LLM dispatch list. Without this guard, the LLM loop would
    overwrite a caller-authored answer — silent correctness bug."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await _load_fixture(page)

            # Baseline: empty textarea is enumerated as a candidate.
            before = await enumerate_open_questions(page)
            assert any(
                q.label.startswith("Why are you interested") for q in before
            ), "empty textarea must be picked up by the LLM enumerator before pre-fill"

            # Pre-fill via custom_answers, then re-enumerate.
            await fill_custom_answers(
                page, {"Why are you interested": "Authored by the caller."}
            )
            after = await enumerate_open_questions(page)
            assert not any(
                q.label.startswith("Why are you interested") for q in after
            ), "pre-filled textarea must be excluded from LLM enumeration"
        finally:
            await browser.close()
