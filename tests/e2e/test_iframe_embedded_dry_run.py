"""End-to-end test against an iframe-embedded Greenhouse posting (Tucows).

Marked `e2e` — skipped by `pytest -m "not e2e"`. Run manually:

    uv run pytest -m e2e tests/e2e/test_iframe_embedded_dry_run.py

Verifies `resolve_form_root` correctly picks up the Greenhouse iframe when
the parent URL is a company careers page using `?gh_jid=`. Tucows embeds the
form via `job-boards.greenhouse.io/embed/job_app?...` in an `<iframe>`, which
is the canonical iframe-embed shape. The other two `?gh_jid=` samples in the
take-home brief (Playlist, Instacart) turned out NOT to be iframe-embedded —
see specs/002-form-shapes.md "Open questions" for the breakdown.
"""

from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from src.agent.llm import LLMClient, make_provider
from src.agent.orchestrator import apply as run_apply
from src.api.schemas import Applicant, ApplyRequest
from src.config import get_settings

TUCOWS_URL = "https://tucows.com/careers/jobs?gh_jid=7664050003"
RESUME_PATH = "./examples/sample_resume.pdf"


@pytest.mark.e2e
async def test_iframe_embedded_dry_run_reaches_pre_submit() -> None:
    req = ApplyRequest(
        job_url=TUCOWS_URL,
        applicant=Applicant(
            first_name="Jane",
            last_name="Doe",
            email="jane@example.com",
            phone="+15551234567",
            # Tucows uses binary Yes/No options for work_auth — substring match
            # against descriptive options (Modern Health-style) won't fire.
            work_authorization="Yes",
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
    # Tucows: 4 standard text + work_authorization combo + LinkedIn text
    # input (spec 006) + 5 EEO declines (gender / 2SLGBTQ+ / disability /
    # veteran / ethnicity multi-select) + 3 LLM-answered textareas
    # (replaced-manual-process, dev-experience-improvement, AI-tools).
    # All 5 EEO combos use "Decline to disclose" — see spec 004 Implementation
    # findings, gate-5 phrasing-variant entry. No #preferred_name on this form.
    assert resp.fields_filled == 11
    assert resp.questions_answered == 3
    assert Path(resp.screenshot_path).is_file()
