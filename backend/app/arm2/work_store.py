"""ARM2 WORK validation and the shared SAVE entry points."""

from sqlalchemy import select, text

from app.arm2.contract_models import RateTerms
from app.arm2.ids import next_id
from app.arm2.object_registry import OBJECT_REGISTRY, ObjectReference
from app.arm2.object_save import (
    ObjectNotFoundError,
    ObjectVersionConflictError,
    SaveContext,
    create_object,
    update_object,
)
from app.arm2.unit_models import Unit, UnitGroup
from app.arm2.work_models import Work
from app.models import WorkType

_FIELDS = ("name", "short_name", "description", "unit_id", "parent_id", "metka_work_type_id", "archive_state")


def lock_work_catalog(db):
    # The catalog has no outside writer. Serialize existing-parent walks and new edges.
    db.execute(text("SELECT pg_advisory_xact_lock(850910022)"))
    db.execute(text("LOCK TABLE arm2_works IN ROW EXCLUSIVE MODE"))


def get_work(db, identifier, *, lock=False):
    OBJECT_REGISTRY.require("WORK").validate_id(identifier)
    row = db.get(Work, identifier, with_for_update=lock, populate_existing=lock)
    if row is None:
        raise ObjectNotFoundError("Вид работы не найден")
    return row


def _reference_rules(db, record, values):
    lock_work_catalog(db)
    refs = []
    unit_id = values["unit_id"]
    if record is not None and record.unit_id != unit_id and db.scalar(
        select(RateTerms.id).where(RateTerms.work_id == record.id).limit(1),
    ):
        raise ObjectVersionConflictError("Единицу вида работ, уже использованного в договоре, изменить нельзя")
    if unit_id is not None:
        OBJECT_REGISTRY.require("UNIT").validate_id(unit_id)
        unit = db.scalar(select(Unit).where(Unit.id == unit_id).with_for_update(read=True, key_share=True))
        if unit is None:
            raise ObjectNotFoundError("Единица измерения не найдена")
        if record is None or record.unit_id != unit_id:
            group = db.get(UnitGroup, unit.group_id, with_for_update={"read": True})
            if unit.archive_state != "ACTIVE" or group.archive_state != "ACTIVE":
                raise ValueError("Для нового назначения выберите действующую единицу")
        refs.append(ObjectReference("UNIT", unit_id, "unit_id"))
    parent_id = values["parent_id"]
    if parent_id is not None:
        parent = get_work(db, parent_id)
        if (record is None or record.parent_id != parent_id) and parent.archive_state == "ARCHIVED":
            raise ValueError("Для нового назначения выберите действующий родительский вид")
        seen = {record.id} if record else set()
        ancestor = parent
        while ancestor is not None:
            if ancestor.id in seen:
                raise ObjectVersionConflictError("Родительская связь образует цикл")
            seen.add(ancestor.id)
            ancestor = get_work(db, ancestor.parent_id) if ancestor.parent_id else None
        refs.append(ObjectReference("WORK", parent_id, "parent_id"))
    metka_id = values["metka_work_type_id"]
    if metka_id is not None:
        if parent_id is not None:
            raise ValueError("Связь с Меткой назначается основному виду работы")
        if not 0 < metka_id <= 2147483647:
            raise ValueError("Некорректная ссылка на вид работы Метки")
        if db.scalar(select(WorkType.id).where(WorkType.id == metka_id).with_for_update(read=True, key_share=True)) is None:
            raise ObjectNotFoundError("Вид работы Метки не найден")
    return tuple(refs)


class WorkAdapter:
    def normalize(self, values):
        result = dict(values)
        for key in ("name", "short_name", "description"):
            value = values[key]
            if value is not None:
                if "\x00" in value:
                    raise ValueError("Текст содержит недопустимый символ")
                result[key] = value.strip() or None
        if not result["name"] or len(result["name"]) > 500:
            raise ValueError("Укажите название вида работы длиной до 500 символов")
        if result["short_name"] and len(result["short_name"]) > 200:
            raise ValueError("Сократите краткое название до 200 символов")
        if result["archive_state"] not in {"ACTIVE", "ARCHIVED"}:
            raise ValueError("Выберите допустимое состояние вида работы")
        return result

    def create_record(self, db, values):
        row = Work(id=next_id(db, "WORK"), **values)
        db.add(row)
        db.flush()
        return row

    def lock_record(self, db, object_id):
        lock_work_catalog(db)
        return get_work(db, object_id, lock=True)

    def apply(self, record, values):
        for key in _FIELDS:
            setattr(record, key, values[key])


ADAPTER = WorkAdapter()


def register_work_adapter(registry):
    registry.attach_adapter("WORK", ADAPTER, reference_rules=(_reference_rules,))


def save_work(db, user, values, *, identifier=None, version=None, correlation_id=None):
    context = SaveContext("HUMAN", str(user.id), "arm2-works", correlation_id)
    if identifier is None:
        return create_object(db, object_type="WORK", values=values, principal=user, context=context).record
    return update_object(db, object_type="WORK", object_id=identifier, expected_version=version,
                         values=values, principal=user, context=context, partial=True).record
