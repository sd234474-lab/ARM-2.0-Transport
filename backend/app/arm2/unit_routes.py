"""Measurement directory endpoints using the existing ARM2 permission and SAVE contracts."""

from typing import Annotated, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.arm2 import unit_store as store
from app.arm2.http_errors import CONTROLLED_ERRORS, controlled_error, rollback
from app.arm2.http_limits import bounded_route
from app.arm2.object_registry import OBJECT_REGISTRY
from app.arm2.object_save import ObjectNotFoundError
from app.arm2.unit_models import Unit, UnitGroup
from app.auth import Db, require_permission
from app.models import User
from app.permissions import Permission

router = APIRouter(route_class=bounded_route(32 * 1024, "Слишком большой запрос справочника единиц"))
Viewer = Annotated[User, Depends(require_permission(Permission.ARM2_UNIT_VIEW))]
Editor = Annotated[User, Depends(require_permission(Permission.ARM2_UNIT_EDIT))]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GroupCreate(Command):
    name: StrictStr
    base_name: StrictStr
    base_symbol: StrictStr


class GroupUpdate(Command):
    expected_version: StrictInt = Field(gt=0)
    name: StrictStr
    archive_state: Literal["ACTIVE", "ARCHIVED"] | None = None


class UnitCreate(Command):
    name: StrictStr
    symbol: StrictStr
    factor: StrictStr


class UnitUpdate(Command):
    expected_version: StrictInt = Field(gt=0)
    name: StrictStr
    symbol: StrictStr
    factor: StrictStr | None = None
    archive_state: Literal["ACTIVE", "ARCHIVED"] | None = None


def _result(db: Db, operation: Callable, *, write: bool = False):
    try:
        result = operation()
        if write:
            db.commit()
        return result
    except CONTROLLED_ERRORS as error:
        rollback(db)
        raise controlled_error(error) from None
    except SQLAlchemyError as error:
        rollback(db)
        state = getattr(getattr(error, "orig", None), "sqlstate", None)
        if state in {"55P03", "40P01", "40001", "23503"}:
            raise HTTPException(409, "Записи или связи изменились. Проверьте карточку ещё раз") from None
        raise HTTPException(503, "База данных не подтвердила операцию справочника") from None


def _unit(row: Unit, group: UnitGroup) -> dict:
    return {"id": row.id, "name": row.name, "symbol": row.symbol, "group_id": row.group_id,
            "factor": row.factor, "version": row.version, "group_name": group.name,
            "archive_state": row.archive_state, "group_archive_state": group.archive_state,
            "is_base": row.id == group.base_unit_id}


def _group(row: UnitGroup) -> dict:
    return {"id": row.id, "name": row.name, "version": row.version, "base_unit_id": row.base_unit_id,
            "archive_state": row.archive_state}


def _tree(db: Db, group_id: str | None = None, *, include_archive: bool = True) -> list[dict]:
    query = select(UnitGroup, Unit).join(Unit, Unit.group_id == UnitGroup.id).order_by(
        UnitGroup.id, (Unit.id == UnitGroup.base_unit_id).desc(), Unit.id,
    )
    if group_id is not None:
        OBJECT_REGISTRY.require("UNIT-GRP").validate_id(group_id)
        query = query.where(UnitGroup.id == group_id)
    if not include_archive:
        query = query.where(UnitGroup.archive_state == "ACTIVE", Unit.archive_state == "ACTIVE")
    groups = {}
    for group, unit in db.execute(query):
        if group.id not in groups:
            groups[group.id] = {**_group(group), "units": []}
        groups[group.id]["units"].append(_unit(unit, group))
    return list(groups.values())


@router.get("/unit-groups")
def list_groups(db: Db, _: Viewer, include_archive: bool = False):
    return _result(db, lambda: _tree(db, include_archive=include_archive))


@router.get("/unit-groups/{group_id}")
def get_group(group_id: str, db: Db, _: Viewer):
    def operation():
        groups = _tree(db, group_id)
        if not groups:
            raise ObjectNotFoundError("Группа единиц измерения не найдена")
        return groups[0]
    return _result(db, operation)


@router.post("/unit-groups", status_code=201)
def post_group(body: GroupCreate, db: Db, user: Editor):
    def operation():
        row, base = store.create_group(db, user, body.name, body.base_name, body.base_symbol)
        return {**_group(row), "units": [_unit(base, row)]}
    return _result(db, operation, write=True)


@router.put("/unit-groups/{group_id}")
def put_group(group_id: str, body: GroupUpdate, db: Db, user: Editor):
    return _result(
        db, lambda: _group(store.rename_group(db, user, group_id, body.expected_version, body.name,
                                             archive_state=body.archive_state)), write=True,
    )


@router.post("/unit-groups/{group_id}/units", status_code=201)
def post_unit(group_id: str, body: UnitCreate, db: Db, user: Editor):
    def operation():
        OBJECT_REGISTRY.require("UNIT-GRP").validate_id(group_id)
        row = store.create_unit(db, user, group_id, body.model_dump())
        return _unit(row, db.get(UnitGroup, group_id))
    return _result(db, operation, write=True)


@router.get("/units/{unit_id}")
def get_unit(unit_id: str, db: Db, _: Viewer):
    def operation():
        OBJECT_REGISTRY.require("UNIT").validate_id(unit_id)
        result = db.execute(select(Unit, UnitGroup).join(UnitGroup, Unit.group_id == UnitGroup.id)
                            .where(Unit.id == unit_id)).one_or_none()
        if result is None:
            raise ObjectNotFoundError("Единица измерения не найдена")
        row, group = result
        return _unit(row, group)
    return _result(db, operation)


@router.put("/units/{unit_id}")
def put_unit(unit_id: str, body: UnitUpdate, db: Db, user: Editor):
    def operation():
        values = body.model_dump(exclude={"expected_version"}, exclude_unset=True)
        if "factor" in values and values["factor"] is None:
            raise ValueError("Укажите положительный коэффициент пересчёта")
        row = store.edit_unit(db, user, unit_id, body.expected_version, values)
        return _unit(row, db.get(UnitGroup, row.group_id))
    return _result(db, operation, write=True)
