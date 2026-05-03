"""End-to-end test against the EU Greenhouse subdomain (Valtech).

Marked `e2e` — skipped by `pytest -m "not e2e"`. Run manually:

    uv run pytest -m e2e tests/e2e/test_eu_subdomain_dry_run.py

Verifies that `job-boards.eu.greenhouse.io` serves the same form HTML as
the direct US subdomain — no adapter branch needed, just confirmation.
"""

from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from src.agent.llm import LLMClient, make_provider
from src.agent.orchestrator import apply as run_apply
from src.api.schemas import Applicant, ApplyRequest
from src.config import get_settings

# Original brief URL (jobs/4807710101) returned ?error=true on 2026-05-02 —
# the posting was closed, same pattern as Thumbtack in spec 001. Swapped to a
# live Valtech posting on the same EU subdomain. Verified identical form
# selectors (#first_name, #last_name, #email, #phone, file input).
VALTECH_URL = "https://job-boards.eu.greenhouse.io/valtech/jobs/4770631101"
RESUME_PATH = "./examples/sample_resume.pdf"


@pytest.mark.e2e
async def test_eu_subdomain_dry_run_reaches_pre_submit() -> None:
    req = ApplyRequest(
        job_url=VALTECH_URL,
        applicant=Applicant(
            first_name="Jane",
            last_name="Doe",
            preferred_first_name="Janie",
            email="jane@example.com",
            phone="+15551234567",
            location_city="San Francisco",
            linkedin_url="https://www.linkedin.com/in/jane-doe",
        ),
        resume_path=RESUME_PATH,
        dry_run=True,
    )

    llm_client = LLMClient(make_provider(get_settings()))
    async with async_playwright() as pw:
        resp = await run_apply(req, pw, llm_client)

    assert resp.status == "success"
    assert resp.stopped_at == "pre_submit"
    # Valtech: 4 standard text + preferred_first_name + location_city combobox
    # + LinkedIn text input (spec 006). No work_authorization combo on this
    # form (the eligibility text input remains intentionally unfilled — see
    # spec 005 gate-4 finding on payload-vs-question semantic mismatch). No
    # demographic section either — gate-5 inspection confirmed zero EEO
    # combos, so select_eeo_decline is a no-op contributing 0. The
    # "availability and notice period" textarea is intentionally filter-
    # rejected (not required, no question word, no ?) — see spec 003
    # Implementation findings.
    assert resp.fields_filled == 7
    assert resp.questions_answered == 0
    assert Path(resp.screenshot_path).is_file()
