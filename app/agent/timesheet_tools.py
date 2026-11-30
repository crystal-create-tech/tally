from dataclasses import replace
from datetime import timedelta

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.case_context import CaseContext
from app.agent.proposal import SUBMIT_PROPOSAL_TOOL, AdjustmentProposal, ProposedAction
from app.agent.tools import RegisteredTool, SubmissionTool, ToolRegistry, build_tool
from app.models import Shift

MAX_SHIFT_DURATION = timedelta(hours=16)
MAX_SHIFTS_RETURNED = 50


class GetRecentShiftsArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days_back: int = Field(default=7, ge=1, le=31)


def serialize_shift(shift: Shift) -> dict:
    return {
        "shift_id": shift.id,
        "clock_in_at": shift.clock_in_at.isoformat(),
        "clock_out_at": shift.clock_out_at.isoformat() if shift.clock_out_at else None,
        "source": shift.source.value,
    }


def find_employee_shift(db_session: Session, case_context: CaseContext, shift_id: int) -> Shift | None:
    return db_session.scalars(
        select(Shift).where(
            Shift.id == shift_id,
            Shift.org_id == case_context.org_id,
            Shift.user_id == case_context.employee_id,
        )
    ).one_or_none()


def build_get_recent_shifts_tool(db_session: Session, case_context: CaseContext) -> RegisteredTool:
    def get_recent_shifts(arguments: GetRecentShiftsArguments) -> dict:
        recent_shifts = db_session.scalars(
            select(Shift)
            .where(
                Shift.org_id == case_context.org_id,
                Shift.user_id == case_context.employee_id,
                Shift.clock_in_at >= func.now() - timedelta(days=arguments.days_back),
            )
            .order_by(Shift.clock_in_at.desc())
            .limit(MAX_SHIFTS_RETURNED)
        ).all()
        return {
            "organization_timezone": case_context.organization_timezone,
            "shifts": [serialize_shift(shift) for shift in recent_shifts],
        }

    return build_tool(
        name="get_recent_shifts",
        description="List the employee's shifts that started in the last days_back days, newest first. Times are UTC.",
        arguments_model=GetRecentShiftsArguments,
        handler=get_recent_shifts,
    )


def build_proposal_rule_checker(db_session: Session, case_context: CaseContext):
    def check_proposal_rules(proposal: AdjustmentProposal) -> list[dict[str, str]]:
        if proposal.action != ProposedAction.SET_CLOCK_OUT:
            return []
        target_shift = find_employee_shift(db_session, case_context, proposal.shift_id)
        if target_shift is None:
            return [{"field": "shift_id", "problem": f"Shift {proposal.shift_id} is not one of this employee's shifts"}]

        problems = []
        shift_duration = proposal.corrected_clock_out_at - target_shift.clock_in_at
        if shift_duration <= timedelta(0):
            problems.append(
                {"field": "corrected_clock_out_at", "problem": "Must be after the shift's clock_in_at"}
            )
        elif shift_duration > MAX_SHIFT_DURATION:
            problems.append(
                {"field": "corrected_clock_out_at", "problem": "Shift would be longer than 16 hours"}
            )
        if proposal.corrected_clock_out_at > db_session.scalar(select(func.now())):
            problems.append({"field": "corrected_clock_out_at", "problem": "Must not be in the future"})
        return problems

    return check_proposal_rules


def build_case_toolkit(db_session: Session, case_context: CaseContext) -> tuple[ToolRegistry, SubmissionTool]:
    tool_registry = ToolRegistry([build_get_recent_shifts_tool(db_session, case_context)])
    submission_tool = replace(
        SUBMIT_PROPOSAL_TOOL,
        check_business_rules=build_proposal_rule_checker(db_session, case_context),
    )
    return tool_registry, submission_tool