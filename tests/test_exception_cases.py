import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database import SessionLocal
from app.main import app
from app.routers import exception_cases
from app.models import CaseEvent, CaseStatus, ExceptionCase
from app.workflow.stub_executor import run_stub_execution
from tests.conftest import DEFAULT_PASSWORD, bearer_headers

CASES_PATH = "/exception-cases"


def create_case(api_client, headers, description: str = "Forgot to clock out on Friday", **extra_fields) -> dict:
    create_response = api_client.post(CASES_PATH, headers=headers, json={"description": description} | extra_fields)
    assert create_response.status_code == 201
    return create_response.json()


def post_case_action(api_client, headers, case_id: int, action: str, json_body: dict | None = None):
    return api_client.post(f"{CASES_PATH}/{case_id}/{action}", headers=headers, json=json_body)


def case_event_count(case_id: int) -> int:
    with SessionLocal() as count_session:
        return count_session.scalar(select(func.count()).select_from(CaseEvent).where(CaseEvent.case_id == case_id))


def current_user_id(api_client, headers) -> int:
    return api_client.get("/users/me", headers=headers).json()["id"]


@pytest.fixture
def awaiting_approval_case(api_client, employee_headers, manager_headers) -> dict:
    new_case = create_case(api_client, employee_headers)
    analyze_response = post_case_action(api_client, manager_headers, new_case["id"], "analyze")
    assert analyze_response.status_code == 200
    return analyze_response.json()


@pytest.fixture
def approved_case(api_client, manager_headers, awaiting_approval_case) -> dict:
    approve_response = post_case_action(api_client, manager_headers, awaiting_approval_case["id"], "approve")
    assert approve_response.status_code == 200
    return approve_response.json()


@pytest.fixture
def executed_case(api_client, manager_headers, approved_case) -> dict:
    execute_response = post_case_action(api_client, manager_headers, approved_case["id"], "execute")
    assert execute_response.status_code == 200
    return execute_response.json()


@pytest.fixture
def other_organization_admin_headers(api_client) -> dict[str, str]:
    signup_response = api_client.post(
        "/organizations/signup",
        json={
            "organization_name": "Other Organization",
            "admin_name": "Other Admin",
            "admin_email": "other.admin@example.com",
            "admin_password": DEFAULT_PASSWORD,
        },
    )
    assert signup_response.status_code == 201
    return bearer_headers(signup_response.json()["access_token"])


def test_happy_path_from_creation_to_execution(api_client, employee_headers, manager_headers):
    created_case = create_case(api_client, employee_headers)
    assert created_case["status"] == "received"
    assert created_case["source"] == "manual"
    assert created_case["employee_id"] == current_user_id(api_client, employee_headers)

    analyzed_case = post_case_action(api_client, manager_headers, created_case["id"], "analyze").json()
    assert analyzed_case["status"] == "awaiting_approval"
    assert analyzed_case["proposed_adjustment"]["action"] == "manual_review"

    approved_case = post_case_action(
        api_client, manager_headers, created_case["id"], "approve", {"note": "Confirmed with supervisor"}
    ).json()
    assert approved_case["status"] == "approved"

    executed_case = post_case_action(api_client, manager_headers, created_case["id"], "execute").json()
    assert executed_case["status"] == "executed"

    case_detail = api_client.get(f"{CASES_PATH}/{created_case['id']}", headers=manager_headers).json()
    event_trail = [(event["event_type"], event["to_status"]) for event in case_detail["events"]]
    assert event_trail == [
        ("case_received", "received"),
        ("status_changed", "analyzing"),
        ("analysis_completed", None),
        ("status_changed", "awaiting_approval"),
        ("status_changed", "approved"),
        ("adjustment_executed", None),
        ("status_changed", "executed"),
    ]
    approval_event = case_detail["events"][4]
    manager_id = current_user_id(api_client, manager_headers)
    assert approval_event["actor"] == f"user:{manager_id}"
    assert approval_event["payload"] == {"note": "Confirmed with supervisor"}


def test_reject_records_reason(api_client, manager_headers, awaiting_approval_case):
    reject_response = post_case_action(
        api_client, manager_headers, awaiting_approval_case["id"], "reject", {"reason": "Shift was already correct"}
    )

    assert reject_response.status_code == 200
    assert reject_response.json()["status"] == "rejected"
    case_detail = api_client.get(f"{CASES_PATH}/{awaiting_approval_case['id']}", headers=manager_headers).json()
    assert case_detail["events"][-1]["payload"] == {"reason": "Shift was already correct"}


