"""Reproducible, authorized import of the approved NSI.TERR-01 rows."""

import json
from datetime import date
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select, tuple_

from app.arm2 import territory_store as store
from app.arm2.history_models import HistoryEvent
from app.arm2.object_save import ObjectAuthorizationError, ObjectVersionConflictError, SaveContext
from app.arm2.territory_models import Cell, CellWialonPeriod, Territory, TerritoryDistrictPeriod
from app.models import District, User
from app.permissions import Permission, has_permission


def import_seed(db, user):
    principal = db.get(User, user.id, populate_existing=True)
    if not principal or not principal.active or principal.deleted_at or not has_permission(principal, Permission.ARM2_TERR_IMPORT):
        raise ObjectAuthorizationError("Нет права импорта начального набора географии")
    payload = Path(__file__).with_name("territory_seed.json").read_bytes()
    fingerprint = sha256(payload).hexdigest()
    header, *rows = json.loads(payload)
    records = [dict(zip(header, row, strict=True)) for row in rows]
    territories = [row for row in records if row["type"] == "TERR"]
    cells = [row for row in records if row["type"] == "CELL"]
    districts = [row for row in records if row["type"] == "DISTRICT_LINK"]
    territory_ids = {row["source_id"] for row in territories}
    district_ids = {row["district_id"] for row in districts}
    pairs = {(row["resource_id"], row["zone_id"]) for row in cells}
    if (len(rows) != 117 or len(territories) != len(territory_ids) or len(territories) != 15 or len(cells) != 86
            or len({row["source_id"] for row in cells}) != 86 or len(districts) != 16 or len(district_ids) != 16
            or len(pairs) != 86 or any(row["parent_source_id"] not in territory_ids for row in (*cells, *districts))
            or any(row["valid_from"] != "2026-10-16" or row["valid_to"] for row in records)
            or any(not row["name"].strip() for row in (*territories, *cells))
            or any(type(value) is not int or value <= 0 for pair in pairs for value in pair)):
        raise ValueError("Начальный набор географии не соответствует утверждённому составу")
    store.lock_writes(db)
    known = set(db.scalars(select(District.id).where(District.id.in_(district_ids))
                           .with_for_update(read=True, key_share=True)))
    if missing := sorted(district_ids - known):
        raise ObjectVersionConflictError("Отсутствуют District: " + ", ".join(map(str, missing)))
    existing = {
        ("TERR" if isinstance(row, Territory) else "CELL", row.id): row.source_id
        for model, entries in ((Territory, territories), (Cell, cells))
        for row in db.scalars(select(model).where(model.source_id.in_([item["source_id"] for item in entries])))
    }
    witness = db.scalars(select(HistoryEvent).where(
        HistoryEvent.source == "arm2-geography-seed", HistoryEvent.operation == "CREATED",
        HistoryEvent.object_type.in_(("TERR", "CELL")),
    )).all()
    result = {"territories": 15, "cells": 86, "memberships": 86, "district_links": 16, "wialon_links": 86}
    if existing or witness:
        matches = {(event.object_type, event.object_id): event.changes["source_id"]["after"] for event in witness
                   if event.correlation_id == fingerprint}
        if len(existing) == len(witness) == len(matches) == 101 and existing == matches:
            return {**result, "created": 0}
        raise ObjectVersionConflictError("Конфликт исходных идентификаторов или истории импорта географии")

    start = date.fromisoformat(territories[0]["valid_from"])
    if (db.scalar(select(TerritoryDistrictPeriod.id).where(TerritoryDistrictPeriod.district_id.in_(district_ids),
           (TerritoryDistrictPeriod.valid_to.is_(None) | (TerritoryDistrictPeriod.valid_to > start))).limit(1))
            or db.scalar(select(CellWialonPeriod.id).where(
                tuple_(CellWialonPeriod.resource_id, CellWialonPeriod.zone_id).in_(pairs),
                (CellWialonPeriod.valid_to.is_(None) | (CellWialonPeriod.valid_to > start))).limit(1))):
        raise ObjectVersionConflictError("Район или зона Wialon уже назначены на период начального набора")

    def values(row):
        return {"name": row["name"], "description": None, "display_order": row["display_order"], "state": "ACTIVE",
                "valid_from": row["valid_from"], "valid_to": None}

    context = SaveContext("HUMAN", str(principal.id), "arm2-geography-seed", fingerprint)
    with db.begin_nested():
        installed = {}
        for row in territories:
            targets = [{"district_id": link["district_id"]} for link in districts
                       if link["parent_source_id"] == row["source_id"]]
            record = store.create(db, principal, "TERR", values(row), {"district_periods": targets},
                                  source_id=row["source_id"], context=context)
            installed[row["source_id"]] = record.id
        for row in cells:
            links = {"territory_periods": [{"territory_id": installed[row["parent_source_id"]]}],
                     "wialon_periods": [{key: row[key] for key in ("resource_id", "zone_id")}]}
            store.create(db, principal, "CELL", {**values(row), "address_description": row["address_description"]},
                         links, source_id=row["source_id"], context=context)
    return {**result, "created": 101}
