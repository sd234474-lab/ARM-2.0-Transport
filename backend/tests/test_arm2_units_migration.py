"""Migration 0078 on a populated 0077 schema and deterministic bootstrap."""

import pytest
from alembic.script import ScriptDirectory
from arm2_migration_history import assert_history_extension
from sqlalchemy import text
from test_arm2_calibration_approval import letter, prepare
from test_arm2_deletion import execute, mark, ok, preview
from test_arm2_document_api import api as api
from test_arm2_document_file_api import accept, bundle, create, pdf, stage
from test_arm2_document_file_api import qa as qa
from test_arm2_reference_semantics_migration import config, guards, inventory, snapshot

from alembic import command

# Normative 0078 data. Keep independent of the migration's seed constants.
INITIAL_UNITS = (
    ("Площадь", "Квадратный метр", "м²"),
    ("Объём", "Кубический метр", "м³"),
    ("Количество", "Штука", "шт."),
    ("Длина", "Метр", "м"),
    ("Масса", "Килограмм", "кг"),
)


def initial_event(kind, object_id, values, target_kind, field):
    return {
        "object_type": kind, "object_id": object_id, "operation": "CREATED",
        "actor_kind": "SYSTEM", "actor_id": "migration-0078", "source": "arm2-migration",
        "correlation_id": "migration-0078", "version_before": None, "version_after": 1,
        "changes": {name: {"before": None, "after": value} for name, value in values.items()},
        "related_objects": [{"object_type": target_kind, "object_id": values[field], "relation": field}],
    }


def assert_initial_directory(db, before_history, after_history):
    groups, units, events = [], [], []
    for index, (group_name, unit_name, symbol) in enumerate(INITIAL_UNITS, start=1):
        group_id, unit_id = f"UNIT-GRP-{index:06d}", f"UNIT-{index:06d}"
        groups.append((group_id, group_name, unit_id, 1))
        units.append((unit_id, unit_name, symbol, group_id, 1, 1))
        events.extend((
            initial_event("UNIT-GRP", group_id, {
                "name": group_name, "base_unit_id": unit_id, "version": 1,
            }, "UNIT", "base_unit_id"),
            initial_event("UNIT", unit_id, {
                "name": unit_name, "symbol": symbol, "group_id": group_id, "factor": "1", "version": 1,
            }, "UNIT-GRP", "group_id"),
        ))

    assert db.execute(text("SELECT id, name, base_unit_id, version FROM arm2_unit_groups ORDER BY id")).all() == groups
    assert db.execute(text("SELECT id, name, symbol, group_id, factor, version FROM arm2_units ORDER BY id")).all() == units
    assert_history_extension(before_history, after_history, events)


@pytest.mark.parametrize("isolated_arm2_database_url", ["0077"], indirect=True)
def test_0077_to_0078_preserves_populated_schema_and_originals(qa):
    client, db, *_ = qa
    database = db.get_bind()
    original = pdf("pre-0078 original")
    url = create(qa, "cp")
    ok(accept(client, url, 1, [stage(client, url, original)]))
    revision = bundle(client, url)["revisions"][0]
    file_url = url + f"/revisions/{revision['id']}/files/{revision['files'][0]['id']}/download"
    _, response = letter(client, prepare(qa), layout={"number": "M-78", "date": "2026-12-01"})
    request_id = ok(response, 201)["request_id"]
    request = ok(client.get(f"/api/arm2/approvals/{request_id}"))
    package_url = f"/api/arm2/approvals/{request_id}/files/{request['package_file_id']}/download"
    package = client.get(package_url)
    assert package.status_code == 200 and package.content.startswith(b"PK")
    db.rollback()
    before = snapshot(database)
    foreign_keys, old_triggers = inventory(database), guards(database)

    command.upgrade(config(), "0078")
    after = snapshot(database)
    assert_initial_directory(db, before.pop("arm2_history_events"), after.pop("arm2_history_events"))
    assert after == before
    assert {key: value for key, value in inventory(database).items() if not key[0].startswith("arm2_unit")} == foreign_keys
    assert [row for row in guards(database) if not row[0].startswith("arm2_unit")] == old_triggers
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0078"
    db.rollback()
    assert ok(client.get(f"/api/arm2/approvals/{request_id}")) == request
    assert client.get(package_url).content == package.content
    restored = client.get(file_url)
    assert restored.status_code == 200 and restored.content == original
    command.upgrade(config(), "head")
    assert len(ok(client.get("/api/arm2/unit-groups"))) == 5


def test_seed_rerun_preserves_user_edits_and_sequence_and_blocks_loss(qa):
    client, db, *_ = qa
    group = "/api/arm2/unit-groups/UNIT-GRP-000001"
    saved = ok(client.put(group, json={"name": "Площадь пользователя", "expected_version": 1}))
    history_url = "/api/arm2/history/UNIT-GRP/UNIT-GRP-000001"
    history = ok(client.get(history_url))
    migration = ScriptDirectory.from_config(config()).get_revision("0078").module
    database = db.get_bind()
    retired = (("UNIT-GRP", "UNIT-GRP-000005"), ("UNIT", "UNIT-000005"))
    for item in retired:
        mark(client, *item)
    checked = preview(client, *retired)
    assert not checked["can_execute"]
    assert execute(client, checked["id"]).status_code == 409
    fifth = "/api/arm2/unit-groups/UNIT-GRP-000005"
    fifth_record = ok(client.get(fifth))
    ok(client.put(fifth, json={"name": fifth_record["name"], "expected_version": fifth_record["version"],
                               "archive_state": "ARCHIVED"}))
    with database.begin() as connection:
        connection.execute(text("SELECT nextval('arm2_unit_id_seq')"))
        migration.seed_directory(connection)
    assert ok(client.get(group))["name"] == saved["name"]
    assert ok(client.get(history_url)) == history
    assert len(ok(client.get("/api/arm2/unit-groups"))) == 4
    assert ok(client.get(fifth))["archive_state"] == "ARCHIVED"
    assert ok(client.get("/api/arm2/units/UNIT-000005"))["group_archive_state"] == "ARCHIVED"
    inserted = ok(client.post(group + "/units", json={"name": "Гектар", "symbol": "га", "factor": "10000"}), 201)
    assert inserted["id"] == "UNIT-000007"
    db.rollback()
    with pytest.raises(RuntimeError, match="measurement archive history exists"):
        command.downgrade(config(), "0079")
    assert ok(client.get(group))["version"] == 2
    assert ok(client.get("/api/arm2/units/" + inserted["id"])) == inserted
