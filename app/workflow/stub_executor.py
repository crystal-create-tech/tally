from sqlalchemy.orm import Session

from app.models import CaseStatus, ExceptionCase
from app.workflow.state_machine import InvalidTransitionError, lock_case, record_event, transition_case


def run_stub_execution(db_session: Session, case_id: int, org_id: int, actor: str) -> ExceptionCase:
    locked_case = lock_case(db_session, case_id, org_id)
    if locked_case.status == CaseStatus.EXECUTED:
        return locked_case
    if locked_case.status != CaseStatus.APPROVED:
        raise InvalidTransitionError(
            f"Cannot execute case {case_id} in status {locked_case.status.value}"
        )
    record_event(
        db_session,
        locked_case,
        "adjustment_executed",
        actor="stub_executor",
        payload=locked_case.proposed_adjustment or {},
    )
    return transition_case(db_session, locked_case, CaseStatus.EXECUTED, actor)
