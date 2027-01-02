"""Measurement directory through real SAVE, history, PostgreSQL and DEL."""

from decimal import Decimal
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_arm2_deletion import execute, mark, ok, preview

from app.arm2 import deletion_relations
from app.arm2.history_models import HistoryEvent
from app.arm2.unit_models import Unit, UnitGroup
from app.arm2.unit_store import UNIT_ADAPTER, convert_quantity
from app.auth import hasher
from app.config import settings
from app.db import engine
from app.models import User

GROUPS = "/api/arm2/unit-groups"
UNITS = "/api/arm2/units"


@pytest.fixture
def directory(isolated_arm2_database_url, monkeypatch):
    from app.api import app

    monkeypatch.setenv("DATABASE_URL", isolated_arm2_database_url)
    settings.cache_clear()
    if engine.cache_info().currsize:
        engine().dispose()
    engine.cache_clear()
    try:
        with Session(engine()) as db, TestClient(app) as client:
            db.add_all([
                User(login=login, name=login, role=role, active=True, permissions=permissions,
                     password_hash=hasher.hash("unit-dir-test-password"))
                for login, role, permissions in (
                    ("units-admin", "ADMIN_OPERATOR", []),
                    ("units-viewer", "OPERATOR", ["arm2_unit_view", "arm2_delete_mark"]),
                    ("no-units", "OPERATOR", []),
                )
            ])
            db.commit()
            login_as(client, "units-admin")
            yield client, db
    finally:
        if engine.cache_info().currsize:
            engine().dispose()
        engine.cache_clear()
        settings.cache_clear()


def login_as(client, login):
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    ok(client.post("/api/auth/login", json={"login": login, "password": "unit-dir-test-password"}))
    client.headers["X-CSRF-Token"] = client.cookies["csrf"]


def group(client, *, name="Тестовая группа", base_name="Базовая", base_symbol="б", status=201):
    response = client.post(GROUPS, json={"name": name, "base_name": base_name, "base_symbol": base_symbol})
    return ok(response, status)


def unit(client, group_id, factor="10000", *, name="Гектар", symbol="га"):
    return ok(client.post(f"{GROUPS}/{group_id}/units",
                          json={"name": name, "symbol": symbol, "factor": factor}), 201)


def test_seeds_atomic_create_add_units_and_exact_conversion(directory):
    client, db = directory
    initial = ok(client.get(GROUPS))
    assert [(row["name"], row["units"][0]["name"], row["units"][0]["symbol"]) for row in initial] == [
        ("Площадь", "Квадратный метр", "м²"), ("Объём", "Кубический метр", "м³"),
        ("Количество", "Штука", "шт."), ("Длина", "Метр", "м"), ("Масса", "Килограмм", "кг"),
    ]
    for index, row in enumerate(initial, start=1):
        assert row["id"] == f"UNIT-GRP-{index:06d}"
        assert len(row["units"]) == 1
        base = row["units"][0]
        assert base["id"] == row["base_unit_id"] == f"UNIT-{index:06d}"
        assert base["group_id"] == row["id"] and base["is_base"] and base["factor"] == "1"
        assert base["version"] == row["version"] == 1
    seed_event = ok(client.get("/api/arm2/history/UNIT/UNIT-000001"))[0]
    assert (seed_event["operation"], seed_event["actor_kind"], seed_event["source"]) == (
        "CREATED", "SYSTEM", "arm2-migration",
    )
    created = group(client, name="Площадь", base_name="Квадратный метр", base_symbol="м²")
    assert (created["id"], created["base_unit_id"]) == ("UNIT-GRP-000006", "UNIT-000006")
    pick = created["id"]
    hectares = unit(client, pick)
    equivalent = unit(client, pick, "1.0000", name="Та же кратность", symbol="м²")
    thirds = unit(client, pick, "3", name="Коэффициент три", symbol="три")
    precise = unit(client, pick, "0,123456789012345678901234567891")
    assert precise["factor"] == "0.123456789012345678901234567891"
    reloaded = ok(client.get(f"{GROUPS}/{pick}"))
    assert [row["is_base"] for row in reloaded["units"]] == [True, False, False, False, False]
    assert not equivalent["is_base"] and equivalent["factor"] == "1"

    base = db.get(Unit, created["base_unit_id"])
    ha = db.get(Unit, hectares["id"])
    other = db.get(Unit, "UNIT-000002")
    third = db.get(Unit, thirds["id"])
    assert convert_quantity(Decimal("2"), ha, base) == Decimal("20000")
    assert convert_quantity(Decimal("20000"), base, ha) == Decimal("2")
    assert convert_quantity(Decimal("1"), base, third) == Fraction(1, 3)
    assert convert_quantity(Decimal("0.001"), db.get(Unit, precise["id"]), base) == Decimal(
        "0.000123456789012345678901234567891"
    )
    with pytest.raises(ValueError, match="внутри одной группы"):
        convert_quantity(Decimal("1"), base, other)


