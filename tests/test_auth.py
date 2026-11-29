import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.routers import auth
from app.security import create_access_token
from tests.conftest import DEFAULT_PASSWORD, bearer_headers, logged_exception_text


def signup_payload(admin_email: str = "owner@example.com", timezone_name: str = "America/Los_Angeles") -> dict:
    return {
        "organization_name": "Signup Organization",
        "timezone": timezone_name,
        "admin_name": "Owner",
        "admin_email": admin_email,
        "admin_password": DEFAULT_PASSWORD,
    }


def test_signup_returns_token_for_admin(api_client):
    signup_response = api_client.post("/organizations/signup", json=signup_payload())

    assert signup_response.status_code == 201
    current_user = api_client.get(
        "/users/me", headers=bearer_headers(signup_response.json()["access_token"])
    ).json()
    assert current_user["email"] == "owner@example.com"
    assert current_user["role"] == "admin"


def test_signup_rejects_duplicate_email(api_client):
    api_client.post("/organizations/signup", json=signup_payload())

    duplicate_response = api_client.post("/organizations/signup", json=signup_payload())

    assert duplicate_response.status_code == 409


def test_signup_rejects_unknown_timezone(api_client):
    signup_response = api_client.post(
        "/organizations/signup", json=signup_payload(timezone_name="Mars/Olympus_Mons")
    )

    assert signup_response.status_code == 422


def test_login_succeeds_with_correct_password(api_client, admin_headers):
    login_response = api_client.post(
        "/auth/login", data={"username": "admin@example.com", "password": DEFAULT_PASSWORD}
    )

    assert login_response.status_code == 200
    assert login_response.json()["token_type"] == "bearer"


def test_login_rejects_wrong_password(api_client, admin_headers):
    login_response = api_client.post(
        "/auth/login", data={"username": "admin@example.com", "password": "wrong-password"}
    )

    assert login_response.status_code == 401


def test_login_rejects_unknown_email(api_client):
    login_response = api_client.post(
        "/auth/login", data={"username": "nobody@example.com", "password": DEFAULT_PASSWORD}
    )

    assert login_response.status_code == 401


def test_protected_route_requires_token(api_client):
    assert api_client.get("/users/me").status_code == 401


def test_protected_route_rejects_malformed_token(api_client):
    assert api_client.get("/users/me", headers=bearer_headers("not-a-jwt")).status_code == 401


