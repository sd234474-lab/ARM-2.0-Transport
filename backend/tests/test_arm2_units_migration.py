"""Migration 0078 on a populated 0077 schema and deterministic bootstrap."""

import json

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import text
from test_arm2_calibration_approval import letter, prepare
from test_arm2_deletion import execute, mark, ok, preview
from test_arm2_document_api import api as api
from test_arm2_document_file_api import accept, bundle, create, pdf, stage
from test_arm2_document_file_api import qa as qa
from test_arm2_reference_semantics_migration import config, guards, inventory, snapshot

from alembic import command


@pytest.mark.parametrize("isolated_arm2_database_url", ["0077"], indirect=True)
def test_0077_to_0078_preserves_populated_schema_and_originals(qa, migration_head):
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
    seed_types = {"UNIT", "UNIT-GRP"}
    prior_history = [row for row in after["arm2_history_events"] if json.loads(row)["object_type"] not in seed_types]
    assert len(after["arm2_history_events"]) == len(prior_history) + 10
    assert {**after, "arm2_history_events": prior_history} == before
    assert {key: value for key, value in inventory(database).items() if not key[0].startswith("arm2_unit")} == foreign_keys
    assert [row for row in guards(database) if not row[0].startswith("arm2_unit")] == old_triggers
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0078"
    db.rollback()
    assert ok(client.get(f"/api/arm2/approvals/{request_id}")) == request
    assert client.get(package_url).content == package.content
    restored = client.get(file_url)
    assert restored.status_code == 200 and restored.content == original
    assert len(ok(client.get("/api/arm2/unit-groups"))) == 5

    command.upgrade(config(), "head")
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == migration_head
    db.rollback()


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
    assert checked["can_execute"]
    ok(execute(client, checked["id"]))
    with database.begin() as connection:
        connection.execute(text("SELECT nextval('arm2_unit_id_seq')"))
        migration.seed_directory(connection)
    assert ok(client.get(group))["name"] == saved["name"]
    assert ok(client.get(history_url)) == history
    assert len(ok(client.get("/api/arm2/unit-groups"))) == 4
    assert client.get("/api/arm2/unit-groups/UNIT-GRP-000005").status_code == 404
    assert client.get("/api/arm2/units/UNIT-000005").status_code == 404
    inserted = ok(client.post(group + "/units", json={"name": "Гектар", "symbol": "га", "factor": "10000"}), 201)
    assert inserted["id"] == "UNIT-000007"
    with pytest.raises(RuntimeError, match="measurement directory records or history have changed"):
        command.downgrade(config(), "0077")
    assert ok(client.get(group))["version"] == 2
    assert ok(client.get("/api/arm2/units/" + inserted["id"])) == inserted