def test_invalid_inputs_and_group_creation_rollback(directory, monkeypatch):
    client, db = directory
    baseline = ok(client.get(GROUPS))
    history_count = db.scalar(select(func.count()).select_from(HistoryEvent))
    for value in ("", "0", "-1", "NaN", "Infinity", "1.2.3", "1e1000000"):
        response = client.post(f"{GROUPS}/UNIT-GRP-000001/units",
                               json={"name": "Проверка", "symbol": "п", "factor": value})
        assert response.status_code == 422, response.text
    response = client.post(f"{GROUPS}/UNIT-GRP-999999/units",
                           json={"name": "Проверка", "symbol": "п", "factor": "1"})
    assert response.status_code == 404
    group(client, base_symbol="  ", status=422)
    group(client, name="  ", status=422)

    original_create = UNIT_ADAPTER.create_record

    def abort_after_unit_insert(session, values):
        original_create(session, values)
        raise ValueError("Проверка отката после записи базовой единицы")

    monkeypatch.setattr(UNIT_ADAPTER, "create_record", abort_after_unit_insert)
    group(client, status=422)
    assert ok(client.get(GROUPS)) == baseline
    assert db.scalar(select(func.count()).select_from(HistoryEvent)) == history_count
    assert db.scalar(select(func.count()).select_from(UnitGroup)) == 5
    assert db.scalar(select(func.count()).select_from(Unit)) == 5


def test_permissions_versions_history_and_protected_fields(directory, monkeypatch):
    client, _ = directory
    created = group(client)
    group_id, base_id = created["id"], created["base_unit_id"]
    row = unit(client, group_id, "0.01")
    unit_id = row["id"]

    login_as(client, "units-viewer")
    assert ok(client.get(f"{UNITS}/{unit_id}")) == row
    assert len(ok(client.get(f"/api/arm2/history/UNIT/{unit_id}"))) == 1
    assert client.put(f"{UNITS}/{unit_id}", json={"expected_version": 1, "name": "Другое", "symbol": "га"}).status_code == 403
    assert client.post(GROUPS, json={"name": "Группа", "base_name": "Единица", "base_symbol": "е"}).status_code == 403
    assert client.get(f"/api/arm2/deletion/marks/UNIT/{unit_id}").status_code == 403
    login_as(client, "no-units")
    assert client.get(GROUPS).status_code == 403
    assert client.get(f"/api/arm2/history/UNIT/{unit_id}").status_code == 403
    login_as(client, "units-admin")

    change = {"expected_version": 1, "name": "Уточнение", "symbol": "га", "factor": "0.010000000000000001"}
    updated = ok(client.put(f"{UNITS}/{unit_id}", json=change))
    assert updated["version"] == 2 and updated["factor"] == change["factor"]
    assert client.put(f"{UNITS}/{unit_id}", json=change).status_code == 409
    assert ok(client.put(f"{UNITS}/{unit_id}", json={**change, "expected_version": 2})) == updated
    assert client.put(f"{UNITS}/{unit_id}", json={**change, "id": base_id}).status_code == 422
    assert client.put(f"{UNITS}/{unit_id}", json={**change, "group_id": "UNIT-GRP-000001"}).status_code == 422
    assert client.put(f"{UNITS}/{base_id}", json={**change, "factor": "2"}).status_code == 422
    assert client.put(f"{GROUPS}/{group_id}",
                      json={"expected_version": 1, "name": "Группа", "base_unit_id": unit_id}).status_code == 422
    group_saved = ok(client.put(f"{GROUPS}/{group_id}", json={"expected_version": 1, "name": "Уточнённая группа"}))
    assert group_saved["version"] == 2 and group_saved["base_unit_id"] == base_id
    assert ok(client.get(f"{UNITS}/{unit_id}")) == {**updated, "group_name": group_saved["name"]}
    history = ok(client.get(f"/api/arm2/history/UNIT/{unit_id}"))
    assert [event["operation"] for event in history] == ["UPDATED", "CREATED"]
    event = ok(client.get(f"/api/arm2/history/events/{history[0]['event_id']}"))
    assert event["changes"]["factor"] == {"before": "0.01", "after": change["factor"]}
    assert event["related_objects"] == [{"object_type": "UNIT-GRP", "object_id": group_id, "relation": "group_id"}]
    assert [event["operation"] for event in ok(client.get(f"/api/arm2/history/UNIT-GRP/{group_id}"))] == [
        "UPDATED", "CREATED",
    ]

    # Model a future registered consumer at the shared boundary without adding another domain object.
    monkeypatch.setattr(deletion_relations, "incoming_foreign_keys", lambda *_args: iter((object(),)))
    refused = client.put(f"{UNITS}/{unit_id}", json={**change, "expected_version": 2, "factor": "0.02"})
    assert refused.status_code == 409 and "используемой единицы" in refused.json()["detail"]
    assert ok(client.get(f"{UNITS}/{unit_id}"))["factor"] == change["factor"]


