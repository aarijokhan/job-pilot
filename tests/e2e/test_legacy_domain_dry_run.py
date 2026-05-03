"""End-to-end test against the legacy boards.greenhouse.io host (Transcarent).

Marked `e2e` — skipped by `pytest -m "not e2e"`. Run manually:

    uv run pytest -m e2e tests/e2e/test_legacy_domain_dry_run.py

Verifies that `boards.greenhouse.io` serves the same form HTML as the
modern direct host — no adapter branch needed, just confirmation.
"""

from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from src.agent.llm import LLMClient, make_provider
from src.agent.orchestrator import apply as run_apply
from src.api.schemas import Applicant, ApplyRequest
from src.config import get_settings

TRANSCARENT_URL = (
    "https://boards.greenhouse.io/transcarent/jobs/5842527004?gh_jid=5842527004"
)
RESUME_PATH = "./examples/sample_resume.pdf"


@pytest.mark.e2e
async def test_legacy_domain_dry_run_reaches_pre_submit() -> None:
    req = ApplyRequest(
        job_url=TRANSCARENT_URL,
        applicant=Applicant(
            first_name="Jane",
            last_name="Doe",
            email="jane@example.com",
            phone="+15551234567",
            # Transcarent uses binary Yes/No options for work_auth.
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
    # Transcarent: 4 standard text + work_authorization combo + LinkedIn
    # text input (spec 006) + 4 EEO declines (gender / hispanic / veteran /
    # disability) via the label-pattern fallback — Transcarent has no
    # #demographic-section wrapper. Disability uses the "I do not want to
    # answer" variant phrasing — see spec 004 Implementation findings,
    # gate-5 phrasing-variant entry. No #preferred_name; no question
    # textareas (only the invisible g-recaptcha textarea, which
    # OPEN_QUESTION_EXCLUSIONS rejects).
    assert resp.fields_filled == 10
    assert resp.questions_answered == 0
    assert Path(resp.screenshot_path).is_file()
