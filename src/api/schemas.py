from typing import Literal

from pydantic import BaseModel, EmailStr, Field, HttpUrl


class Applicant(BaseModel):
    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    email: EmailStr
    phone: str = Field(min_length=1)
    preferred_first_name: str | None = None
    location_city: str | None = None
    work_authorization: str | None = None


class ApplyRequest(BaseModel):
    job_url: HttpUrl
    applicant: Applicant
    resume_path: str = Field(min_length=1)
    dry_run: bool = True


class ApplyResponse(BaseModel):
    status: Literal["success"] = "success"
    run_id: str
    stopped_at: Literal["pre_submit", "submitted"]
    fields_filled: int
    questions_answered: int = 0
    duration_ms: int
    screenshot_path: str
