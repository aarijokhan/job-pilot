import pytest
from pydantic import ValidationError

from src.api.schemas import Applicant, ApplyRequest

VALID_APPLICANT = {
    "first_name": "Jane",
    "last_name": "Doe",
    "email": "jane@example.com",
    "phone": "+15551234567",
}

VALID_REQUEST = {
    "job_url": "https://job-boards.greenhouse.io/thumbtack/jobs/7746391",
    "applicant": VALID_APPLICANT,
    "resume_path": "./examples/sample_resume.pdf",
}


def test_dry_run_defaults_to_true() -> None:
    req = ApplyRequest(**VALID_REQUEST)
    assert req.dry_run is True


def test_explicit_dry_run_false_is_respected() -> None:
    req = ApplyRequest(**VALID_REQUEST, dry_run=False)
    assert req.dry_run is False


def test_missing_applicant_field_rejected() -> None:
    bad = {**VALID_APPLICANT}
    bad.pop("email")
    with pytest.raises(ValidationError):
        Applicant(**bad)


def test_bad_email_rejected() -> None:
    with pytest.raises(ValidationError):
        Applicant(**{**VALID_APPLICANT, "email": "not-an-email"})


def test_bad_url_rejected() -> None:
    with pytest.raises(ValidationError):
        ApplyRequest(**{**VALID_REQUEST, "job_url": "not-a-url"})


def test_missing_resume_path_rejected() -> None:
    bad = {k: v for k, v in VALID_REQUEST.items() if k != "resume_path"}
    with pytest.raises(ValidationError):
        ApplyRequest(**bad)


def test_empty_resume_path_rejected() -> None:
    with pytest.raises(ValidationError):
        ApplyRequest(**{**VALID_REQUEST, "resume_path": ""})
