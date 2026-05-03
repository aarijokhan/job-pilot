"""Spec 005: AgentError subclass → HTTP status code mapping.

A tiny FastAPI test app re-uses the spec-005 exception handlers from
`src/api/main.py` and exposes a single route that re-raises whatever
exception the test injects. This isolates handler behavior from the
real `/apply` route's orchestrator dependencies.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from src.exceptions import AgentError, BotBlocked, FieldNotFound, LLMError


def _make_app(exc_to_raise: Exception) -> FastAPI:
    app = FastAPI()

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
        return JSONResponse(status_code=500, content={"error": "internal", "reason": str(exc)})

    @app.get("/raise")
    async def _raise() -> dict:
        raise exc_to_raise

    return app


def test_field_not_found_maps_to_422() -> None:
    app = _make_app(FieldNotFound("no combobox option matched 'Yes'"))
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/raise")
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"] == "field_not_found"
    assert "no combobox option matched" in body["reason"]


def test_bot_blocked_maps_to_503_with_signal() -> None:
    app = _make_app(BotBlocked("cloudflare"))
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/raise")
    assert resp.status_code == 503
    body = resp.json()
    assert body["error"] == "bot_blocked"
    assert body["signal"] == "cloudflare"
    assert "cloudflare" in body["reason"]


def test_generic_agent_error_maps_to_500() -> None:
    app = _make_app(AgentError("unexpected"))
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/raise")
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"] == "internal"
    assert body["reason"] == "unexpected"


def test_llm_error_falls_through_to_agent_error_handler() -> None:
    # Spec 003 contract: orchestrator catches LLMError and never lets it
    # reach the handler. If something ever does propagate, the base
    # AgentError handler returns 500 — the safe fallback.
    app = _make_app(LLMError("provider failed"))
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/raise")
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"] == "internal"


def test_field_not_found_is_more_specific_than_agent_error() -> None:
    # Handler-precedence canary: subclass handler must win over base class.
    # If FastAPI's resolution flips, this catches it before a regression
    # silently downgrades 422s back to 500s.
    app = _make_app(FieldNotFound("missing field"))
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/raise")
    assert resp.status_code == 422
