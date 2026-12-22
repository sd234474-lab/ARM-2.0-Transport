"""Add the ARM2 territory and cell directory with temporal relations."""

import sqlalchemy as sa

from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None

HISTORY = "arm2_history_events"
KINDS = ("TYPE", "VEH", "CP", "ORG", "CPREP", "ORGREP", "DOC-KIND", "DOCUMENT",
         "APPROVAL", "APPROVAL-ITEM", "UNIT", "UNIT-GRP")
TERR = "arm2_territories"
CELL = "arm2_cells"
CELL_TERR = "arm2_cell_territory_periods"
TERR_DISTRICT = "arm2_territory_district_periods"
CELL_WIALON = "arm2_cell_wialon_periods"


def _history(kinds):
    for suffix in ("type", "id"):
        op.drop_constraint(f"ck_arm2_history_object_{suffix}", HISTORY, type_="check")
    op.create_check_constraint("ck_arm2_history_object_type", HISTORY, f"object_type IN {kinds!r}")
    op.create_check_constraint(
        "ck_arm2_history_object_id", HISTORY,
        " OR ".join(f"(object_type = '{kind}' AND object_id ~ '^{kind}-[0-9]{{6,}}$')" for kind in kinds),
    )


def _dates():
    return sa.Column("valid_from", sa.Date(), nullable=False), sa.Column("valid_to", sa.Date())


def _period_check(name):
    return sa.CheckConstraint("valid_to IS NULL OR valid_from < valid_to", name=f"ck_arm2_{name}_period")


def _catalog(table, kind, *extra):
    op.create_table(
        table, sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False), sa.Column("description", sa.String()),
        sa.Column("source_id", sa.String(), unique=True), sa.Column("display_order", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(), nullable=False), sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), *_dates(),
        sa.CheckConstraint(f"id ~ '^{kind}-[0-9]{{6,}}$' AND version > 0", name=f"ck_arm2_{kind.lower()}_identity"),
        sa.CheckConstraint("btrim(name) <> '' AND state IN ('ACTIVE', 'ARCHIVED')",
                           name=f"ck_arm2_{kind.lower()}_attributes"),
        _period_check(kind.lower()), *extra,
    )


def _fk(name, target, type_=sa.String):
    return sa.Column(name, type_(), sa.ForeignKey(f"{target}.id"), nullable=False, index=True)


def _relation(table, name, columns, unique, *extra):
    op.create_table(
        table, sa.Column("id", sa.BigInteger(), primary_key=True), *_dates(), *columns,
        sa.UniqueConstraint(*unique, "valid_from"), _period_check(name), *extra,
    )


def upgrade():
    op.execute("CREATE SEQUENCE arm2_terr_id_seq AS bigint")
    op.execute("CREATE SEQUENCE arm2_cell_id_seq AS bigint")
    _catalog(TERR, "TERR")
    _catalog(CELL, "CELL", sa.Column("address_description", sa.String()))
    _relation(CELL_TERR, "cell_territory", (_fk("cell_id", CELL), _fk("territory_id", TERR)), ("cell_id",))
    _relation(TERR_DISTRICT, "territory_district", (_fk("territory_id", TERR), _fk("district_id", "districts", sa.Integer)),
              ("territory_id", "district_id"))
    _relation(CELL_WIALON, "cell_wialon",
              (_fk("cell_id", CELL), sa.Column("resource_id", sa.BigInteger(), nullable=False),
               sa.Column("zone_id", sa.BigInteger(), nullable=False)), ("cell_id",),
              sa.CheckConstraint("resource_id > 0 AND zone_id > 0", name="ck_arm2_cell_wialon_identity"))
    _history(KINDS + ("TERR", "CELL"))


def downgrade():
    op.execute(f"LOCK TABLE {TERR}, {CELL}, {HISTORY} IN SHARE ROW EXCLUSIVE MODE")
    connection = op.get_bind()
    if connection.scalar(sa.text(f"""
        SELECT EXISTS (SELECT FROM {TERR}) OR EXISTS (SELECT FROM {CELL})
            OR EXISTS (SELECT FROM {HISTORY} WHERE object_type IN ('TERR', 'CELL'))
            OR EXISTS (SELECT FROM arm2_deletion_marks WHERE object_type IN ('TERR', 'CELL'))
    """)):
        raise RuntimeError("0079 downgrade refused: territory data or history exists")
    for table in (CELL_WIALON, TERR_DISTRICT, CELL_TERR, CELL, TERR):
        op.drop_table(table)
    _history(KINDS)
    op.execute("DROP SEQUENCE arm2_cell_id_seq")
    op.execute("DROP SEQUENCE arm2_terr_id_seq")
