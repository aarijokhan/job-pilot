from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from playwright.async_api import async_playwright

from src.agent.llm import LLMClient, make_provider
from src.agent.orchestrator import apply as run_apply
from src.api.schemas import ApplyRequest, ApplyResponse
from src.config import get_settings
from src.exceptions import AgentError, BotBlocked, FieldNotFound, LLMError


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


# Spec 005: surface URL-allowlist failures as HTTP 400 (request-shape error)
# rather than FastAPI's default 422 — that 422 collides with FieldNotFound's
# 422 (field-mapping error). The two URL error codes are produced by the
# job_url field validator in src.api.schemas.
_URL_ALLOWLIST_ERROR_CODES = frozenset({"url_not_greenhouse", "url_must_be_https"})


@app.exception_handler(RequestValidationError)
async def _request_validation_handler(
    request: Request, exc: RequestValidationError
) -> Response:
    for err in exc.errors():
        ctx_error = err.get("ctx", {}).get("error")
        code = str(ctx_error) if ctx_error is not None else ""
        if code in _URL_ALLOWLIST_ERROR_CODES:
            return JSONResponse(
                status_code=400,
                content={"error": "bad_request", "reason": code},
            )
    # Fall through to FastAPI's default handler (422 with the {detail: [...]}
    # envelope and its own JSON encoding of validator context).
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(FieldNotFound)
async def _field_not_found_handler(request: Request, exc: FieldNotFound) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"error": "field_not_found", "reason": str(exc)},
    )


@app.exception_handler(BotBlocked)
async def _bot_blocked_handler(request: Request, exc: BotBlocked) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"error": "bot_blocked", "signal": exc.signal, "reason": str(exc)},
    )


@app.exception_handler(AgentError)
async def _agent_error_handler(request: Request, exc: AgentError) -> JSONResponse:
    # LLMError is orchestrator-soft-failed (spec 003) and never reaches here.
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
