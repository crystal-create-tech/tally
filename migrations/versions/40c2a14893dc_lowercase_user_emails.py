"""lowercase user emails

Revision ID: 40c2a14893dc
Revises: bcb2995b47fe
Create Date: 2026-11-29 14:49:53.002786

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '40c2a14893dc'
down_revision: Union[str, Sequence[str], None] = 'bcb2995b47fe'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


EMAIL_LOWERCASE_CONSTRAINT = "users_email_lowercase"


def upgrade() -> None:
    """Upgrade schema."""
    emails_differing_only_by_case = op.get_bind().execute(
        sa.text(
            "SELECT lower(email) AS normalized_email, array_agg(email ORDER BY id) AS stored_emails "
            "FROM users GROUP BY lower(email) HAVING count(*) > 1 ORDER BY normalized_email"
        )
    ).all()
    if emails_differing_only_by_case:
        conflict_details = "; ".join(
            f"{conflict.normalized_email} is stored as {', '.join(conflict.stored_emails)}"
            for conflict in emails_differing_only_by_case
        )
        raise RuntimeError(
            f"Cannot lowercase user emails because some accounts differ only by case. "
            f"Merge or rename them first: {conflict_details}"
        )
    op.execute("UPDATE users SET email = lower(email) WHERE email <> lower(email)")
    op.create_check_constraint(EMAIL_LOWERCASE_CONSTRAINT, "users", "email = lower(email)")


def downgrade() -> None:
    """Downgrade schema. Original email casing is not restored."""
    op.drop_constraint(EMAIL_LOWERCASE_CONSTRAINT, "users", type_="check")
