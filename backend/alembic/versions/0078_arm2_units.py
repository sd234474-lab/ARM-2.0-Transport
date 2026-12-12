"""Install the ARM2 measurement directory and its initial bases."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, insert

from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

GROUPS = "arm2_unit_groups"
UNITS = "arm2_units"
HISTORY = "arm2_history_events"
KINDS = ("TYPE", "VEH", "CP", "ORG", "CPREP", "ORGREP", "DOC-KIND", "DOCUMENT", "APPROVAL", "APPROVAL-ITEM")
UNIT_KINDS = ("UNIT-GRP", "UNIT")
SEEDS = (
    ("Площадь", "Квадратный метр", "м²"),
    ("Объём", "Кубический метр", "м³"),
    ("Количество", "Штука", "шт."),
    ("Длина", "Метр", "м"),
    ("Масса", "Килограмм", "кг"),
)
ACTOR = "migration-0078"


def _history_constraints(kinds):
    for suffix in ("type", "id"):
        op.drop_constraint(f"ck_arm2_history_object_{suffix}", HISTORY, type_="check")
    op.create_check_constraint("ck_arm2_history_object_type", HISTORY, f"object_type IN {kinds!r}")
    op.create_check_constraint(
        "ck_arm2_history_object_id", HISTORY,
        " OR ".join(f"(object_type = '{kind}' AND object_id ~ '^{kind}-[0-9]{{6,}}$')" for kind in kinds),
    )


def _initial_rows():
    for number, (group, unit, symbol) in enumerate(SEEDS, start=1):
        group_id = f"UNIT-GRP-{number:06d}"
        unit_id = f"UNIT-{number:06d}"
        yield (
            {"id": group_id, "name": group, "base_unit_id": unit_id, "version": 1},
            {"id": unit_id, "name": unit, "symbol": symbol, "group_id": group_id, "factor": 1, "version": 1},
        )


def _seed_event(kind, values, target_kind, field):
    return {
        "object_type": kind, "object_id": values["id"], "operation": "CREATED",
        "actor_kind": "SYSTEM", "actor_id": ACTOR, "source": "arm2-migration",
        "correlation_id": ACTOR, "version_before": None, "version_after": 1,
        "changes": {name: {"before": None, "after": str(value) if name == "factor" else value}
                    for name, value in values.items() if name != "id"},
        "related_objects": [{"object_type": target_kind, "object_id": values[field], "relation": field}],
    }


def seed_directory(db):
    group_table = sa.table(GROUPS, *map(sa.column, ("id", "name", "base_unit_id", "version")))
    unit_table = sa.table(UNITS, *map(sa.column, ("id", "name", "symbol", "group_id", "factor", "version")))
    event_query = sa.text("""
        INSERT INTO arm2_history_events
            (object_type, object_id, operation, actor_kind, actor_id, source, correlation_id,
             version_before, version_after, changes, related_objects)
        VALUES (:object_type, :object_id, :operation, :actor_kind, :actor_id, :source, :correlation_id,
                :version_before, :version_after, :changes, :related_objects)
    """).bindparams(sa.bindparam("changes", type_=JSONB), sa.bindparam("related_objects", type_=JSONB))
    for group, unit in _initial_rows():
        for table, row, kind, target, field in (
            (group_table, group, "UNIT-GRP", "UNIT", "base_unit_id"),
            (unit_table, unit, "UNIT", "UNIT-GRP", "group_id"),
        ):
            # A retired seed still has a permanent identity in HIST.
            if db.scalar(sa.text(
                "SELECT EXISTS (SELECT 1 FROM arm2_history_events WHERE object_type=:kind AND object_id=:id)"
            ), {"kind": kind, "id": row["id"]}):
                continue
            if db.scalar(insert(table).values(**row).on_conflict_do_nothing(index_elements=["id"]).returning(table.c.id)):
                db.execute(event_query, _seed_event(kind, row, target, field))

def upgrade():
    first_free = len(SEEDS) + 1
    op.execute(f"CREATE SEQUENCE arm2_unit_group_id_seq AS bigint START WITH {first_free}")
    op.execute(f"CREATE SEQUENCE arm2_unit_id_seq AS bigint START WITH {first_free}")
    op.create_table(
        GROUPS,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("base_unit_id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("id ~ '^UNIT-GRP-[0-9]{6,}$' AND version > 0", name="ck_arm2_unit_group_identity"),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_arm2_unit_group_name"),
    )
    op.create_table(
        UNITS,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("group_id", sa.String(), nullable=False),
        sa.Column("factor", sa.Numeric(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(("group_id",), (f"{GROUPS}.id",), name="fk_arm2_unit_group", ondelete="RESTRICT"),
        sa.UniqueConstraint("id", "group_id", name="uq_arm2_unit_id_group"),
        sa.CheckConstraint("id ~ '^UNIT-[0-9]{6,}$' AND version > 0", name="ck_arm2_unit_identity"),
        sa.CheckConstraint("btrim(name) <> '' AND btrim(symbol) <> ''", name="ck_arm2_unit_name_symbol"),
        sa.CheckConstraint("factor > 0 AND factor < 'Infinity'::numeric", name="ck_arm2_unit_factor"),
    )
    op.create_index("ix_arm2_units_group_id", UNITS, ["group_id"])
    op.create_foreign_key(
        "fk_arm2_unit_group_base", GROUPS, UNITS, ["base_unit_id", "id"], ["id", "group_id"],
        deferrable=True, initially="DEFERRED",
    )
    op.execute("""
        CREATE FUNCTION arm2_guard_unit_group_identity() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.id <> OLD.id OR NEW.base_unit_id <> OLD.base_unit_id THEN
                RAISE EXCEPTION 'The group ID and base unit are immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER arm2_guard_unit_group_identity
        BEFORE UPDATE OF id, base_unit_id ON arm2_unit_groups
        FOR EACH ROW EXECUTE FUNCTION arm2_guard_unit_group_identity()
    """)
    op.execute("""
        CREATE FUNCTION arm2_guard_unit_identity() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND (NEW.id <> OLD.id OR NEW.group_id <> OLD.group_id) THEN
                RAISE EXCEPTION 'The unit ID and group are immutable' USING ERRCODE = '23514';
            END IF;
            IF NEW.factor <> 1 AND EXISTS (
                SELECT 1 FROM arm2_unit_groups g WHERE g.id = NEW.group_id AND g.base_unit_id = NEW.id
            ) THEN
                RAISE EXCEPTION 'The base unit factor must be 1' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER arm2_guard_unit_identity
        BEFORE INSERT OR UPDATE OF id, group_id, factor ON arm2_units
        FOR EACH ROW EXECUTE FUNCTION arm2_guard_unit_identity()
    """)
    _history_constraints(KINDS + UNIT_KINDS)
    seed_directory(op.get_bind())


def downgrade():
    db = op.get_bind()
    op.execute(f"LOCK TABLE {GROUPS}, {UNITS}, {HISTORY}, arm2_deletion_marks IN SHARE ROW EXCLUSIVE MODE")
    rows = list(_initial_rows())
    group_rows = db.execute(sa.text(f"SELECT id, name, base_unit_id, version FROM {GROUPS} ORDER BY id"))
    unit_rows = db.execute(sa.text(f"SELECT id, name, symbol, group_id, factor, version FROM {UNITS} ORDER BY id"))
    # Only a pristine, reproducible seed installation can be reversed.
    expected_events = {}
    for group, unit in rows:
        expected_events[("UNIT-GRP", group["id"])] = _seed_event("UNIT-GRP", group, "UNIT", "base_unit_id")
        expected_events[("UNIT", unit["id"])] = _seed_event("UNIT", unit, "UNIT-GRP", "group_id")
    events = db.execute(sa.text("""
        SELECT object_type, object_id, operation, actor_kind, actor_id, source, correlation_id,
               version_before, version_after, changes, related_objects
        FROM arm2_history_events WHERE object_type IN ('UNIT', 'UNIT-GRP') ORDER BY event_id
    """)).mappings().all()
    if ([dict(row) for row in group_rows.mappings()] != [group for group, _ in rows]
            or [dict(row) for row in unit_rows.mappings()] != [unit for _, unit in rows]
            or len(events) != len(expected_events)
            or any(dict(event) != expected_events.get((event["object_type"], event["object_id"])) for event in events)
            or db.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM arm2_deletion_marks WHERE object_type IN ('UNIT', 'UNIT-GRP'))"))):
        raise RuntimeError("0078 downgrade refused: measurement directory records or history have changed")
    op.execute("DELETE FROM arm2_history_events WHERE object_type IN ('UNIT', 'UNIT-GRP')")
    _history_constraints(KINDS)
    op.drop_constraint("fk_arm2_unit_group_base", GROUPS, type_="foreignkey")
    op.drop_table(UNITS)
    op.drop_table(GROUPS)
    op.execute("DROP FUNCTION arm2_guard_unit_identity()")
    op.execute("DROP FUNCTION arm2_guard_unit_group_identity()")
    op.execute("DROP SEQUENCE arm2_unit_id_seq")
    op.execute("DROP SEQUENCE arm2_unit_group_id_seq")
