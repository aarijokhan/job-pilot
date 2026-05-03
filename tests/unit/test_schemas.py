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


def test_linkedin_url_optional_default_none() -> None:
    # Spec 006: payload owners can omit linkedin_url; agent skips silently
    # via the existing fill-conditionally rule.
    a = Applicant(**VALID_APPLICANT)
    assert a.linkedin_url is None


def test_linkedin_url_accepts_full_https_url() -> None:
    a = Applicant(
        **VALID_APPLICANT, linkedin_url="https://www.linkedin.com/in/jane-doe"
    )
    assert a.linkedin_url is not None
    # Pydantic's HttpUrl normalizes; just verify the host survives the round-trip.
    assert "linkedin.com" in str(a.linkedin_url)


def test_linkedin_url_rejects_partial_url_no_scheme() -> None:
    # HttpUrl strictness — guards against payload owners sending a "looks
    # like a URL" string that the form would later reject server-side.
    # Same contract as email's EmailStr strictness.
    with pytest.raises(ValidationError):
        Applicant(**VALID_APPLICANT, linkedin_url="linkedin.com/in/jane")


def test_linkedin_url_rejects_arbitrary_string() -> None:
    with pytest.raises(ValidationError):
        Applicant(**VALID_APPLICANT, linkedin_url="not a url")


def test_custom_answers_defaults_to_empty_dict() -> None:
    # Spec 007: default_factory=dict so callers can omit the field;
    # downstream code reads applicant.custom_answers without a None-check.
    a = Applicant(**VALID_APPLICANT)
    assert a.custom_answers == {}


def test_custom_answers_accepts_string_pairs() -> None:
    a = Applicant(
        **VALID_APPLICANT,
        custom_answers={
            "5 years of professional Product Marketing experience": "Yes",
            "3 years working in healthcare": "Yes, at Cedar and Oscar.",
        },
    )
    assert len(a.custom_answers) == 2


def test_custom_answers_rejects_non_string_value() -> None:
    # dict[str, str] enforces value type — guards against payload owners
    # sending a number, list, or nested dict where the agent would have to
    # coerce-or-fail at type time.
    with pytest.raises(ValidationError):
        Applicant(
            **VALID_APPLICANT,
            custom_answers={"years of experience": 5},  # type: ignore[dict-item]
        )
