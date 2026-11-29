from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db_session
from app.dependencies import get_current_user, require_role
from app.models import CaseSource, CaseStatus, ExceptionCase, User, UserRole
from app.schemas import (
    CaseCreateRequest,
    CaseDecisionRequest,
    CaseDetailResponse,
    CaseRejectRequest,
    CaseResponse,
)
from app.workflow.state_machine import (
    CaseNotFoundError,
    InvalidTransitionError,
    create_case,
    lock_case,
    transition_case,
)
from app.workflow.stub_analyzer import run_stub_analysis
from app.workflow.stub_executor import run_stub_execution

router = APIRouter(prefix="/exception-cases", tags=["exception cases"])

require_reviewer = require_role(UserRole.ADMIN, UserRole.MANAGER)


def actor_for(user: User) -> str:
    return f"user:{user.id}"


@contextmanager
def workflow_errors_as_http_errors():
    try:
        yield
    except CaseNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except InvalidTransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def commit_and_refresh(db_session: Session, exception_case: ExceptionCase) -> ExceptionCase:
    db_session.commit()
    db_session.refresh(exception_case)
    return exception_case


def resolve_case_employee_id(
    db_session: Session, current_user: User, requested_employee_id: int | None
) -> int | None:
    if current_user.role == UserRole.EMPLOYEE:
        return current_user.id
    if requested_employee_id is None:
        return None
    requested_employee = db_session.get(User, requested_employee_id)
    if requested_employee is None or requested_employee.org_id != current_user.org_id:
        raise HTTPException(status_code=422, detail="employee_id is not a user in your organization")
    return requested_employee.id


@router.post("", response_model=CaseResponse, status_code=201)
def create_exception_case(
    request_body: CaseCreateRequest,
    current_user: User = Depends(get_current_user),
    db_session: Session = Depends(get_db_session),
):
    new_case = create_case(
        db_session,
        org_id=current_user.org_id,
        description=request_body.description,
        source=CaseSource.MANUAL,
        actor=actor_for(current_user),
        employee_id=resolve_case_employee_id(db_session, current_user, request_body.employee_id),
    )
    return commit_and_refresh(db_session, new_case)


@router.get("", response_model=list[CaseResponse])
def list_exception_cases(
    status_filter: CaseStatus | None = Query(default=None, alias="status"),
    current_user: User = Depends(require_reviewer),
    db_session: Session = Depends(get_db_session),
):
    case_query = (
        select(ExceptionCase)
        .where(ExceptionCase.org_id == current_user.org_id)
        .order_by(ExceptionCase.id.desc())
    )
    if status_filter is not None:
        case_query = case_query.where(ExceptionCase.status == status_filter)
    return db_session.scalars(case_query).all()


@router.get("/{case_id}", response_model=CaseDetailResponse)
def read_exception_case(
    case_id: int,
    current_user: User = Depends(require_reviewer),
    db_session: Session = Depends(get_db_session),
):
    requested_case = db_session.scalars(
        select(ExceptionCase)
        .options(selectinload(ExceptionCase.events))
        .where(ExceptionCase.id == case_id, ExceptionCase.org_id == current_user.org_id)
    ).one_or_none()
    if requested_case is None:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found")
    return requested_case


@router.post("/{case_id}/analyze", response_model=CaseResponse)
def analyze_exception_case(
    case_id: int,
    current_user: User = Depends(require_reviewer),
    db_session: Session = Depends(get_db_session),
):
    with workflow_errors_as_http_errors():
        locked_case = lock_case(db_session, case_id, current_user.org_id)
        run_stub_analysis(db_session, locked_case)
    return commit_and_refresh(db_session, locked_case)


@router.post("/{case_id}/approve", response_model=CaseResponse)
def approve_exception_case(
    case_id: int,
    request_body: CaseDecisionRequest | None = None,
    current_user: User = Depends(require_reviewer),
    db_session: Session = Depends(get_db_session),
):
    approval_note = request_body.note if request_body else None
    with workflow_errors_as_http_errors():
        locked_case = lock_case(db_session, case_id, current_user.org_id)
        transition_case(
            db_session,
            locked_case,
            CaseStatus.APPROVED,
            actor=actor_for(current_user),
            payload={"note": approval_note},
        )
    return commit_and_refresh(db_session, locked_case)


@router.post("/{case_id}/reject", response_model=CaseResponse)
def reject_exception_case(
    case_id: int,
    request_body: CaseRejectRequest,
    current_user: User = Depends(require_reviewer),
    db_session: Session = Depends(get_db_session),
):
    with workflow_errors_as_http_errors():
        locked_case = lock_case(db_session, case_id, current_user.org_id)
        transition_case(
            db_session,
            locked_case,
            CaseStatus.REJECTED,
            actor=actor_for(current_user),
            payload={"reason": request_body.reason},
        )
    return commit_and_refresh(db_session, locked_case)


@router.post("/{case_id}/execute", response_model=CaseResponse)
def execute_exception_case(
    case_id: int,
    current_user: User = Depends(require_reviewer),
    db_session: Session = Depends(get_db_session),
):
    with workflow_errors_as_http_errors():
        executed_case = run_stub_execution(
            db_session, case_id, current_user.org_id, actor=actor_for(current_user)
        )
    return commit_and_refresh(db_session, executed_case)
