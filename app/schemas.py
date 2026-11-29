import datetime
import zoneinfo
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import CaseSource, CaseStatus, ShiftSource, UserRole


def normalize_email(raw_email: str) -> str:
    return raw_email.strip().lower()


NormalizedEmail = Annotated[EmailStr, AfterValidator(normalize_email)]


class ClockInRequest(BaseModel):
    source: ShiftSource = ShiftSource.MOBILE


class ShiftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    clock_in_at: datetime.datetime
    clock_out_at: datetime.datetime | None
    source: ShiftSource


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class OrganizationSignupRequest(BaseModel):
    organization_name: str = Field(min_length=1, max_length=200)
    timezone: str = "America/Los_Angeles"
    admin_name: str = Field(min_length=1, max_length=200)
    admin_email: NormalizedEmail
    admin_password: str = Field(min_length=8)


    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, timezone_name: str) -> str:
        if timezone_name not in zoneinfo.available_timezones():
            raise ValueError(f"Unknown timezone: {timezone_name}")
        return timezone_name


class UserCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: NormalizedEmail
    password: str = Field(min_length=8)
    role: UserRole = UserRole.EMPLOYEE
    hourly_rate_cents: int = Field(default=0, ge=0)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    org_id: int
    email: str
    name: str
    role: UserRole
    hourly_rate_cents: int


class CaseCreateRequest(BaseModel):
    description: str = Field(min_length=1, max_length=5000)
    employee_id: int | None = None


class CaseDecisionRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class CaseRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class CaseEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    from_status: str | None
    to_status: str | None
    actor: str
    payload: dict
    created_at: datetime.datetime


class CaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    org_id: int
    employee_id: int | None
    source: CaseSource
    description: str
    status: CaseStatus
    proposed_adjustment: dict | None
    failure_reason: str | None
    created_at: datetime.datetime
    updated_at: datetime.datetime


class CaseDetailResponse(CaseResponse):
    events: list[CaseEventResponse]
