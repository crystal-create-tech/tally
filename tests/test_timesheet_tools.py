import json
from datetime import datetime, timedelta, timezone

import pytest

from app.agent.case_context import CaseNotAgentReadyError, build_case_context
from app.agent.harness import StopReason, run_agent
from app.agent.model_client import FakeModelClient, ToolCall
from app.agent.timesheet_tools import build_case_toolkit
from app.models import CaseSource, ExceptionCase, Organization, Shift, User
from tests.agent_helpers import submit_call, text_response, tool_calls_response, tool_output_sent_back

SYSTEM_PROMPT = "You resolve timesheet exceptions."


@pytest.fixture
def seeded_records(db_session) -> dict:
    home_organization = Organization(name="Home Organization", timezone="America/Los_Angeles")
    other_organization = Organization(name="Other Organization", timezone="America/New_York")
    db_session.add_all([home_organization, other_organization])
    db_session.flush()

    employee = User(org_id=home_organization.id, email="worker@example.com", name="Worker", password_hash="unused")
    coworker = User(org_id=home_organization.id, email="coworker@example.com", name="Coworker", password_hash="unused")
    outsider = User(org_id=other_organization.id, email="outsider@example.com", name="Outsider", password_hash="unused")
    db_session.add_all([employee, coworker, outsider])
    db_session.flush()

    current_time = datetime.now(timezone.utc)
    forgotten_shift = Shift(
        org_id=home_organization.id, user_id=employee.id, clock_in_at=current_time - timedelta(days=2)
    )
    old_shift = Shift(
        org_id=home_organization.id,
        user_id=employee.id,
        clock_in_at=current_time - timedelta(days=40),
        clock_out_at=current_time - timedelta(days=40) + timedelta(hours=8),
    )
    coworker_shift = Shift(
        org_id=home_organization.id, user_id=coworker.id, clock_in_at=current_time - timedelta(days=1)
    )
    outsider_shift = Shift(
        org_id=other_organization.id, user_id=outsider.id, clock_in_at=current_time - timedelta(days=1)
    )
    exception_case = ExceptionCase(
        org_id=home_organization.id,
        employee_id=employee.id,
        source=CaseSource.MANUAL,
        description="I forgot to clock out two days ago",
    )
    db_session.add_all([forgotten_shift, old_shift, coworker_shift, outsider_shift, exception_case])
    db_session.commit()
    return {
        "employee": employee,
        "coworker": coworker,
        "forgotten_shift": forgotten_shift,
        "coworker_shift": coworker_shift,
        "outsider_shift": outsider_shift,
        "case": exception_case,
    }


def set_clock_out_arguments(shift_id: int, corrected_clock_out_at: datetime) -> dict:
    return {
        "action": "set_clock_out",
        "shift_id": shift_id,
        "corrected_clock_out_at": corrected_clock_out_at.isoformat(),
        "reason": "Employee forgot to clock out.",
        "confidence": 0.7,
    }


def run_case_agent(db_session, seeded_records: dict, scripted_responses: list):
    case_context = build_case_context(db_session, seeded_records["case"])
    tool_registry, submission_tool = build_case_toolkit(db_session, case_context)
    fake_model = FakeModelClient(list(scripted_responses))
    run_result = run_agent(
        fake_model,
        SYSTEM_PROMPT,
        seeded_records["case"].description,
        tool_registry,
        submission_tool=submission_tool,
    )
    return fake_model, run_result


def rejected_fields(tool_output: dict) -> list[str]:
    return [error["field"] for error in tool_output["validation_errors"]]


def test_case_context_comes_from_the_case_record(db_session, seeded_records):
    case_context = build_case_context(db_session, seeded_records["case"])

    assert case_context.employee_id == seeded_records["employee"].id
    assert case_context.org_id == seeded_records["employee"].org_id
    assert case_context.organization_timezone == "America/Los_Angeles"


def test_case_without_employee_is_not_agent_ready(db_session, seeded_records):
    anonymous_case = ExceptionCase(
        org_id=seeded_records["employee"].org_id,
        employee_id=None,
        source=CaseSource.EMAIL,
        description="Someone forgot to clock out",
    )
    db_session.add(anonymous_case)
    db_session.commit()

    with pytest.raises(CaseNotAgentReadyError):
        build_case_context(db_session, anonymous_case)


def test_recent_shifts_only_include_this_employee(db_session, seeded_records):
    fake_model, _ = run_case_agent(
        db_session,
        seeded_records,
        [
            tool_calls_response(ToolCall(call_id="call_1", tool_name="get_recent_shifts", arguments={"days_back": 31})),
            text_response("Done looking."),
        ],
    )

    tool_output = tool_output_sent_back(fake_model, 1)
    returned_shift_ids = [shift["shift_id"] for shift in tool_output["result"]["shifts"]]
    assert returned_shift_ids == [seeded_records["forgotten_shift"].id]
    assert tool_output["result"]["organization_timezone"] == "America/Los_Angeles"


