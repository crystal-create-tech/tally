import os

os.environ["DATABASE_URL"] = "postgresql+psycopg://unused:unused@localhost:1/unused"
os.environ["JWT_SECRET_KEY"] = "test-jwt-secret-key-at-least-32-bytes-long"

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer

from app.config import settings
from app.database import Base, SessionLocal, build_engine
from app.logging_config import JsonFormatter
from app.main import app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PASSWORD = "test-password-123"


@pytest.fixture(scope="session")
def postgres_url():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as postgres_container:
        yield postgres_container.get_connection_url()


@pytest.fixture(scope="session")
def alembic_config(postgres_url):
    settings.database_url = postgres_url
    return Config(str(PROJECT_ROOT / "alembic.ini"))


@pytest.fixture(scope="session")
def database_engine(postgres_url, alembic_config):
    command.upgrade(alembic_config, "head")
    test_engine = build_engine(postgres_url)
    SessionLocal.configure(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture(autouse=True)
def clean_database(database_engine):
    yield
    table_names = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with database_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {table_names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def rejected_user_name(database_engine):
    rejected_name = "Rejected By Test Constraint"
    with database_engine.begin() as connection:
        connection.execute(
            text(f"ALTER TABLE users ADD CONSTRAINT test_rejects_user_name CHECK (name <> '{rejected_name}')")
        )
    yield rejected_name
    with database_engine.begin() as connection:
        connection.execute(text("ALTER TABLE users DROP CONSTRAINT test_rejects_user_name"))


def logged_exception_text(caplog) -> str:
    return "\n".join(
        JsonFormatter().formatException(record.exc_info) for record in caplog.records if record.exc_info
    )


@pytest.fixture
def db_session(database_engine):
    test_session = SessionLocal()
    yield test_session
    test_session.close()


@pytest.fixture
def api_client(database_engine):
    with TestClient(app) as test_client:
        yield test_client


def bearer_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


@pytest.fixture
def admin_headers(api_client):
    signup_response = api_client.post(
        "/organizations/signup",
        json={
            "organization_name": "Test Organization",
            "admin_name": "Test Admin",
            "admin_email": "admin@example.com",
            "admin_password": DEFAULT_PASSWORD,
        },
    )
    assert signup_response.status_code == 201
    return bearer_headers(signup_response.json()["access_token"])


@pytest.fixture
def create_user_headers(api_client, admin_headers):
    def create_user_and_log_in(role: str, email: str) -> dict[str, str]:
        create_response = api_client.post(
            "/users",
            headers=admin_headers,
            json={"name": f"Test {role}", "email": email, "password": DEFAULT_PASSWORD, "role": role},
        )
        assert create_response.status_code == 201
        login_response = api_client.post(
            "/auth/login",
            data={"username": email, "password": DEFAULT_PASSWORD},
        )
        assert login_response.status_code == 200
        return bearer_headers(login_response.json()["access_token"])

    return create_user_and_log_in


@pytest.fixture
def manager_headers(create_user_headers):
    return create_user_headers("manager", "manager@example.com")


@pytest.fixture
def employee_headers(create_user_headers):
    return create_user_headers("employee", "employee@example.com")