@pytest.mark.parametrize("reject_body", [None, {}, {"reason": ""}])
def test_reject_requires_reason(api_client, manager_headers, awaiting_approval_case, reject_body):
    reject_response = post_case_action(api_client, manager_headers, awaiting_approval_case["id"], "reject", reject_body)

    assert reject_response.status_code == 422


@pytest.mark.parametrize("action", ["approve", "execute"])
def test_received_case_cannot_skip_analysis(api_client, employee_headers, manager_headers, action):
    new_case = create_case(api_client, employee_headers)

    action_response = post_case_action(api_client, manager_headers, new_case["id"], action)

    assert action_response.status_code == 409


def test_case_cannot_be_analyzed_twice(api_client, manager_headers, awaiting_approval_case):
    assert post_case_action(api_client, manager_headers, awaiting_approval_case["id"], "analyze").status_code == 409


def test_case_awaiting_approval_cannot_be_executed(api_client, manager_headers, awaiting_approval_case):
    assert post_case_action(api_client, manager_headers, awaiting_approval_case["id"], "execute").status_code == 409


@pytest.mark.parametrize(
    "action, json_body",
    [("analyze", None), ("approve", None), ("reject", {"reason": "Too late"}), ("execute", None)],
)
def test_rejected_case_is_terminal(api_client, manager_headers, awaiting_approval_case, action, json_body):
    case_id = awaiting_approval_case["id"]
    post_case_action(api_client, manager_headers, case_id, "reject", {"reason": "Not needed"})

    action_response = post_case_action(api_client, manager_headers, case_id, action, json_body)

    assert action_response.status_code == 409


@pytest.mark.parametrize(
    "action, json_body",
    [("analyze", None), ("approve", None), ("reject", {"reason": "Too late"})],
)
def test_executed_case_is_terminal(api_client, manager_headers, executed_case, action, json_body):
    action_response = post_case_action(api_client, manager_headers, executed_case["id"], action, json_body)

    assert action_response.status_code == 409


def test_duplicate_execute_is_a_no_op(api_client, manager_headers, executed_case):
    event_count_after_first_execute = case_event_count(executed_case["id"])

    duplicate_response = post_case_action(api_client, manager_headers, executed_case["id"], "execute")

    assert duplicate_response.status_code == 200
    assert duplicate_response.json()["status"] == "executed"
    assert case_event_count(executed_case["id"]) == event_count_after_first_execute


def test_executor_rereads_case_already_loaded_in_session(approved_case):
    approved_case_id = approved_case["id"]
    org_id = approved_case["org_id"]
    with SessionLocal() as stale_session:
        stale_case = stale_session.get(ExceptionCase, approved_case_id)
        assert stale_case.status == CaseStatus.APPROVED
        with SessionLocal() as first_worker_session:
            run_stub_execution(first_worker_session, approved_case_id, org_id, actor="worker:first")
            first_worker_session.commit()
        event_count_after_first_execution = case_event_count(approved_case_id)

        duplicate_result = run_stub_execution(stale_session, approved_case_id, org_id, actor="worker:second")
        stale_session.commit()

    assert duplicate_result.status == CaseStatus.EXECUTED
    assert case_event_count(approved_case_id) == event_count_after_first_execution


def test_case_from_other_organization_is_not_found(
    api_client, manager_headers, awaiting_approval_case, other_organization_admin_headers
):
    case_id = awaiting_approval_case["id"]

    assert api_client.get(f"{CASES_PATH}/{case_id}", headers=other_organization_admin_headers).status_code == 404
    for action, json_body in [
        ("analyze", None),
        ("approve", None),
        ("reject", {"reason": "Not ours"}),
        ("execute", None),
    ]:
        action_response = post_case_action(api_client, other_organization_admin_headers, case_id, action, json_body)
        assert action_response.status_code == 404
    assert api_client.get(CASES_PATH, headers=other_organization_admin_headers).json() == []
    assert api_client.get(f"{CASES_PATH}/{case_id}", headers=manager_headers).json()["status"] == "awaiting_approval"


