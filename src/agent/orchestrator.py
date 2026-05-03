import time
from pathlib import Path
from typing import Literal

from playwright.async_api import Playwright
from ulid import ULID

from src.adapters import greenhouse
from src.agent import human
from src.agent.browser import new_context
from src.agent.llm import LLMClient
from src.agent.logger import get_run_logger
from src.api.schemas import ApplyRequest, ApplyResponse
from src.exceptions import AgentError, LLMError

ARTIFACTS_DIR = Path("artifacts")


async def apply(
    req: ApplyRequest,
    playwright: Playwright,
    llm_client: LLMClient | None,
) -> ApplyResponse:
    run_id = str(ULID())
    log = get_run_logger(run_id)
    started = time.monotonic()

    run_dir = ARTIFACTS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    screenshot_path = run_dir / "final.png"

    resume = Path(req.resume_path)
    if not resume.is_file():
        log.error("resume_missing", step="validate_resume", path=str(resume))
        raise AgentError(f"resume_path does not exist: {req.resume_path}")

    log.info("start", step="orchestrate", job_url=str(req.job_url), dry_run=req.dry_run)

    async with new_context(playwright) as context:
        page = await context.new_page()

        step_started = time.monotonic()
        await page.goto(str(req.job_url), wait_until="domcontentloaded")
        log.info("navigated", step="goto", duration_ms=_ms(step_started))

        root = await greenhouse.resolve_form_root(page)

        step_started = time.monotonic()
        fields_filled = await greenhouse.fill_standard_fields(root, req.applicant)
        log.info(
            "filled",
            step="fill_standard_fields",
            count=fields_filled,
            duration_ms=_ms(step_started),
        )

        step_started = time.monotonic()
        eeo_declined = await greenhouse.select_eeo_decline(root)
        fields_filled += eeo_declined
        log.info(
            "eeo_declined",
            step="select_eeo_decline",
            count=eeo_declined,
            duration_ms=_ms(step_started),
        )

        # Spec 007 — custom_answers runs after EEO (so the demographic section
        # is already declined and excluded) and before the LLM open-question
        # loop (so any custom_answers-filled textarea is skipped by the
        # input_value() guard in enumerate_open_questions).
        step_started = time.monotonic()
        outcomes = await greenhouse.fill_custom_answers(
            root, req.applicant.custom_answers
        )
        custom_filled = 0
        for outcome in outcomes:
            if outcome.status == "filled":
                custom_filled += 1
                log.info(
                    "custom_answer_filled",
                    step="fill_custom_answers",
                    key_preview=outcome.key[:80],
                    shape=outcome.shape,
                )
            elif outcome.status == "no_match":
                log.warning(
                    "custom_answer_no_match",
                    step="fill_custom_answers",
                    key_preview=outcome.key[:80],
                )
            elif outcome.status == "ambiguous":
                log.warning(
                    "custom_answer_ambiguous",
                    step="fill_custom_answers",
                    key_preview=outcome.key[:80],
                    matched_count=len(outcome.matched_labels),
                    matched_labels=outcome.matched_labels,
                )
            elif outcome.status == "unsupported_shape":
                log.warning(
                    "custom_answer_unsupported_shape",
                    step="fill_custom_answers",
                    key_preview=outcome.key[:80],
                )
        fields_filled += custom_filled
        log.info(
            "custom_filled",
            step="fill_custom_answers",
            count=custom_filled,
            duration_ms=_ms(step_started),
        )

        questions_answered = 0
        if llm_client is not None:
            questions = await greenhouse.enumerate_open_questions(root)
            for question in questions:
                step_started = time.monotonic()
                try:
                    answer = await llm_client.answer_question(
                        question.label, req.applicant, max_words=question.max_words
                    )
                    await greenhouse.fill_open_question(question, answer)
                    questions_answered += 1
                    log.info(
                        "answered",
                        step="answer_question",
                        label_preview=question.label[:80],
                        duration_ms=_ms(step_started),
                    )
                except LLMError as err:
                    log.warning(
                        "llm_failed",
                        step="answer_question",
                        label_preview=question.label[:80],
                        err=str(err),
                    )

        # Brief between-section pause before resume upload — real applicants
        # don't context-switch from the last narrative answer to the file
        # picker with zero think-time.
        await human.human_pause()

        step_started = time.monotonic()
        await greenhouse.upload_resume(root, str(resume.resolve()))
        log.info("uploaded", step="upload_resume", duration_ms=_ms(step_started))

        stopped_at: Literal["pre_submit", "submitted"] = "pre_submit"
        if not req.dry_run:
            step_started = time.monotonic()
            await greenhouse.click_submit(root)
            log.info("submitted", step="click_submit", duration_ms=_ms(step_started))
            stopped_at = "submitted"

        await root.evaluate("window.scrollTo(0, 0)")
        await page.screenshot(path=str(screenshot_path), full_page=True)

    duration_ms = _ms(started)
    log.info("done", step="orchestrate", status="success", duration_ms=duration_ms)

    return ApplyResponse(
        run_id=run_id,
        stopped_at=stopped_at,
        fields_filled=fields_filled,
        questions_answered=questions_answered,
        duration_ms=duration_ms,
        screenshot_path=str(screenshot_path),
    )


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
