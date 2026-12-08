"""Verify reference and correspondence migrations against populated historical schemas."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import MetaData, Table, inspect, text
from test_arm2_bulk import accept as import_row
from test_arm2_bulk import upload
from test_arm2_calibration_approval import prepare
from test_arm2_deletion import execute, mark, ok, preview
from test_arm2_document_api import api as api
from test_arm2_document_file_api import accept, bundle, create, pdf, stage
from test_arm2_document_file_api import qa as qa
from test_arm2_questionnaire_workflow import apply as apply_questionnaire
from test_arm2_questionnaire_workflow import choose as choose_questionnaire
from test_arm2_questionnaire_workflow import doc_kind, transport
from test_arm2_questionnaire_workflow import upload as upload_questionnaire
from test_arm2_questionnaire_workflow import workbook as questionnaire_workbook

from alembic import command
from app.arm2 import document_file_storage as files
from app.arm2.approval_letter import render_letter, render_package
from app.arm2.approval_models import ApprovalDecision
from app.arm2.approval_store import letter_rows, publish_files, selected_snapshots
from app.arm2.deletion_models import DeletionBatch, DeletionMark
from app.arm2.deletion_service import public_object
from app.arm2.history_store import append_history_event
from app.arm2.ids import next_id
from app.arm2.vehicle_type_models import VehicleType
from app.config import settings

TARGETS = {
    ("arm2_bulk_receipts", ("vehicle_id",), "arm2_vehicles"),
    ("arm2_questionnaire_exports", ("cp_id",), "arm2_counterparties"),
    ("arm2_document_revision_contexts", ("_cp",), "arm2_counterparties"),
    ("arm2_document_revision_contexts", ("_org",), "arm2_organizations"),
    ("arm2_document_revision_contexts", ("_veh",), "arm2_vehicles"),
}
TABLES = (
    "arm2_bulk_receipts", "arm2_questionnaire_exports", "arm2_questionnaire_receipts",
    "arm2_document_revisions", "arm2_document_revision_files", "arm2_document_revision_contexts",
    "arm2_document_files", "arm2_document_file_acceptances", "arm2_history_events",
    "arm2_approval_attempts", "arm2_deletion_batches", "arm2_vehicles", "arm2_counterparties",
    "arm2_approval_requests", "arm2_approval_decisions", "arm2_questionnaire_drafts", "arm2_questionnaire_uploads",
)


def config():
    return Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))


def inventory(engine):
    return {
        (table, tuple(fk["constrained_columns"]), fk["referred_table"]): (
            fk["name"], tuple(fk["referred_columns"]), dict(fk["options"]),
        )
        for (_, table), keys in inspect(engine).get_multi_foreign_keys(schema="public").items() for fk in keys
    }


def snapshot(engine, *, without_correspondence=False):
    with engine.connect() as db:
        result = {}
        for table in TABLES:
            row = "to_jsonb(t)"
            if without_correspondence and table == "arm2_approval_requests":
                row += " - 'letter_reference' - 'response_references'"
            result[table] = db.exec_driver_sql(f"SELECT ({row})::text FROM {table} t ORDER BY 1").scalars().all()
        return result


def guards(engine):
    with engine.connect() as db:
        return db.execute(text("""
            SELECT tgrelid::regclass::text, tgname, tgenabled, pg_get_triggerdef(oid)
            FROM pg_trigger WHERE NOT tgisinternal AND tgrelid::regclass::text LIKE 'arm2_%'
            ORDER BY 1, 2
        """)).all()


def seed_legacy_letter(qa, tmp_path):
    """Populate 0075/0076 with real evidence using the request columns available then."""
    c, db, user, *_ = qa
    vehicles = prepare(qa)
    selection = [
        {"vehicle_id": row[0], "vehicle_version": ok(c.get("/api/arm2/vehicles/" + row[0]))["version"]}
        for row in vehicles
    ]
    snapshots, originals = selected_snapshots(db, user, selection)
    numbers = ("K-001", "K-002")
    request_id = next_id(db, "APPROVAL")
    namespace = str(uuid4())
    letter_path = tmp_path / "legacy-letter.pdf"
    package_path = tmp_path / "legacy-package.zip"
    render_letter(letter_path, numbers, letter_rows(db, user, snapshots), attachment_count=len(originals))
    letter = files.prepare_original(
        letter_path, file_id=next_id(db, "FILE"), namespace=namespace,
        name="Legacy letter", original_upload_name=letter_path.name,
    )
    render_package(package_path, letter_path, letter["stored_name"], snapshots, originals)
    package = files.prepare_original(
        package_path, file_id=next_id(db, "FILE"), namespace=namespace,
        name="Legacy package", original_upload_name=package_path.name, generated_bundle=True,
    )
    for original in (letter, package):
        files.ensure_original(original)

    requests = Table("arm2_approval_requests", MetaData(), autoload_with=db.connection(), resolve_fks=False)
    assert {"letter_reference", "response_references"}.isdisjoint(requests.c.keys())
    db.execute(requests.insert().values(
        id=request_id, name="Legacy approval", contract_number_1=numbers[0], contract_number_2=numbers[1],
        vehicles_snapshot=snapshots, letter_file_id=letter["id"], package_file_id=package["id"],
        response_file_ids=[], created_at=datetime.now(UTC), author_id=user.id, version=1,
    ))
    publish_files(db, request_id, (letter, package))
    for vehicle in snapshots:
        db.add(ApprovalDecision(
            id=next_id(db, "APPROVAL-ITEM"), request_id=request_id, vehicle_id=vehicle["vehicle_id"],
            plate_number=vehicle["plate_number"], volume_m3=vehicle["volume_m3"], state="PENDING", version=1,
        ))
    db.commit()
    return request_id, ((letter["id"], letter_path), (package["id"], package_path))


def seed_legacy_deletion_of_marked_type(db, user, type_id):
    """Populate the executed audit and HIST on 0075, where current DEL cannot run preflight."""
    record = db.get(VehicleType, type_id)
    mark_row = db.get(DeletionMark, ("TYPE", type_id))
    entry = public_object("TYPE", record, mark_row)
    batch_id = str(uuid4())
    db.add(DeletionBatch(
        id=batch_id, actor_id=user.id, snapshot={"objects": {type_id: entry}, "dependencies": []},
        executed_at=datetime.now(UTC), execution_tx=db.scalar(text("SELECT txid_current()::text")),
        artifacts={},
    ))
    append_history_event(
        db, object_type="TYPE", object_id=type_id, operation="DELETED",
        actor_kind="HUMAN", actor_id=str(user.id), source="arm2-api-deletion", correlation_id=batch_id,
        version_before=record.version, changes={"version": {"before": record.version, "after": None}},
    )
    db.delete(mark_row)
    db.delete(record)
    db.commit()


@pytest.mark.parametrize("isolated_arm2_database_url", ["0075"], indirect=True)
def test_empty_upgrade_downgrade_restores_catalog_and_original_guards(isolated_arm2_database_url, monkeypatch):
    from sqlalchemy import create_engine

    monkeypatch.setenv("DATABASE_URL", isolated_arm2_database_url)
    settings.cache_clear()
    database = create_engine(isolated_arm2_database_url)
    try:
        fks, existing_guards = inventory(database), guards(database)
        command.upgrade(config(), "0076")
        assert inventory(database) == {k: v for k, v in fks.items() if k not in TARGETS}
        assert len(guards(database)) == len(existing_guards) + 5
        command.downgrade(config(), "0075")
        assert inventory(database) == fks and guards(database) == existing_guards
    finally:
        database.dispose()


@pytest.mark.parametrize("isolated_arm2_database_url", ["0075"], indirect=True)
def test_five_fk_delta_and_populated_roundtrip(qa, monkeypatch, tmp_path):
    c, db, user, parents, _, disk = qa
    database = db.get_bind()
    monkeypatch.setenv("ARM2_TABLE_SIGNING_KEY", "isolated-reference-semantics-key")
    settings.cache_clear()
    original = pdf("migration")
    url = create(qa, "veh")
    ok(accept(c, url, 1, [stage(c, url, original)]))
    workbook = upload(c, "Госномер\nА811ВС86")
    import_row(c, workbook)
    ok(c.post("/api/arm2/questionnaires/exports/" + parents["cp"], json={"format": "xlsx"}))
    sts_kind = doc_kind(c)
    form = questionnaire_workbook({"B18": "+7 (900) 111-22-33"}, [{"E": "A123BC86", "P": "sts.pdf"}])
    draft = upload_questionnaire(c, transport(form, {"sts.pdf": pdf("questionnaire")}), True)
    draft = choose_questionnaire(c, draft, cp_target=parents["cp"], cp_fields=["phone"],
                                 documents={"v:5:sts": {"kind_id": sts_kind, "accept": True}})
    result, _ = apply_questionnaire(c, draft)
    assert result["event_ids"]
    seed_legacy_letter(qa, tmp_path)
    type_id = ok(c.post("/api/arm2/types", json={
        "name": "Для проверки журнала удаления", "plate_category": "Автомобильный",
        "requires_sts": True, "requires_calibration": False, "requires_wialon": False,
    }), 201)["id"]
    mark(c, "TYPE", type_id)
    seed_legacy_deletion_of_marked_type(db, user, type_id)
    db.rollback()
    before = snapshot(database)
    assert not [table for table in TABLES if not before[table]]
    fks = inventory(database)
    assert TARGETS <= fks.keys()
    command.upgrade(config(), "0076")
    assert inventory(database) == {k: v for k, v in fks.items() if k not in TARGETS}
    assert snapshot(database) == before
    assert disk.location(disk.uploads[0]).read_bytes() == original
    with monkeypatch.context() as different_session_clock:
        different_session_clock.setenv("PGOPTIONS", "-c timezone=UTC")
        command.downgrade(config(), "0075")
    assert inventory(database) == fks and snapshot(database) == before


@pytest.mark.parametrize("isolated_arm2_database_url", ["0075"], indirect=True)
def test_inconsistent_manifest_stops_migration_before_fk_changes(qa):
    c, db, _, _, _, _ = qa
    database = db.get_bind()
    url = create(qa, "veh")
    ok(accept(c, url, 1, [stage(c, url, pdf("mismatched"))]))
    revision = bundle(c, url)["current_revision_id"]
    db.rollback()
    with database.begin() as conn:
        for row in conn.execute(text("""
            SELECT tgname FROM pg_trigger WHERE tgrelid='arm2_document_revision_files'::regclass
              AND NOT tgisinternal
        """)):
            assert row.tgname.isidentifier()
            conn.exec_driver_sql(f"ALTER TABLE arm2_document_revision_files DISABLE TRIGGER {row.tgname}")
        conn.execute(text("DELETE FROM arm2_document_revision_files WHERE revision_id=:id"), {"id": revision})
    before = snapshot(database)
    fks = inventory(database)
    with pytest.raises(RuntimeError, match="inconsistent document revision"):
        command.upgrade(config(), "0076")
    assert inventory(database) == fks and snapshot(database) == before
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0075"


def test_new_history_refuses_downgrade_without_destroying_receipt(qa, migration_head):
    c, db, _, _, _, _ = qa
    draft = upload(c, "Госномер\nА810ВС86")
    import_row(c, draft)
    database = db.get_bind()
    before = snapshot(database)
    with pytest.raises(RuntimeError, match="new or retired historical evidence"):
        command.downgrade(config(), "0075")
    assert snapshot(database) == before
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == migration_head


@pytest.mark.parametrize("isolated_arm2_database_url", ["0075"], indirect=True)
@pytest.mark.parametrize("scenario", ["history-only", "TYPE", "DOC-KIND", "executed-ledger-only"])
def test_common_history_and_executed_deletion_protect_downgrade(qa, scenario):
    c, db, _, _, kind, _ = qa
    database = db.get_bind()
    earlier_events = snapshot(database)["arm2_history_events"]
    if scenario == "executed-ledger-only":
        mark(c, "DOC-KIND", kind)
        earlier_events = snapshot(database)["arm2_history_events"]
    # Current preflight maps approval columns introduced in 0077.
    command.upgrade(config(), "head")
    if scenario in ("history-only", "TYPE"):
        type_id = ok(c.post("/api/arm2/types", json={
            "name": "Проверка защиты общего журнала", "plate_category": "Автомобильный",
            "requires_sts": True, "requires_calibration": False, "requires_wialon": False,
        }), 201)["id"]
        subject = ("TYPE", type_id)
    else:
        subject = ("DOC-KIND", kind)
    if scenario in ("TYPE", "DOC-KIND"):
        mark(c, *subject)
        checked = preview(c, subject)
        assert checked["can_execute"]
        ok(execute(c, checked["id"]))
        card = "types" if scenario == "TYPE" else "document-kinds"
        assert c.get(f"/api/arm2/{card}/{subject[1]}").status_code == 404
        assert ok(c.get(f"/api/arm2/history/{subject[0]}/{subject[1]}"))[0]["operation"] == "DELETED"
    if scenario == "executed-ledger-only":
        batch = preview(c, subject)
        assert batch["can_execute"]
        assert db.get(DeletionBatch, batch["id"]).executed_at is None
        db.rollback()
        # Isolate the fingerprint of the executed ledger from the accompanying HIST writes.
        with database.begin() as conn:
            conn.execute(text("UPDATE arm2_deletion_batches SET executed_at=now() WHERE id=:id"), {"id": batch["id"]})
        assert db.get(DeletionBatch, batch["id"], populate_existing=True).executed_at is not None
    db.rollback()
    # Exercise the historical downgrade itself after the real application operations.
    command.downgrade(config(), "0076")
    before, fks, triggers = snapshot(database), inventory(database), guards(database)
    if scenario == "executed-ledger-only":
        assert before["arm2_history_events"] == earlier_events
    else:
        assert before["arm2_history_events"] != earlier_events
    assert all(not before[table] for table in (
        "arm2_bulk_receipts", "arm2_questionnaire_receipts", "arm2_questionnaire_exports",
        "arm2_document_revision_contexts", "arm2_document_file_acceptances", "arm2_approval_attempts",
    ))
    with pytest.raises(RuntimeError, match="new or retired historical evidence"):
        command.downgrade(config(), "0075")
    assert snapshot(database) == before and inventory(database) == fks and guards(database) == triggers
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0076"


@pytest.mark.parametrize("comment", ["NULL", "'{}'", "'invalid json'"])
def test_invalid_baseline_refuses_downgrade_before_ddl(qa, comment, migration_head):
    _, db, *_ = qa
    database = db.get_bind()
    before, fks, triggers = snapshot(database), inventory(database), guards(database)
    with database.begin() as conn:
        conn.exec_driver_sql(f"COMMENT ON FUNCTION arm2_guard_reference_history() IS {comment}")
    with pytest.raises(RuntimeError, match="missing or invalid historical baseline"):
        command.downgrade(config(), "0075")
    assert snapshot(database) == before and inventory(database) == fks and guards(database) == triggers
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == migration_head


@pytest.mark.parametrize("isolated_arm2_database_url", ["0076"], indirect=True)
def test_0077_preserves_existing_approval_evidence_and_guards_registered_reference(qa, tmp_path):
    c, db, *_ = qa
    database = db.get_bind()
    request_id, originals = seed_legacy_letter(qa, tmp_path)
    before, fks, triggers = snapshot(database), inventory(database), guards(database)

    command.upgrade(config(), "0077")
    assert snapshot(database, without_correspondence=True) == before
    assert db.execute(text(
        "SELECT letter_reference, response_references FROM arm2_approval_requests WHERE id=:id"
    ), {"id": request_id}).one() == ({}, {})
    assert inventory(database) == fks and guards(database) == triggers
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0077"
    db.rollback()

    url = f"/api/arm2/approvals/{request_id}"
    row = ok(c.get(url))
    assert row["id"] == request_id
    assert row["letter_reference"] == row["response_references"] == {}
    for file_id, path in originals:
        response = c.get(f"{url}/files/{file_id}/download")
        assert response.status_code == 200 and response.content == path.read_bytes()

    reference = {"number": "K-77", "date": "2026-12-01"}
    ok(c.patch(url + "/correspondence", json={
        "expected_version": row["version"], "command_id": str(uuid4()), "reference": reference,
    }))
    updated = ok(c.get(url))
    assert updated["letter_reference"] == reference
    assert updated["decisions"] == row["decisions"]
    registered = snapshot(database)
    with pytest.raises(RuntimeError, match="Reverting would discard registered references"):
        command.downgrade(config(), "0076")
    assert snapshot(database) == registered
    assert inventory(database) == fks and guards(database) == triggers
    assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0077"
