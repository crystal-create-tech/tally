from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import ExceptionCase, Organization


class CaseNotAgentReadyError(Exception):
    pass


@dataclass(frozen=True)
class CaseContext:
    case_id: int
    org_id: int
    employee_id: int
    organization_timezone: str


def build_case_context(db_session: Session, exception_case: ExceptionCase) -> CaseContext:
    if exception_case.employee_id is None:
        raise CaseNotAgentReadyError(f"Case {exception_case.id} has no employee")
    organization = db_session.get(Organization, exception_case.org_id)
    return CaseContext(
        case_id=exception_case.id,
        org_id=exception_case.org_id,
        employee_id=exception_case.employee_id,
        organization_timezone=organization.timezone,
    )