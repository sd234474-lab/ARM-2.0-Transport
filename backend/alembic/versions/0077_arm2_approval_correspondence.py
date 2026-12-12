"""Persist outgoing and incoming correspondence references for ARM2 approvals."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = depends_on = None

TABLE = "arm2_approval_requests"
CONSTRAINT = "ck_arm2_approval_correspondence"


def upgrade():
    for column in ("letter_reference", "response_references"):
        op.add_column(
            TABLE, sa.Column(column, postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"))
        )
    op.create_check_constraint(
        CONSTRAINT, TABLE,
        "jsonb_typeof(letter_reference) = 'object' AND jsonb_typeof(response_references) = 'object'",
    )


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM arm2_approval_requests "
        "WHERE letter_reference <> '{}'::jsonb OR response_references <> '{}'::jsonb)"
    )):
        raise RuntimeError("Approval correspondence exists. Reverting would discard registered references.")
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.drop_column(TABLE, "response_references")
    op.drop_column(TABLE, "letter_reference")
