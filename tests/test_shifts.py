import datetime
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.main import app


def test_clock_in_opens_shift_with_default_source(api_client, employee_headers):
    clock_in_response = api_client.post("/shifts/clock-in", headers=employee_headers, json={})

    assert clock_in_response.status_code == 201
    opened_shift = clock_in_response.json()
    assert opened_shift["clock_out_at"] is None
    assert opened_shift["source"] == "mobile"


def test_clock_in_records_requested_source(api_client, employee_headers):
    clock_in_response = api_client.post("/shifts/clock-in", headers=employee_headers, json={"source": "kiosk"})

    assert clock_in_response.json()["source"] == "kiosk"


def test_clock_in_rejects_unknown_source(api_client, employee_headers):
    clock_in_response = api_client.post("/shifts/clock-in", headers=employee_headers, json={"source": "fax"})

    assert clock_in_response.status_code == 422


def test_second_clock_in_is_rejected_while_shift_is_open(api_client, employee_headers):
    api_client.post("/shifts/clock-in", headers=employee_headers, json={})

    second_clock_in_response = api_client.post("/shifts/clock-in", headers=employee_headers, json={})

    assert second_clock_in_response.status_code == 409


def test_clock_out_closes_open_shift(api_client, employee_headers):
    opened_shift = api_client.post("/shifts/clock-in", headers=employee_headers, json={}).json()

    clock_out_response = api_client.post("/shifts/clock-out", headers=employee_headers)

    assert clock_out_response.status_code == 200
    closed_shift = clock_out_response.json()
    assert closed_shift["id"] == opened_shift["id"]
    clock_in_at = datetime.datetime.fromisoformat(closed_shift["clock_in_at"])
    clock_out_at = datetime.datetime.fromisoformat(closed_shift["clock_out_at"])
    assert clock_out_at > clock_in_at


def test_clock_out_without_open_shift_is_rejected(api_client, employee_headers):
    clock_out_response = api_client.post("/shifts/clock-out", headers=employee_headers)

    assert clock_out_response.status_code == 409


def test_clock_in_is_allowed_again_after_clock_out(api_client, employee_headers):
    first_shift = api_client.post("/shifts/clock-in", headers=employee_headers, json={}).json()
    api_client.post("/shifts/clock-out", headers=employee_headers)

    second_clock_in_response = api_client.post("/shifts/clock-in", headers=employee_headers, json={})

    assert second_clock_in_response.status_code == 201
    assert second_clock_in_response.json()["id"] != first_shift["id"]


def test_open_shifts_are_tracked_per_user(api_client, employee_headers, manager_headers):
    employee_clock_in_response = api_client.post("/shifts/clock-in", headers=employee_headers, json={})
    manager_clock_in_response = api_client.post("/shifts/clock-in", headers=manager_headers, json={})

    assert employee_clock_in_response.status_code == 201
    assert manager_clock_in_response.status_code == 201


def test_shift_endpoints_require_authentication(api_client):
    assert api_client.post("/shifts/clock-in", json={}).status_code == 401
    assert api_client.post("/shifts/clock-out").status_code == 401


def test_concurrent_clock_ins_open_only_one_shift(employee_headers):
    concurrent_request_count = 5
    start_barrier = threading.Barrier(concurrent_request_count, timeout=10)

    def clock_in_after_barrier() -> int:
        with TestClient(app) as thread_client:
            start_barrier.wait()
            return thread_client.post("/shifts/clock-in", headers=employee_headers, json={}).status_code

    with ThreadPoolExecutor(max_workers=concurrent_request_count) as thread_pool:
        status_codes = list(thread_pool.map(lambda _: clock_in_after_barrier(), range(concurrent_request_count)))

    assert sorted(status_codes) == [201] + [409] * (concurrent_request_count - 1)