def test_database_constraints_reject_orphans_cross_group_and_mutation(directory):
    client, db = directory
    extra = unit(client, "UNIT-GRP-000001")
    assert extra["id"] == "UNIT-000006"

    def refused(sql, *, flush_base=False):
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text(sql))
            if flush_base:
                db.execute(text("SET CONSTRAINTS fk_arm2_unit_group_base IMMEDIATE"))

    refused("INSERT INTO arm2_unit_groups VALUES ('UNIT-GRP-999991','No base','UNIT-999991',1)", flush_base=True)
    refused("INSERT INTO arm2_unit_groups VALUES ('UNIT-GRP-999992','Wrong base','UNIT-000001',1)", flush_base=True)
    refused("INSERT INTO arm2_units(id, name, symbol, group_id, factor, version) "
            "VALUES ('UNIT-999991','Orphan','o','UNIT-GRP-999991',1,1)")
    refused("UPDATE arm2_unit_groups SET base_unit_id='UNIT-000002' WHERE id='UNIT-GRP-000001'")
    refused("UPDATE arm2_unit_groups SET id='UNIT-GRP-999993' WHERE id='UNIT-GRP-000001'")
    refused("UPDATE arm2_units SET id='UNIT-999993' WHERE id='UNIT-000001'")
    refused("UPDATE arm2_units SET group_id='UNIT-GRP-000002' WHERE id='UNIT-000001'")
    for factor in ("2", "0", "-1", "'NaN'", "'Infinity'"):
        refused(f"UPDATE arm2_units SET factor={factor} WHERE id='UNIT-000001'")
    for factor in ("0", "-1", "'NaN'", "'Infinity'"):
        refused(f"UPDATE arm2_units SET factor={factor} WHERE id='UNIT-000006'")
    assert db.get(Unit, "UNIT-000001").coefficient == 1
    assert db.get(Unit, extra["id"]).coefficient == 10000


def test_deletion_protects_measurement_membership_even_for_complete_set(directory):
    client, _ = directory
    created = group(client)
    group_id, base_id = created["id"], created["base_unit_id"]
    extra_id = unit(client, group_id)["id"]
    targets = (("UNIT-GRP", group_id), ("UNIT", base_id), ("UNIT", extra_id))
    for target in targets:
        mark(client, *target)
    for partial in ((targets[0],), (targets[1],), targets[:2]):
        blocked = preview(client, *partial)
        assert not blocked["can_execute"]
        assert execute(client, blocked["id"]).status_code == 409
    complete = preview(client, *targets)
    assert not complete["can_execute"]
    assert execute(client, complete["id"]).status_code == 409
    assert ok(client.get(f"{GROUPS}/{group_id}"))["base_unit_id"] == base_id
    for target in targets:
        kind, identifier = target
        assert [event["operation"] for event in ok(client.get(f"/api/arm2/history/{kind}/{identifier}"))] == [
            "MARKED", "CREATED",
        ]
    assert ok(client.get(f"{UNITS}/{base_id}"))["group_id"] == group_id
    assert ok(client.get(f"{UNITS}/{extra_id}"))["group_id"] == group_id
    next_group = group(client)
    assert next_group["id"] > group_id and next_group["base_unit_id"] > extra_id
