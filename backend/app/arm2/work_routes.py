"""Work catalog endpoints with explicit dimensions and authority."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr
from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.arm2.document_file_routes import translated
from app.arm2.http_limits import bounded_route
from app.arm2.read_routes import _text_match
from app.arm2.unit_models import Unit, UnitGroup
from app.arm2.work_models import Work
from app.arm2.work_store import get_work, save_work
from app.auth import Db, require_permission
from app.models import User, WorkType
from app.permissions import Permission

router = APIRouter(prefix="/works", route_class=bounded_route(32 * 1024, "Слишком большой запрос справочника работ"))
Viewer = Annotated[User, Depends(require_permission(Permission.ARM2_WORK_VIEW))]
Editor = Annotated[User, Depends(require_permission(Permission.ARM2_WORK_EDIT))]


class WorkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr
    short_name: StrictStr | None = None
    description: StrictStr | None = None
    unit_id: StrictStr | None = None
    parent_id: StrictStr | None = None
    metka_work_type_id: StrictInt | None = None
    archive_state: Literal["ACTIVE", "ARCHIVED"] = "ACTIVE"


class WorkUpdate(WorkCreate):
    expected_version: StrictInt = Field(gt=0)


def _records(db, *, identifier=None, query="", include_archive=False):
    parent = aliased(Work)
    stmt = select(Work, parent.name, Unit.symbol, WorkType.name).outerjoin(
        parent, parent.id == Work.parent_id,
    ).outerjoin(Unit, Unit.id == Work.unit_id).outerjoin(WorkType, WorkType.id == Work.metka_work_type_id)
    if identifier is not None:
        stmt = stmt.where(Work.id == identifier)
    elif not include_archive:
        stmt = stmt.where(Work.archive_state == "ACTIVE")
    if query:
        stmt = stmt.where(_text_match(Work.name, query) | _text_match(Work.short_name, query))
    return [{
        "id": row.id, "name": row.name, "version": row.version, "archive_state": row.archive_state,
        "short_name": row.short_name, "description": row.description,
        "parent_id": row.parent_id, "parent_name": parent_name,
        "unit_id": row.unit_id, "unit_symbol": unit_symbol,
        "metka_work_type_id": row.metka_work_type_id, "metka_name": metka_name,
    } for row, parent_name, unit_symbol, metka_name in db.execute(stmt.order_by(Work.name, Work.id))]


@router.get("")
def list_works(db: Db, _: Viewer, q: Annotated[str, Query(max_length=150)] = "", include_archive: bool = False):
    return translated(db, lambda: _records(db, query=q.strip(), include_archive=include_archive))


@router.get("/choices")
def choices(db: Db, _: Viewer):
    return translated(db, lambda: {
        "units": [{"id": u.id, "name": u.name, "symbol": u.symbol} for u in db.scalars(
            select(Unit).join(UnitGroup, UnitGroup.id == Unit.group_id).where(
                Unit.archive_state == "ACTIVE", UnitGroup.archive_state == "ACTIVE",
            ).order_by(Unit.name)
        )],
        "metka": [{"id": row.id, "name": row.name} for row in db.scalars(select(WorkType).order_by(WorkType.name))],
    })


@router.get("/{identifier}")
def get_record(identifier: str, db: Db, _: Viewer):
    def operation():
        row = get_work(db, identifier)
        return _records(db, identifier=row.id)[0]
    return translated(db, operation)


@router.post("", status_code=201)
def post_record(body: WorkCreate, db: Db, user: Editor):
    def operation():
        row = save_work(db, user, body.model_dump())
        result = _records(db, identifier=row.id)[0]
        db.commit()
        return result
    return translated(db, operation)


@router.put("/{identifier}")
def put_record(identifier: str, body: WorkUpdate, db: Db, user: Editor):
    def operation():
        row = save_work(db, user, body.model_dump(exclude={"expected_version"}), identifier=identifier,
                        version=body.expected_version)
        result = _records(db, identifier=row.id)[0]
        db.commit()
        return result
    return translated(db, operation)
