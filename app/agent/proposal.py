from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.agent.tools import build_submission_tool


class ProposedAction(StrEnum):
    SET_CLOCK_OUT = "set_clock_out"
    NO_CHANGE = "no_change"
    ESCALATE_TO_HUMAN = "escalate_to_human"


class AdjustmentProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ProposedAction
    shift_id: int | None = Field(default=None, gt=0)
    corrected_clock_out_at: AwareDatetime | None = None
    reason: str = Field(min_length=1, max_length=1000)
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def check_fields_match_action(self) -> "AdjustmentProposal":
        changes_a_shift = self.action == ProposedAction.SET_CLOCK_OUT
        has_shift_fields = self.shift_id is not None or self.corrected_clock_out_at is not None
        if changes_a_shift and (self.shift_id is None or self.corrected_clock_out_at is None):
            raise ValueError("set_clock_out requires shift_id and corrected_clock_out_at")
        if not changes_a_shift and has_shift_fields:
            raise ValueError(f"{self.action.value} must not include shift_id or corrected_clock_out_at")
        return self


SUBMIT_PROPOSAL_TOOL = build_submission_tool(
    name="submit_proposal",
    description=(
        "Submit your final proposed timesheet adjustment. "
        "Call this exactly once, after you have looked up the records you need."
    ),
    schema_model=AdjustmentProposal,
)