def test_tools_offered_to_model_have_no_identity_parameters(db_session, seeded_records):
    case_context = build_case_context(db_session, seeded_records["case"])
    tool_registry, submission_tool = build_case_toolkit(db_session, case_context)

    offered_schemas = json.dumps(
        [tool_definition.parameters_schema for tool_definition in tool_registry.definitions()]
        + [submission_tool.definition.parameters_schema]
    )

    for identity_field in ["employee_id", "org_id", "user_id"]:
        assert identity_field not in offered_schemas


def test_model_cannot_choose_whose_shifts_to_read(db_session, seeded_records):
    snooping_call = ToolCall(
        call_id="call_1",
        tool_name="get_recent_shifts",
        arguments={"employee_id": seeded_records["coworker"].id},
    )

    fake_model, _ = run_case_agent(
        db_session, seeded_records, [tool_calls_response(snooping_call), text_response("Giving up.")]
    )

    tool_output = tool_output_sent_back(fake_model, 1)
    assert tool_output["ok"] is False
    assert rejected_fields(tool_output) == ["employee_id"]


@pytest.mark.parametrize("foreign_shift_key", ["coworker_shift", "outsider_shift"])
def test_proposal_for_someone_elses_shift_is_rejected(db_session, seeded_records, foreign_shift_key):
    foreign_shift = seeded_records[foreign_shift_key]
    proposal_arguments = set_clock_out_arguments(foreign_shift.id, foreign_shift.clock_in_at + timedelta(hours=8))

    fake_model, run_result = run_case_agent(
        db_session,
        seeded_records,
        [tool_calls_response(submit_call(proposal_arguments)), text_response("Giving up.")],
    )

    assert tool_output_sent_back(fake_model, 1)["validation_errors"] == [
        {"field": "shift_id", "problem": f"Shift {foreign_shift.id} is not one of this employee's shifts"}
    ]
    assert run_result.stop_reason == StopReason.ENDED_WITHOUT_SUBMISSION


def test_clock_out_before_clock_in_is_rejected(db_session, seeded_records):
    forgotten_shift = seeded_records["forgotten_shift"]
    proposal_arguments = set_clock_out_arguments(forgotten_shift.id, forgotten_shift.clock_in_at - timedelta(hours=1))

    fake_model, _ = run_case_agent(
        db_session,
        seeded_records,
        [tool_calls_response(submit_call(proposal_arguments)), text_response("Giving up.")],
    )

    assert rejected_fields(tool_output_sent_back(fake_model, 1)) == ["corrected_clock_out_at"]


def test_overly_long_shift_is_rejected(db_session, seeded_records):
    forgotten_shift = seeded_records["forgotten_shift"]
    proposal_arguments = set_clock_out_arguments(forgotten_shift.id, forgotten_shift.clock_in_at + timedelta(hours=20))

    fake_model, _ = run_case_agent(
        db_session,
        seeded_records,
        [tool_calls_response(submit_call(proposal_arguments)), text_response("Giving up.")],
    )

    assert "longer than 16 hours" in json.dumps(tool_output_sent_back(fake_model, 1))


def test_clock_out_in_the_future_is_rejected(db_session, seeded_records):
    proposal_arguments = set_clock_out_arguments(
        seeded_records["forgotten_shift"].id, datetime.now(timezone.utc) + timedelta(hours=1)
    )

    fake_model, _ = run_case_agent(
        db_session,
        seeded_records,
        [tool_calls_response(submit_call(proposal_arguments)), text_response("Giving up.")],
    )

    assert "Must not be in the future" in json.dumps(tool_output_sent_back(fake_model, 1))


def test_agent_investigates_then_submits_valid_proposal(db_session, seeded_records):
    forgotten_shift = seeded_records["forgotten_shift"]
    corrected_time = forgotten_shift.clock_in_at + timedelta(hours=8)

    _, run_result = run_case_agent(
        db_session,
        seeded_records,
        [
            tool_calls_response(ToolCall(call_id="call_1", tool_name="get_recent_shifts", arguments={"days_back": 7})),
            tool_calls_response(submit_call(set_clock_out_arguments(forgotten_shift.id, corrected_time))),
        ],
    )

    assert run_result.stop_reason == StopReason.SUBMITTED
    assert run_result.submission.shift_id == forgotten_shift.id
    assert run_result.submission.corrected_clock_out_at == corrected_time
    assert run_result.iterations == 2