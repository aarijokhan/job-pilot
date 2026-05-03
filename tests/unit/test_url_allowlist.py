"""Spec 005: URL allowlist validator + RequestValidationError → 400 mapping.

Two layers:
  1. Pure Pydantic — exercise the validator directly. Fast, no HTTP layer.
  2. FastAPI integration — exercise the override via TestClient. Asserts
     BOTH status_code == 400 AND body shape, so an unwired override (which
     would silently fall through to FastAPI's default 422) fails loudly.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.api.main import app
from src.api.schemas import Applicant, ApplyRequest


def _payload(job_url: str) -> dict:
    return {
        "job_url": job_url,
        "applicant": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "phone": "+15551234567",
        },
        "resume_path": "./examples/sample_resume.pdf",
        "dry_run": True,
    }


def _validation_error_codes(err: ValidationError) -> list[str]:
    out = []
    for e in err.errors():
        ctx_error = e.get("ctx", {}).get("error")
        if ctx_error is not None:
            out.append(str(ctx_error))
    return out


@pytest.mark.parametrize(
    "url",
    [
        "https://job-boards.greenhouse.io/acme/jobs/123",
        "https://job-boards.eu.greenhouse.io/valtech/jobs/456",
        "https://boards.greenhouse.io/legacy/jobs/789",
        "https://boards.eu.greenhouse.io/legacy_eu/jobs/000",
        "https://tucows.com/careers/jobs?gh_jid=4111",
        "https://www.tucows.com/careers/jobs?gh_jid=4111",
    ],
)
def test_validator_accepts_allowed_urls(url: str) -> None:
    req = ApplyRequest.model_validate(_payload(url))
    assert str(req.job_url).startswith("https://")


@pytest.mark.parametrize(
    "url, code",
    [
        # Embedder host without the gh_jid sanity gate — rejects.
        ("https://tucows.com/careers/jobs", "url_not_greenhouse"),
        # boards.tucows.com is NOT a real Tucows hostname (DNS doesn't
        # resolve); guard against re-introducing the silent regression
        # that broke the e2e suite between commits 6bda407f and the fix.
        ("https://boards.tucows.com/?gh_jid=4111", "url_not_greenhouse"),
        # Query-param injection on a non-allowed host — gh_jid does NOT bypass.
        ("https://attacker.evil.com/?gh_jid=fake", "url_not_greenhouse"),
        # Generic non-Greenhouse hosts.
        ("https://lever.co/jobs/abc", "url_not_greenhouse"),
        ("https://workday.com/anything", "url_not_greenhouse"),
        ("https://example.com/", "url_not_greenhouse"),
        # http:// rejected explicitly — no silent upgrade.
        ("http://job-boards.greenhouse.io/acme/jobs/1", "url_must_be_https"),
    ],
)
def test_validator_rejects_disallowed_urls(url: str, code: str) -> None:
    with pytest.raises(ValidationError) as ei:
        ApplyRequest.model_validate(_payload(url))
    assert code in _validation_error_codes(ei.value)


def _make_client() -> TestClient:
    # raise_server_exceptions=False so that handler responses surface even when
    # the (mocked-out) /apply route would otherwise blow up after validation.
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(
    "url, reason",
    [
        ("https://example.com/", "url_not_greenhouse"),
        ("https://attacker.evil.com/?gh_jid=fake", "url_not_greenhouse"),
        ("https://tucows.com/careers/jobs", "url_not_greenhouse"),
        ("https://boards.tucows.com/?gh_jid=4111", "url_not_greenhouse"),
        ("http://job-boards.greenhouse.io/acme/jobs/1", "url_must_be_https"),
    ],
)
def test_apply_rejects_disallowed_urls_with_400(url: str, reason: str) -> None:
    client = _make_client()
    resp = client.post("/apply", json=_payload(url))
    # Both axes asserted: status code (the override's distinguishing axis;
    # if the handler isn't wired, FastAPI's default returns 422 with the same
    # error context buried inside) AND body shape.
    assert resp.status_code == 400
    body = resp.json()
    assert body["error"] == "bad_request"
    assert body["reason"] == reason


def test_apply_other_validation_failure_falls_through_to_422() -> None:
    # A missing-field error (not a URL allowlist failure) must NOT take the
    # 400 path — proves the override is selective, not a blanket replacement.
    client = _make_client()
    bad = _payload("https://job-boards.greenhouse.io/acme/jobs/1")
    del bad["applicant"]["email"]
    resp = client.post("/apply", json=bad)
    assert resp.status_code == 422
    body = resp.json()
    # FastAPI default envelope uses {"detail": [...]} — distinct from our
    # bad_request shape. If a future refactor unifies the envelopes, update
    # this assertion deliberately.
    assert "detail" in body
