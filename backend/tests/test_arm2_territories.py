"""Temporal geography through the real routes, SAVE, HIST and DEL."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from test_arm2_deletion import execute, mark, ok, preview
from test_arm2_units import directory as directory
from test_arm2_units import login_as

from app.arm2 import territory_seed
from app.arm2.history_models import HistoryEvent
from app.arm2.territory_models import (
    Cell,
    CellTerritoryPeriod,
    CellWialonPeriod,
    Territory,
    TerritoryDistrictPeriod,
)
from app.models import District

BASE = "/api/arm2/territories"
DAY = "2026-10-16"
CHANGE = "2026-11-01"
FIELDS = ("name", "description", "display_order", "state", "valid_from", "valid_to", "address_description")


def add(client, kind, name, **values):
    return ok(client.post(f"{BASE}/{kind}", json={"name": name, "valid_from": DAY, **values}), 201)


def url(kind, row):
    return f"{BASE}/{kind}/{row['id']}"


def update(client, kind, row, **values):
    fields = {key: row[key] for key in FIELDS if key in row}
    return client.put(url(kind, row), json={**fields, "expected_version": row["version"], **values})


def add_districts(db, identifiers):
    db.add_all(District(id=identifier, name=f"District {identifier}", active=True,
                        geometry="SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))")
               for identifier in identifiers)
    db.commit()


def test_version_and_permissions_and_historical_search(directory):
    client, db = directory
    first = add(client, "TERR", "Север")
    second = add(client, "TERR", "Юг")
    cell = add(client, "CELL", "Лесная", territory_id=first["id"], address_description="Дома 1–8")
    assert (first["id"], second["id"], cell["id"]) == ("TERR-000001", "TERR-000002", "CELL-000001")
    assert ok(update(client, "CELL", cell)) == cell
    assert update(client, "CELL", cell, territory_id=second["id"], effective=CHANGE).status_code == 422
    assert ok(client.get(url("CELL", cell))) == cell
    moved = ok(update(client, "CELL", cell, territory_id=second["id"], effective=CHANGE, confirmed=True))
    assert moved["version"] == 2 and moved["id"] == cell["id"]
    assert update(client, "CELL", cell, name="Старый запрос").status_code == 409
    assert ok(client.get(url("CELL", cell))) == moved
    history = ok(client.get(f"/api/arm2/history/CELL/{cell['id']}"))
    assert [event["operation"] for event in history] == ["UPDATED", "CREATED"]
    assert history[0]["actor_kind"] == "HUMAN" and history[0]["occurred_at"]
    event = ok(client.get(f"/api/arm2/history/events/{history[0]['event_id']}"))
    assert set(event["changes"]) == {"territory_timeline", "version"}
    for day, parent in (("2026-10-15", None), ("2026-10-31", first["id"]), (CHANGE, second["id"]),
                        ("2026-11-02", second["id"])):
        rows = ok(client.get(BASE, params={"as_of": day, "q": "дома 1"}))["items"]
        assert [row["id"] for row in rows] == ([parent] if parent else [])
    assert db.scalar(select(func.count()).select_from(CellTerritoryPeriod)) == 2
    login_as(client, "units-viewer")
    assert client.get(BASE).status_code == 403
    assert client.post(BASE + "/seed").status_code == 403
    assert client.get(f"/api/arm2/history/CELL/{cell['id']}").status_code == 403


def test_archive_and_common_del_keep_external_district_and_history(directory):
    client, db = directory
    add_districts(db, [14])
    area = add(client, "TERR", "Север", district_ids=[14])
    cell = add(client, "CELL", "Клетка", territory_id=area["id"])
    archive = {"state": "ARCHIVED", "valid_to": CHANGE, "effective": CHANGE, "confirmed": True}
    assert update(client, "TERR", area, **archive).status_code == 409
    assert ok(client.get(url("TERR", area))) == area
    archived_cell = ok(update(client, "CELL", cell, **archive))
    archived_area = ok(update(client, "TERR", area, **archive))
    assert archived_area["district_periods"][0]["valid_to"] == CHANGE
    assert archived_cell["territory_periods"][0]["valid_to"] == CHANGE
    assert not ok(client.get(BASE, params={"as_of": CHANGE}))["items"]
    before = ok(client.get(BASE, params={"as_of": "2026-10-31"}))["items"][0]
    assert before["as_of_state"] == before["cells"][0]["as_of_state"] == "ACTIVE"
    assert before["as_of_district_ids"] == [14]
    after = ok(client.get(BASE, params={"as_of": CHANGE, "include_archive": True}))["items"][0]
    assert after["as_of_state"] == after["cells"][0]["as_of_state"] == "ARCHIVED"
    assert after["as_of_district_ids"] == []
    mark(client, "TERR", area["id"])
    alone = preview(client, ("TERR", area["id"]))
    assert not alone["can_execute"]
    assert any(dep.get("object_id") == cell["id"] and dep["blocking"] for dep in alone["dependencies"])
    mark(client, "CELL", cell["id"])
    assert not preview(client, ("TERR", area["id"]), ("CELL", cell["id"]))["can_execute"]
    db.execute(text("CREATE TABLE test_unknown_geo (id text REFERENCES arm2_cells(id))"))
    db.commit()
    assert client.post("/api/arm2/deletion/preview", json={"objects": [
        {"object_type": "CELL", "object_id": cell["id"]}]}).status_code == 409
    db.execute(text("DROP TABLE test_unknown_geo"))
    db.commit()
    combined = preview(client, ("TERR", area["id"]), ("CELL", cell["id"]))
    assert not combined["can_execute"]
    assert execute(client, combined["id"]).status_code == 409
    assert ok(client.get(url("TERR", area)))["id"] == area["id"]
    assert ok(client.get(url("CELL", cell)))["id"] == cell["id"]
    assert db.get(District, 14) is not None
    assert db.scalar(select(func.count()).select_from(CellTerritoryPeriod)) == 1
    assert db.scalar(select(func.count()).select_from(TerritoryDistrictPeriod)) == 1
    assert db.scalar(select(func.count()).select_from(HistoryEvent).where(HistoryEvent.object_type == "CELL")) == 3


def test_concurrent_assignments_and_boundary(directory):
    client, db = directory
    add_districts(db, [7])
    left = add(client, "TERR", "Запад")
    right = add(client, "TERR", "Восток")
    pair = {"resource_id": 27416, "zone_id": 101}
    cookies, headers = dict(client.cookies), dict(client.headers)

    def compete(kind, payloads):
        start = Barrier(2)

        def post(body):
            with TestClient(client.app, cookies=cookies, headers=headers) as worker:
                start.wait(timeout=10)
                return worker.post(f"{BASE}/{kind}", json={"valid_from": DAY, **body})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(post, payloads))
        assert sorted(response.status_code for response in responses) == [201, 409], [r.text for r in responses]
        return next(response.json() for response in responses if response.status_code == 201)

    winner = compete("CELL", [
        {"name": parent["name"], "territory_id": parent["id"], "wialon": pair} for parent in (left, right)
    ])
    compete("TERR", [{"name": title, "district_ids": [7]} for title in ("Первый", "Второй")])
    closed = ok(update(client, "CELL", winner, wialon=None, effective=CHANGE, confirmed=True))
    assert closed["wialon_periods"][0]["valid_to"] == CHANGE
    assert client.post(f"{BASE}/CELL", json={"name": "Ранее", "territory_id": left["id"],
                                          "valid_from": "2026-10-31", "wialon": pair}).status_code == 409
    new = ok(client.post(f"{BASE}/CELL", json={"name": "На границе", "territory_id": left["id"],
                                          "valid_from": CHANGE, "wialon": pair}), 201)
    assert new["wialon_periods"][0]["valid_from"] == CHANGE
    for day, expected in (("2026-10-31", winner["id"]), (CHANGE, new["id"]), ("2026-11-02", new["id"])):
        areas = ok(client.get(BASE, params={"as_of": day}))["items"]
        assigned = [cell["id"] for area in areas for cell in area["cells"] if cell["as_of_wialon"]]
        assert assigned == [expected]


def test_exact_seed_missing_district_rerun_and_edit(directory):
    client, db = directory
    assert client.post(BASE + "/seed").status_code == 409
    models = (Territory, Cell, CellTerritoryPeriod, TerritoryDistrictPeriod, CellWialonPeriod)
    assert [db.scalar(select(func.count()).select_from(model)) for model in models] == [0] * 5
    with Path(__file__).parents[1].joinpath("app", "arm2", "territory_seed.json").open(encoding="utf-8") as source:
        _, *seed = json.load(source)
    add_districts(db, sorted(row[6] for row in seed if row[0] == "DISTRICT_LINK"))
    result = ok(client.post(BASE + "/seed"))
    assert result == {"territories": 15, "cells": 86, "memberships": 86, "district_links": 16,
                      "wialon_links": 86, "created": 101}
    areas = ok(client.get(BASE, params={"as_of": DAY}))["items"]
    by_source = {item["source_id"]: item for area in areas for item in (area, *area["cells"])}
    for kind, source_id, parent, name, address, order, district, resource, zone, start, end in seed:
        item = by_source[parent if kind == "DISTRICT_LINK" else source_id]
        if kind == "DISTRICT_LINK":
            assert {"district_id": district, "valid_from": start, "valid_to": end or None} in item["district_periods"]
            continue
        assert (item["name"], item["display_order"], item["valid_from"], item["valid_to"]) == (name, order, start, end or None)
        assert item["id"] != source_id
        if kind == "CELL":
            assert item["address_description"] == address
            assert item["territory_periods"] == [{"territory_id": by_source[parent]["id"], "valid_from": start, "valid_to": None}]
            assert item["wialon_periods"] == [{"resource_id": resource, "zone_id": zone, "valid_from": start, "valid_to": None}]
    saved = ok(update(client, "TERR", areas[0], name="Локальная правка"))
    assert ok(client.post(BASE + "/seed"))["created"] == 0
    assert ok(client.get(url("TERR", saved))) == saved
    assert [db.scalar(select(func.count()).select_from(model)) for model in models] == [15, 86, 86, 16, 86]
    assert db.scalar(select(func.count()).select_from(HistoryEvent)
                     .where(HistoryEvent.source == "arm2-geography-seed")) == 101


def test_seed_conflict_and_save_failure_are_atomic(directory, monkeypatch):
    client, db = directory
    with Path(__file__).parents[1].joinpath("app", "arm2", "territory_seed.json").open(encoding="utf-8") as source:
        _, *seed = json.load(source)
    add_districts(db, sorted(row[6] for row in seed if row[0] == "DISTRICT_LINK"))
    occupied = ok(client.post(BASE + "/TERR", json={
        "name": "Существующая территория", "valid_from": "2026-10-01", "district_ids": [14],
    }), 201)
    assert client.post(BASE + "/seed").status_code == 409
    assert db.scalar(select(func.count()).select_from(Territory)) == 1
    assert db.scalar(select(func.count()).select_from(Cell)) == 0
    ok(update(client, "TERR", occupied, state="ARCHIVED", valid_to=DAY, effective=DAY, confirmed=True))
    persist = territory_seed.store.create

    def interrupt(db, user, kind, values, links, **kwargs):
        if kind == "CELL":
            raise ValueError("Synthetic import interruption")
        return persist(db, user, kind, values, links, **kwargs)

    with monkeypatch.context() as failed:
        failed.setattr(territory_seed.store, "create", interrupt)
        assert client.post(BASE + "/seed").status_code == 422
    for model, count in ((Territory, 1), (Cell, 0), (CellTerritoryPeriod, 0), (TerritoryDistrictPeriod, 1),
                         (CellWialonPeriod, 0)):
        assert db.scalar(select(func.count()).select_from(model)) == count
    assert db.scalar(select(func.count()).select_from(HistoryEvent)
                     .where(HistoryEvent.source == "arm2-geography-seed")) == 0
    assert ok(client.post(BASE + "/seed"))["created"] == 101
