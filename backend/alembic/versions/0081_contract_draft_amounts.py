"""Separate missing documentary amounts from a calculated zero."""

import sqlalchemy as sa

from alembic import op

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None


def upgrade():
    for field in ("volume", "amount"):
        op.alter_column("arm2_contract_rc_terms", field, nullable=True)
    op.execute("""
        CREATE FUNCTION arm2_guard_rc_approval() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.state <> 'DRAFT' AND EXISTS (
                SELECT FROM arm2_contract_rc_terms WHERE revision_id=NEW.id AND (volume IS NULL OR amount IS NULL)
            ) THEN RAISE EXCEPTION 'Missing contractual values' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("CREATE TRIGGER arm2_rc_approval BEFORE UPDATE OF state ON arm2_contract_revisions "
               "FOR EACH ROW EXECUTE FUNCTION arm2_guard_rc_approval()")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM arm2_contract_rc_terms "
                                   "WHERE volume IS NULL OR amount IS NULL)")):
        raise RuntimeError("Нельзя потерять незавершённые условия РЦ")
    op.execute("DROP TRIGGER arm2_rc_approval ON arm2_contract_revisions")
    op.execute("DROP FUNCTION arm2_guard_rc_approval()")
    for field in ("volume", "amount"):
        op.alter_column("arm2_contract_rc_terms", field, nullable=False)
