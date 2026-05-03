"""End-to-end happy-path test against the live Modern Health Greenhouse URL.

Marked `e2e` — skipped by `pytest -m "not e2e"`. Run manually:

    uv run pytest -m e2e tests/e2e/test_modernhealth_happy_path.py

Calls the orchestrator directly with its own Playwright instance, bypassing
the FastAPI ASGI lifespan dance. Same code path otherwise.
"""

from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from src.agent.llm import LLMClient, make_provider
from src.agent.orchestrator import apply as run_apply
from src.api.schemas import Applicant, ApplyRequest
from src.config import get_settings

MODERNHEALTH_URL = "https://job-boards.greenhouse.io/modernhealth/jobs/8465250002"
RESUME_PATH = "./examples/sample_resume.pdf"


@pytest.mark.e2e
async def test_modernhealth_dry_run_reaches_pre_submit() -> None:
    req = ApplyRequest(
        job_url=MODERNHEALTH_URL,
        applicant=Applicant(
            first_name="Jane",
            last_name="Doe",
            preferred_first_name="Janie",
            email="jane@example.com",
            phone="+15551234567",
            # Modern Health's work_auth options are long descriptive strings;
            # this substring matches "I am authorized to work for any employer..."
            work_authorization="I am authorized",
            linkedin_url="https://www.linkedin.com/in/jane-doe",
            # Spec 007 — four custom_answers keys that gate-1 inspection
            # confirmed exist on this form. "Country*" includes the asterisk
            # to disambiguate from the intl-tel-input phone widget's bare
            # "Country" country-code combo (gate-6 finding). The two
            # screening combos are required-fields (5-yr PM + 3-yr healthcare)
            # and the cert-programs prompt is a required text_input.
            custom_answers={
                "Country*": "United States",
                "5 years of professional Product Marketing experience": "Yes",
                "3 years working in the healthcare industry": "Yes",
                "Product Marketing Certification programs": (
                    "Yes — completed Pragmatic Institute PMM in 2022."
                ),
            },
        ),
        resume_path=RESUME_PATH,
        dry_run=True,
    )

    llm_client = LLMClient(make_provider(get_settings()))
    async with async_playwright() as pw:
        resp = await run_apply(req, pw, llm_client)

    assert resp.status == "success"
    assert resp.stopped_at == "pre_submit"
    # Modern Health: 4 standard text + work_authorization combo + LinkedIn
    # text input (spec 006) + 4 EEO declines (gender / hispanic / race /
    # pronouns) + 4 custom_answers (spec 007: Country combo + 5-yr PM combo
    # + 3-yr healthcare combo + cert-programs text_input). The pronouns
    # combo uses the variant phrasing "I do not wish to answer" — see spec
    # 004 Implementation findings, gate-5 phrasing-variant entry. No
    # #preferred_name on this form; no question textareas (the cert-programs
    # prompt is a single-line text input, not a textarea — see spec 003
    # Implementation findings, gate-6 DOM/UX mismatch entry).
    assert resp.fields_filled == 14
    assert resp.questions_answered == 0
    assert Path(resp.screenshot_path).is_file()
