"""Exercise the additive upgrade on a populated, disposable 0079 database."""

import hashlib

import pytest
from sqlalchemy import text
from test_arm2_deletion import ok
from test_arm2_document_api import api as api
from test_arm2_document_file_api import accept, bundle, create, pdf, stage
from test_arm2_document_file_api import qa as qa
from test_arm2_reference_semantics_migration import config
from test_arm2_territories import add, add_districts

from alembic import command
from app.models import Inbox, Photo


@pytest.mark.parametrize("isolated_arm2_database_url", ["0079"], indirect=True)
def test_0080_preserves_existing_geography_measurement_and_history(qa):
    client, db, *_ = qa
    engine = db.get_bind()
    original = pdf("pre-0080")
    doc = create(qa)
    ok(accept(client, doc, 1, [stage(client, doc, original)]))
    accepted = bundle(client, doc)["revisions"][0]
    download = f"{doc}/revisions/{accepted['id']}/files/{accepted['files'][0]['id']}/download"
    add_districts(db, [14])
    territory = add(client, "TERR", "Синтетическая территория", district_ids=[14])
    add(client, "CELL", "Синтетическая клетка", territory_id=territory["id"])
    photo_bytes = b"synthetic-photo-content"
    inbox = Inbox(max_chat_id=123, message_id="0080-migration", payload={})
    db.add(inbox)
    db.flush()
    db.add(Photo(inbox_id=inbox.id, attachment_index=0, max_chat_id=123, chat_name="Тест",
                 max_message_id=inbox.message_id, district_id=14, sha256=hashlib.sha256(photo_bytes).hexdigest(),
                 original_filename="synthetic.jpg"))
    db.commit()

    queries = (
        "SELECT id, name, symbol, factor, group_id, version FROM arm2_units ORDER BY id",
        "SELECT id, name, base_unit_id, version FROM arm2_unit_groups ORDER BY id",
        "SELECT * FROM arm2_history_events ORDER BY event_id",
        "SELECT * FROM arm2_territories ORDER BY id",
        "SELECT * FROM arm2_cells ORDER BY id",
        "SELECT * FROM arm2_territory_district_periods ORDER BY id",
        "SELECT * FROM arm2_cell_territory_periods ORDER BY id",
        "SELECT id, name, active, ST_AsText(geometry) FROM districts ORDER BY id",
        "SELECT id, parent_id, current_revision_id FROM arm2_documents ORDER BY id",
        "SELECT id, document_id, sha256, storage_ref FROM arm2_document_files ORDER BY id",
        "SELECT * FROM photos ORDER BY id",
    )

    def snapshot(connection):
        return [connection.execute(text(query)).all() for query in queries]

    with engine.connect() as connection:
        before = snapshot(connection)
    assert len(before[0]) == len(before[1]) == 5
    assert all(before)
    command.upgrade(config(), "0080")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0080"
        assert connection.scalar(text("SELECT count(*) FROM arm2_units WHERE archive_state='ACTIVE'")) == 5
        assert snapshot(connection) == before
        assert connection.scalar(text("SELECT count(*) FROM arm2_contracts")) == 0
    command.upgrade(config(), "0081")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0081"
        assert snapshot(connection) == before
    restored = client.get(download)
    assert restored.status_code == 200 and restored.content == original
    command.downgrade(config(), "0079")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0079"
        assert snapshot(connection) == before