def test_protected_route_rejects_expired_token(api_client, admin_headers):
    expired_token = jwt.encode(
        {"sub": "1", "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    assert api_client.get("/users/me", headers=bearer_headers(expired_token)).status_code == 401


def test_protected_route_rejects_token_signed_with_other_key(api_client, admin_headers):
    forged_token = jwt.encode(
        {"sub": "1", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        "attacker-secret-key-that-is-long-enough",
        algorithm=settings.jwt_algorithm,
    )

    assert api_client.get("/users/me", headers=bearer_headers(forged_token)).status_code == 401


def test_protected_route_rejects_token_for_missing_user(api_client):
    missing_user_token = create_access_token(9999)

    assert api_client.get("/users/me", headers=bearer_headers(missing_user_token)).status_code == 401


def test_admin_creates_user_in_own_organization(api_client, admin_headers):
    admin_user = api_client.get("/users/me", headers=admin_headers).json()

    create_response = api_client.post(
        "/users",
        headers=admin_headers,
        json={"name": "New Manager", "email": "new.manager@example.com", "password": DEFAULT_PASSWORD, "role": "manager"},
    )

    assert create_response.status_code == 201
    assert create_response.json()["org_id"] == admin_user["org_id"]
    assert create_response.json()["role"] == "manager"


def test_create_user_rejects_duplicate_email(api_client, admin_headers):
    duplicate_response = api_client.post(
        "/users",
        headers=admin_headers,
        json={"name": "Copy", "email": "admin@example.com", "password": DEFAULT_PASSWORD},
    )

    assert duplicate_response.status_code == 409


def test_manager_creates_employee(api_client, manager_headers):
    create_response = api_client.post(
        "/users",
        headers=manager_headers,
        json={"name": "New Employee", "email": "new.employee@example.com", "password": DEFAULT_PASSWORD},
    )

    assert create_response.status_code == 201
    assert create_response.json()["role"] == "employee"


def test_manager_cannot_create_manager(api_client, manager_headers):
    create_response = api_client.post(
        "/users",
        headers=manager_headers,
        json={"name": "Peer", "email": "peer@example.com", "password": DEFAULT_PASSWORD, "role": "manager"},
    )

    assert create_response.status_code == 403


def test_employee_cannot_create_user(api_client, employee_headers):
    create_response = api_client.post(
        "/users",
        headers=employee_headers,
        json={"name": "Friend", "email": "friend@example.com", "password": DEFAULT_PASSWORD},
    )

    assert create_response.status_code == 403


def test_signup_stores_email_lowercase(api_client):
    signup_response = api_client.post("/organizations/signup", json=signup_payload(admin_email="Owner@Example.COM"))

    current_user = api_client.get(
        "/users/me", headers=bearer_headers(signup_response.json()["access_token"])
    ).json()
    assert current_user["email"] == "owner@example.com"


def test_signup_rejects_email_differing_only_in_case(api_client):
    api_client.post("/organizations/signup", json=signup_payload(admin_email="owner@example.com"))

    duplicate_response = api_client.post("/organizations/signup", json=signup_payload(admin_email="Owner@Example.com"))

    assert duplicate_response.status_code == 409


def test_concurrent_signups_with_different_casing_create_one_account(database_engine):
    email_variants = ["owner@example.com", "Owner@example.com", "OWNER@example.com", "oWnEr@example.com"]
    start_barrier = threading.Barrier(len(email_variants), timeout=10)

    def sign_up_after_barrier(admin_email: str) -> int:
        with TestClient(app) as thread_client:
            start_barrier.wait()
            return thread_client.post(
                "/organizations/signup", json=signup_payload(admin_email=admin_email)
            ).status_code

    with ThreadPoolExecutor(max_workers=len(email_variants)) as thread_pool:
        status_codes = list(thread_pool.map(sign_up_after_barrier, email_variants))

    assert sorted(status_codes) == [201] + [409] * (len(email_variants) - 1)


def test_login_ignores_email_case_and_surrounding_whitespace(api_client, admin_headers):
    login_response = api_client.post(
        "/auth/login", data={"username": "  Admin@Example.COM ", "password": DEFAULT_PASSWORD}
    )

    assert login_response.status_code == 200


def test_create_user_stores_email_lowercase(api_client, admin_headers):
    create_response = api_client.post(
        "/users",
        headers=admin_headers,
        json={"name": "Mixed Case", "email": "Mixed.Case@Example.com", "password": DEFAULT_PASSWORD},
    )

    assert create_response.status_code == 201
    assert create_response.json()["email"] == "mixed.case@example.com"


def test_create_user_rejects_email_differing_only_in_case(api_client, admin_headers):
    duplicate_response = api_client.post(
        "/users",
        headers=admin_headers,
        json={"name": "Copy", "email": "ADMIN@example.com", "password": DEFAULT_PASSWORD},
    )

    assert duplicate_response.status_code == 409


def test_signup_does_not_report_other_integrity_errors_as_duplicate_email(api_client, caplog, rejected_user_name):
    payload_with_rejected_name = signup_payload() | {"admin_name": rejected_user_name}

    signup_response = api_client.post("/organizations/signup", json=payload_with_rejected_name)

    assert signup_response.status_code == 500
    assert signup_response.json()["detail"] == "Internal server error"
    assert "test_rejects_user_name" in logged_exception_text(caplog)


def test_create_user_does_not_report_other_integrity_errors_as_duplicate_email(
    api_client, caplog, admin_headers, rejected_user_name
):
    create_response = api_client.post(
        "/users",
        headers=admin_headers,
        json={"name": rejected_user_name, "email": "someone@example.com", "password": DEFAULT_PASSWORD},
    )

    assert create_response.status_code == 500
    assert create_response.json()["detail"] == "Internal server error"
    assert "test_rejects_user_name" in logged_exception_text(caplog)


def test_login_with_unknown_email_still_verifies_a_password(api_client, monkeypatch):
    verified_hashes = []
    original_verify_password = auth.verify_password

    def recording_verify_password(plain_password: str, password_hash: str) -> bool:
        verified_hashes.append(password_hash)
        return original_verify_password(plain_password, password_hash)

    monkeypatch.setattr(auth, "verify_password", recording_verify_password)

    login_response = api_client.post(
        "/auth/login", data={"username": "nobody@example.com", "password": DEFAULT_PASSWORD}
    )

    assert login_response.status_code == 401
    assert len(verified_hashes) == 1
    assert verified_hashes[0].startswith("$argon2")
