import json
import logging
import re
import sys

from app.logging_config import JsonFormatter, current_request_id
from tests.conftest import DEFAULT_PASSWORD, bearer_headers, logged_exception_text

GENERATED_REQUEST_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


def access_log_records(caplog) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == "app.access"]


def test_response_includes_generated_request_id(api_client):
    health_response = api_client.get("/health")

    assert GENERATED_REQUEST_ID_PATTERN.fullmatch(health_response.headers["X-Request-ID"])


def test_valid_incoming_request_id_is_returned(api_client):
    health_response = api_client.get("/health", headers={"X-Request-ID": "upstream-trace.42_a"})

    assert health_response.headers["X-Request-ID"] == "upstream-trace.42_a"


def test_invalid_incoming_request_id_is_replaced(api_client):
    for invalid_request_id in ["has spaces", "x" * 129, "quote\"injection"]:
        health_response = api_client.get("/health", headers={"X-Request-ID": invalid_request_id})

        assert GENERATED_REQUEST_ID_PATTERN.fullmatch(health_response.headers["X-Request-ID"])


def test_each_request_writes_one_access_log_line(api_client, caplog):
    caplog.set_level(logging.INFO)

    api_client.get("/health", headers={"X-Request-ID": "access-log-check"})

    [access_record] = access_log_records(caplog)
    assert access_record.request_id == "access-log-check"
    assert access_record.method == "GET"
    assert access_record.path == "/health"
    assert access_record.status_code == 200
    assert access_record.duration_ms >= 0


def test_unhandled_exception_returns_500_with_request_id(api_client, caplog, rejected_user_name):
    caplog.set_level(logging.INFO)

    failing_response = api_client.post(
        "/organizations/signup",
        headers={"X-Request-ID": "failing-request"},
        json={
            "organization_name": "Broken Organization",
            "admin_name": rejected_user_name,
            "admin_email": "broken@example.com",
            "admin_password": DEFAULT_PASSWORD,
        },
    )

    assert failing_response.status_code == 500
    assert failing_response.json() == {"detail": "Internal server error", "request_id": "failing-request"}
    assert failing_response.headers["X-Request-ID"] == "failing-request"
    [error_record] = [record for record in caplog.records if record.name == "app.errors"]
    assert error_record.request_id == "failing-request"
    assert "IntegrityError" in logged_exception_text(caplog)
    [access_record] = access_log_records(caplog)
    assert access_record.status_code == 500


def test_json_formatter_writes_fields_extras_and_stack_trace():
    request_id_token = current_request_id.set("formatter-check")
    try:
        try:
            raise ValueError("boom")
        except ValueError:
            log_record = logging.getLogger("app.test").makeRecord(
                "app.test", logging.ERROR, __file__, 1, "Something failed", None,
                exc_info=sys.exc_info(), extra={"path": "/health"},
            )
    finally:
        current_request_id.reset(request_id_token)

    log_entry = json.loads(JsonFormatter().format(log_record))

    assert log_entry["level"] == "ERROR"
    assert log_entry["logger"] == "app.test"
    assert log_entry["message"] == "Something failed"
    assert log_entry["request_id"] == "formatter-check"
    assert log_entry["path"] == "/health"
    assert "ValueError: boom" in log_entry["exception"]
    assert "timestamp" in log_entry


def test_logs_never_contain_passwords_hashes_or_tokens(api_client, caplog, rejected_user_name):
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine")
    secret_password = "very-secret-password-value"

    signup_response = api_client.post(
        "/organizations/signup",
        json={
            "organization_name": "Secret Organization",
            "admin_name": "Secret Admin",
            "admin_email": "secret@example.com",
            "admin_password": secret_password,
        },
    )
    access_token = signup_response.json()["access_token"]
    api_client.post("/auth/login", data={"username": "secret@example.com", "password": secret_password})
    api_client.get("/users/me", headers=bearer_headers(access_token))
    api_client.post(
        "/users",
        headers=bearer_headers(access_token),
        json={"name": rejected_user_name, "email": "leak.check@example.com", "password": secret_password},
    )

    formatter = JsonFormatter()
    all_log_output = "\n".join(formatter.format(record) for record in caplog.records)
    assert "INSERT INTO users" in all_log_output
    assert "test_rejects_user_name" in all_log_output
    for forbidden_text in [secret_password, access_token, "$argon2", "Authorization", "Bearer"]:
        assert forbidden_text not in all_log_output


def test_uvicorn_access_log_is_silenced_in_favor_of_app_access_log():
    uvicorn_access_logger = logging.getLogger("uvicorn.access")

    assert uvicorn_access_logger.propagate is False
    application_handlers = [
        handler for handler in uvicorn_access_logger.handlers if not type(handler).__module__.startswith("_pytest")
    ]
    assert application_handlers == []


def test_json_formatter_drops_uvicorn_color_message():
    uvicorn_record = logging.getLogger("uvicorn.error").makeRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "Started server process [%d]", (1,), None,
        extra={"color_message": "Started server process [\u001b[36m%d\u001b[0m]"},
    )

    log_entry = json.loads(JsonFormatter().format(uvicorn_record))

    assert log_entry["message"] == "Started server process [1]"
    assert "color_message" not in log_entry