def test_missing_case_is_not_found(api_client, manager_headers):
    assert api_client.get(f"{CASES_PATH}/9999", headers=manager_headers).status_code == 404
    assert post_case_action(api_client, manager_headers, 9999, "analyze").status_code == 404


def test_employee_cannot_review_cases(api_client, employee_headers, awaiting_approval_case):
    case_id = awaiting_approval_case["id"]

    assert post_case_action(api_client, employee_headers, case_id, "approve").status_code == 403
    assert post_case_action(api_client, employee_headers, case_id, "reject", {"reason": "Mine"}).status_code == 403
    assert post_case_action(api_client, employee_headers, case_id, "execute").status_code == 403
    assert post_case_action(api_client, employee_headers, case_id, "analyze").status_code == 403
    assert api_client.get(f"{CASES_PATH}/{case_id}", headers=employee_headers).status_code == 403
    assert api_client.get(CASES_PATH, headers=employee_headers).status_code == 403


def test_create_requires_authentication(api_client):
    assert api_client.post(CASES_PATH, json={"description": "Anonymous"}).status_code == 401


def test_employee_case_is_always_about_the_employee(api_client, employee_headers, manager_headers):
    manager_id = current_user_id(api_client, manager_headers)

    created_case = create_case(api_client, employee_headers, employee_id=manager_id)

    assert created_case["employee_id"] == current_user_id(api_client, employee_headers)


def test_manager_can_file_case_for_employee_in_same_organization(api_client, manager_headers, employee_headers):
    employee_id = current_user_id(api_client, employee_headers)

    created_case = create_case(api_client, manager_headers, employee_id=employee_id)

    assert created_case["employee_id"] == employee_id


def test_manager_cannot_file_case_for_user_in_other_organization(
    api_client, manager_headers, other_organization_admin_headers
):
    other_organization_user_id = current_user_id(api_client, other_organization_admin_headers)

    create_response = api_client.post(
        CASES_PATH,
        headers=manager_headers,
        json={"description": "Wrong organization", "employee_id": other_organization_user_id},
    )

    assert create_response.status_code == 422


def test_list_is_newest_first_and_filters_by_status(api_client, employee_headers, manager_headers):
    first_case = create_case(api_client, employee_headers, "First")
    second_case = create_case(api_client, employee_headers, "Second")
    post_case_action(api_client, manager_headers, first_case["id"], "analyze")

    all_case_ids = [listed["id"] for listed in api_client.get(CASES_PATH, headers=manager_headers).json()]
    received_cases = api_client.get(CASES_PATH, headers=manager_headers, params={"status": "received"}).json()

    assert all_case_ids == [second_case["id"], first_case["id"]]
    assert [listed["id"] for listed in received_cases] == [second_case["id"]]


def test_concurrent_approve_and_reject_have_exactly_one_winner(monkeypatch, manager_headers, awaiting_approval_case):
    case_id = awaiting_approval_case["id"]
    original_transition_case = exception_cases.transition_case

    def slow_transition_case(*arguments, **keyword_arguments):
        time.sleep(0.3)
        return original_transition_case(*arguments, **keyword_arguments)

    monkeypatch.setattr(exception_cases, "transition_case", slow_transition_case)
    competing_decisions = [("approve", {"note": "Looks right"}), ("reject", {"reason": "Looks wrong"})]
    start_barrier = threading.Barrier(len(competing_decisions), timeout=10)

    def decide_after_barrier(decision: tuple[str, dict]) -> tuple[str, int]:
        action, json_body = decision
        with TestClient(app) as thread_client:
            start_barrier.wait()
            decision_response = post_case_action(thread_client, manager_headers, case_id, action, json_body)
            return action, decision_response.status_code

    with ThreadPoolExecutor(max_workers=len(competing_decisions)) as thread_pool:
        decision_results = dict(thread_pool.map(decide_after_barrier, competing_decisions))

    assert sorted(decision_results.values()) == [200, 409]
    winning_action = next(action for action, status_code in decision_results.items() if status_code == 200)
    expected_status = "approved" if winning_action == "approve" else "rejected"
    with SessionLocal() as check_session:
        assert check_session.get(ExceptionCase, case_id).status.value == expected_status
    assert case_event_count(case_id) == 5
