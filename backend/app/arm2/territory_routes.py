"""Permission-checked geography cards, tree and seed entry point."""

from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.arm2 import territory_store as store
from app.arm2.http_errors import CONTROLLED_ERRORS, controlled_error, rollback
from app.arm2.http_limits import bounded_route
from app.arm2.territory_models import Cell, Territory
from app.arm2.territory_seed import import_seed
from app.auth import Db, require_permission
from app.config import settings
from app.models import District, User
from app.permissions import Permission

router = APIRouter(prefix="/territories", route_class=bounded_route(32 * 1024, "Слишком большой запрос географии"))
Viewer = Annotated[User, Depends(require_permission(Permission.ARM2_TERR_VIEW))]
Editor = Annotated[User, Depends(require_permission(Permission.ARM2_TERR_EDIT))]
Importer = Annotated[User, Depends(require_permission(Permission.ARM2_TERR_IMPORT))]
ObjectKind = Literal["TERR", "CELL"]
PositiveId = Annotated[StrictInt, Field(gt=0, le=9223372036854775807)]
DistrictId = Annotated[StrictInt, Field(gt=0, le=2147483647)]


class Wialon(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_id: PositiveId
    zone_id: PositiveId


class RecordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr
    description: StrictStr | None = None
    address_description: StrictStr | None = None
    display_order: StrictInt = Field(default=0, ge=0, le=2147483647)
    state: Literal["ACTIVE", "ARCHIVED"] = "ACTIVE"
    valid_from: date
    valid_to: date | None = None
    territory_id: StrictStr | None = None
    district_ids: list[DistrictId] | None = None
    wialon: Wialon | None = None

    def split(self, kind):
        if kind == "TERR" and self.model_fields_set & {"address_description", "territory_id", "wialon"}:
            raise ValueError("Адрес, родительская территория и Wialon относятся к клетке")
        if kind == "CELL" and "district_ids" in self.model_fields_set:
            raise ValueError("Микрорайоны назначаются территории")
        links = {}
        if "district_ids" in self.model_fields_set:
            if self.district_ids is None or len(self.district_ids) != len(set(self.district_ids)):
                raise ValueError("Выберите неповторяющиеся микрорайоны")
            links["district_periods"] = [{"district_id": value} for value in self.district_ids]
        if "territory_id" in self.model_fields_set:
            if not self.territory_id:
                raise ValueError("Выберите территорию клетки")
            links["territory_periods"] = [{"territory_id": self.territory_id}]
        if "wialon" in self.model_fields_set:
            links["wialon_periods"] = [self.wialon.model_dump()] if self.wialon else []
        values = self.model_dump(
            mode="json", exclude={"territory_id", "district_ids", "wialon", "expected_version", "confirmed", "effective"},
        )
        if kind == "TERR":
            values.pop("address_description")
        return values, links


class RecordUpdate(RecordInput):
    expected_version: StrictInt = Field(gt=0)
    confirmed: bool = False
    effective: date | None = None


def _result(db, operation, *, write=False):
    try:
        value = operation()
        if write:
            db.commit()
        return value
    except CONTROLLED_ERRORS as error:
        rollback(db)
        raise controlled_error(error) from None
    except SQLAlchemyError as error:
        rollback(db)
        state = getattr(getattr(error, "orig", None), "sqlstate", None)
        if state in {"55P03", "40P01", "40001", "23503", "23505", "23P01"}:
            raise HTTPException(409, "Записи или связи изменились. Проверьте карточку ещё раз") from None
        raise HTTPException(503, "База данных не подтвердила операцию географии") from None


def _today():
    return datetime.now(ZoneInfo(settings().app_timezone)).date()


def _tree(db, day, query, include_archive):
    areas = [
        store.snapshot("TERR", row)
        for row in db.scalars(select(Territory).options(selectinload(Territory.district_periods))
                              .order_by(Territory.display_order, Territory.id))
    ]
    cells = [
        store.snapshot("CELL", row)
        for row in db.scalars(select(Cell).options(selectinload(Cell.territory_periods), selectinload(Cell.wialon_periods))
                              .order_by(Cell.display_order, Cell.id))
    ]
    stamp = day.isoformat()

    def visible(row):
        return store.as_of(row, stamp) or (include_archive and row["valid_to"] is not None and row["valid_to"] <= stamp)

    def matches(row):
        return any(query in str(row.get(key) or "").casefold()
                   for key in ("name", "id", "source_id", "address_description"))

    def at_date(row):
        state = "ARCHIVED" if row["valid_to"] is not None and row["valid_to"] <= stamp else "ACTIVE"
        return {**row, "as_of_state": state}

    children = {}
    for cell in filter(visible, cells):
        periods = cell["territory_periods"]
        relevant = next((period for period in periods if store.as_of(period, stamp)), None)
        if relevant is None and include_archive and periods and cell["valid_to"] is not None and cell["valid_to"] <= stamp:
            relevant = periods[-1]
        if relevant is not None:
            wialon = next((period for period in cell["wialon_periods"] if store.as_of(period, stamp)), None)
            children.setdefault(relevant["territory_id"], []).append({**at_date(cell), "as_of_wialon": wialon})

    tree = []
    for area in filter(visible, areas):
        rows = children.get(area["id"], [])
        if not matches(area):
            rows = list(filter(matches, rows))
            if not rows:
                continue
        district_ids = [period["district_id"] for period in area["district_periods"] if store.as_of(period, stamp)]
        tree.append({**at_date(area), "as_of_district_ids": district_ids, "cells": rows})
    return {"as_of": stamp, "items": tree}


@router.get("")
def list_territories(db: Db, _: Viewer, as_of: date | None = None, q: Annotated[str, Query(max_length=250)] = "",
                     include_archive: bool = False):
    return _result(db, lambda: _tree(db, as_of or _today(), q.strip().casefold(), include_archive))


@router.get("/districts")
def list_districts(db: Db, _: Viewer):
    return _result(db, lambda: [{"id": row.id, "name": row.name, "active": row.active}
                                for row in db.execute(select(District.id, District.name, District.active)
                                                      .order_by(District.name, District.id))])


@router.post("/seed")
def post_seed(db: Db, user: Importer):
    return _result(db, lambda: import_seed(db, user), write=True)


@router.post("/{kind}", status_code=201)
def post_record(kind: ObjectKind, body: RecordInput, db: Db, user: Editor):
    def operation():
        values, links = body.split(kind)
        return store.snapshot(kind, store.create(db, user, kind, values, links))
    return _result(db, operation, write=True)


@router.get("/{kind}/{identifier}")
def get_record(kind: ObjectKind, identifier: str, db: Db, _: Viewer):
    return _result(db, lambda: store.snapshot(kind, store.get(db, kind, identifier)))


@router.put("/{kind}/{identifier}")
def put_record(kind: ObjectKind, identifier: str, body: RecordUpdate, db: Db, user: Editor):
    def operation():
        values, links = body.split(kind)
        row = store.edit(db, user, kind, identifier, body.expected_version, values, links,
                         confirmed=body.confirmed, effective=body.effective.isoformat() if body.effective else None)
        return store.snapshot(kind, row)
    return _result(db, operation, write=True)
