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
        ),
        resume_path=RESUME_PATH,
        dry_run=True,
    )

    llm_client = LLMClient(make_provider(get_settings()))
    async with async_playwright() as pw:
        resp = await run_apply(req, pw, llm_client)

    assert resp.status == "success"
    assert resp.stopped_at == "pre_submit"
    # Modern Health doesn't have a preferred_name input, so the optional
    # fill-conditionally rule must skip cleanly — we still expect 4.
    assert resp.fields_filled == 4
    assert Path(resp.screenshot_path).is_file()
