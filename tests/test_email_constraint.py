import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.database import violated_constraint_name

REVISION_BEFORE_LOWERCASE_EMAILS = "bcb2995b47fe"


def insert_organization(connection) -> int:
    return connection.execute(
        text("INSERT INTO organizations (name, timezone) VALUES ('Raw Organization', 'UTC') RETURNING id")
    ).scalar_one()


def insert_user(connection, org_id: int, email: str) -> None:
    connection.execute(
        text(
            "INSERT INTO users (org_id, email, name, role, password_hash, hourly_rate_cents) "
            "VALUES (:org_id, :email, 'Raw User', 'employee', 'not-a-real-hash', 0)"
        ),
        {"org_id": org_id, "email": email},
    )


def test_database_rejects_mixed_case_email_written_without_normalization(database_engine):
    with pytest.raises(IntegrityError) as raised_error:
        with database_engine.begin() as connection:
            insert_user(connection, insert_organization(connection), "Mixed@Case.com")

    assert violated_constraint_name(raised_error.value) == "users_email_lowercase"


def test_migration_lowercases_existing_emails(database_engine, alembic_config):
    command.downgrade(alembic_config, REVISION_BEFORE_LOWERCASE_EMAILS)
    try:
        with database_engine.begin() as connection:
            insert_user(connection, insert_organization(connection), "Legacy.User@Example.com")

        command.upgrade(alembic_config, "head")

        with database_engine.connect() as connection:
            stored_emails = connection.execute(text("SELECT email FROM users")).scalars().all()
        assert stored_emails == ["legacy.user@example.com"]
    finally:
        command.upgrade(alembic_config, "head")


def test_migration_stops_when_emails_differ_only_by_case(database_engine, alembic_config):
    command.downgrade(alembic_config, REVISION_BEFORE_LOWERCASE_EMAILS)
    try:
        with database_engine.begin() as connection:
            org_id = insert_organization(connection)
            insert_user(connection, org_id, "twin@example.com")
            insert_user(connection, org_id, "Twin@example.com")

        with pytest.raises(RuntimeError, match="twin@example.com"):
            command.upgrade(alembic_config, "head")

        with database_engine.connect() as connection:
            stored_emails = connection.execute(text("SELECT email FROM users ORDER BY id")).scalars().all()
        assert stored_emails == ["twin@example.com", "Twin@example.com"]
    finally:
        with database_engine.begin() as connection:
            connection.execute(text("TRUNCATE users, organizations RESTART IDENTITY CASCADE"))
        command.upgrade(alembic_config, "head")
