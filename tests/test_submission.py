import json
from datetime import datetime, timezone

from app.agent.harness import StopReason, run_agent
from app.agent.model_client import FakeModelClient, ModelResponse, TokenUsage, ToolCall
from app.agent.proposal import SUBMIT_PROPOSAL_TOOL, AdjustmentProposal, ProposedAction
from app.agent.tools import ToolRegistry

SYSTEM_PROMPT = "You resolve timesheet exceptions."

VALID_PROPOSAL_ARGUMENTS = {
    "action": "set_clock_out",
    "shift_id": 12,
    "corrected_clock_out_at": "2026-11-27T17:00:00Z",
    "reason": "Employee reports leaving at 5pm, which matches the scheduled end of the shift.",
    "confidence": 0.8,
}


def submit_call(arguments: dict, call_id: str = "call_submit") -> ToolCall:
    return ToolCall(call_id=call_id, tool_name="submit_proposal", arguments=arguments)


def tool_calls_response(*tool_calls: ToolCall) -> ModelResponse:
    return ModelResponse(text=None, tool_calls=tool_calls, usage=TokenUsage(10, 10), model_name="fake-model")


def text_response(text: str) -> ModelResponse:
    return ModelResponse(text=text, tool_calls=(), usage=TokenUsage(10, 10), model_name="fake-model")


def run_with_submission_tool(fake_model: FakeModelClient):
    return run_agent(
        fake_model,
        SYSTEM_PROMPT,
        "I forgot to clock out on Friday",
        ToolRegistry([]),
        submission_tool=SUBMIT_PROPOSAL_TOOL,
    )


def rejection_from_request(fake_model: FakeModelClient, request_index: int) -> dict:
    return json.loads(fake_model.received_requests[request_index][-1].content)


def test_valid_submission_returns_typed_proposal():
    fake_model = FakeModelClient([tool_calls_response(submit_call(VALID_PROPOSAL_ARGUMENTS))])

    run_result = run_with_submission_tool(fake_model)

    assert run_result.stop_reason == StopReason.SUBMITTED
    assert isinstance(run_result.submission, AdjustmentProposal)
    assert run_result.submission.action == ProposedAction.SET_CLOCK_OUT
    assert run_result.submission.corrected_clock_out_at == datetime(2026, 11, 27, 17, 0, tzinfo=timezone.utc)


def test_invalid_submission_is_sent_back_and_model_can_fix_it():
    incomplete_arguments = VALID_PROPOSAL_ARGUMENTS | {"corrected_clock_out_at": None}
    fake_model = FakeModelClient(
        [
            tool_calls_response(submit_call(incomplete_arguments, "call_1")),
            tool_calls_response(submit_call(VALID_PROPOSAL_ARGUMENTS, "call_2")),
        ]
    )

    run_result = run_with_submission_tool(fake_model)

    rejection = rejection_from_request(fake_model, 1)
    assert rejection["ok"] is False
    assert "corrected_clock_out_at" in json.dumps(rejection["validation_errors"])
    assert run_result.stop_reason == StopReason.SUBMITTED
    assert run_result.iterations == 2


def test_extra_fields_such_as_self_approval_are_rejected():
    self_approving_arguments = VALID_PROPOSAL_ARGUMENTS | {"approved": True}
    fake_model = FakeModelClient(
        [tool_calls_response(submit_call(self_approving_arguments)), text_response("I cannot submit this.")]
    )

    run_result = run_with_submission_tool(fake_model)

    rejected_fields = [error["field"] for error in rejection_from_request(fake_model, 1)["validation_errors"]]
    assert rejected_fields == ["approved"]
    assert run_result.stop_reason == StopReason.ENDED_WITHOUT_SUBMISSION
    assert run_result.submission is None


def test_time_without_timezone_is_rejected():
    naive_time_arguments = VALID_PROPOSAL_ARGUMENTS | {"corrected_clock_out_at": "2026-11-27T17:00:00"}
    fake_model = FakeModelClient(
        [tool_calls_response(submit_call(naive_time_arguments)), text_response("Giving up.")]
    )

    run_result = run_with_submission_tool(fake_model)

    rejected_fields = [error["field"] for error in rejection_from_request(fake_model, 1)["validation_errors"]]
    assert rejected_fields == ["corrected_clock_out_at"]
    assert run_result.stop_reason == StopReason.ENDED_WITHOUT_SUBMISSION


def test_no_change_must_not_name_a_shift():
    contradictory_arguments = VALID_PROPOSAL_ARGUMENTS | {"action": "no_change"}
    fake_model = FakeModelClient(
        [tool_calls_response(submit_call(contradictory_arguments)), text_response("Giving up.")]
    )

    run_with_submission_tool(fake_model)

    assert "must not include shift_id" in json.dumps(rejection_from_request(fake_model, 1))


def test_escalation_needs_no_shift_fields():
    escalation_arguments = {
        "action": "escalate_to_human",
        "reason": "Two overlapping shifts, cannot tell which one is wrong.",
        "confidence": 0.3,
    }
    fake_model = FakeModelClient([tool_calls_response(submit_call(escalation_arguments))])

    run_result = run_with_submission_tool(fake_model)

    assert run_result.stop_reason == StopReason.SUBMITTED
    assert run_result.submission.action == ProposedAction.ESCALATE_TO_HUMAN


def test_text_answer_without_submission_is_not_a_success():
    fake_model = FakeModelClient([text_response("You should set the clock-out to 5pm.")])

    run_result = run_with_submission_tool(fake_model)

    assert run_result.stop_reason == StopReason.ENDED_WITHOUT_SUBMISSION
    assert run_result.submission is None