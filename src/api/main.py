from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from playwright.async_api import async_playwright

from src.agent.llm import LLMClient, make_provider
from src.agent.orchestrator import apply as run_apply
from src.api.schemas import ApplyRequest, ApplyResponse
from src.config import get_settings
from src.exceptions import AgentError, LLMError


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    log = structlog.get_logger("lifespan")
    pw_manager = async_playwright()
    playwright = await pw_manager.__aenter__()
    app.state.playwright = playwright

    # LLM client is best-effort: a missing/typo'd API key degrades the run
    # to questions_answered=0 rather than aborting startup. The warning makes
    # the degradation visible to a reviewer who'd otherwise see silent zeros.
    settings = get_settings()
    try:
        app.state.llm_client = LLMClient(make_provider(settings))
    except LLMError as err:
        app.state.llm_client = None
        log.warning(
            "llm_unavailable",
            reason=str(err),
            consequence="open-ended questions will be skipped",
        )

    try:
        yield
    finally:
        await pw_manager.__aexit__(None, None, None)


app = FastAPI(title="JobPilot Stealth Agent", lifespan=lifespan)


@app.exception_handler(AgentError)
async def _agent_error_handler(request: Request, exc: AgentError) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": "internal", "reason": str(exc)})


@app.exception_handler(Exception)
async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": "internal", "reason": str(exc)})


@app.post("/apply", response_model=ApplyResponse)
async def apply_endpoint(req: ApplyRequest, request: Request) -> ApplyResponse:
    return await run_apply(
        req,
        request.app.state.playwright,
        request.app.state.llm_client,
    )
