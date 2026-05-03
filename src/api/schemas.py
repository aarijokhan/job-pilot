from typing import Literal

from pydantic import BaseModel, EmailStr, Field, HttpUrl, field_validator

# Spec 005: explicit two-tier allowlist. _DIRECT hosts are the four Greenhouse
# families verified across specs 001–004. _ALLOWED_EMBEDDER hosts are non-
# Greenhouse pages that embed a Greenhouse iframe via ?gh_jid= — Tucows is the
# only verified embedder today. The gh_jid query check is a sanity gate on
# already-allowed embedder hosts, NOT a universal admission key: gh_jid alone
# does not bypass the host check, so attacker.evil.com/?gh_jid=fake rejects.
_DIRECT_GREENHOUSE_HOSTS: frozenset[str] = frozenset({
    "job-boards.greenhouse.io",
    "job-boards.eu.greenhouse.io",
    "boards.greenhouse.io",
    "boards.eu.greenhouse.io",
})
_ALLOWED_EMBEDDER_HOSTS: frozenset[str] = frozenset({
    "tucows.com",
    "www.tucows.com",
})


class Applicant(BaseModel):
    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    email: EmailStr
    phone: str = Field(min_length=1)
    preferred_first_name: str | None = None
    location_city: str | None = None
    work_authorization: str | None = None
    # Spec 006: HttpUrl rejects partial URLs ("linkedin.com/in/jane" with no
    # scheme) at request validation, matching email's EmailStr strictness for
    # the "standard fields" contract.
    linkedin_url: HttpUrl | None = None
    # Spec 007: executor-side contract for upstream systems (structured
    # profile, resume parser, LLM-driven question matcher) to communicate
    # per-form screening answers. Keys are substrings matched against form
    # labels (case-insensitive, treated as literal via re.escape); values are
    # typed verbatim into the resolved widget. default_factory=dict because
    # None vs {} has no semantic meaning here — callers may always omit the
    # field. Standard fields, EEO, resume, GDPR, and submit are excluded
    # from matching by fill_custom_answers.
    custom_answers: dict[str, str] = Field(default_factory=dict)


class ApplyRequest(BaseModel):
    job_url: HttpUrl
    applicant: Applicant
    resume_path: str = Field(min_length=1)
    dry_run: bool = True

    @field_validator("job_url")
    @classmethod
    def _check_greenhouse_host(cls, v: HttpUrl) -> HttpUrl:
        if v.scheme != "https":
            raise ValueError("url_must_be_https")
        host = (v.host or "").lower()
        if host in _DIRECT_GREENHOUSE_HOSTS:
            return v
        if host in _ALLOWED_EMBEDDER_HOSTS and "gh_jid=" in (v.query or ""):
            return v
        raise ValueError("url_not_greenhouse")


class ApplyResponse(BaseModel):
    status: Literal["success"] = "success"
    run_id: str
    stopped_at: Literal["pre_submit", "submitted"]
    fields_filled: int
    questions_answered: int = 0
    duration_ms: int
    screenshot_path: str
