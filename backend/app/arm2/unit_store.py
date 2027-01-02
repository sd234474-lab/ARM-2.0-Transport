"""Subject rules and orchestration for the ARM2 measurement directory."""

from decimal import Decimal, InvalidOperation
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.arm2.ids import next_id
from app.arm2.object_registry import ObjectReference, ObjectRegistry
from app.arm2.object_save import (
    ObjectNotFoundError,
    ObjectVersionConflictError,
    SaveContext,
    create_object,
    update_object,
)
from app.arm2.unit_models import Unit, UnitGroup
from app.models import User


def convert_quantity(quantity: Decimal, source: Unit, target: Unit) -> Fraction:
    """Convert exact decimals. A rational result also represents recurring decimals without rounding."""
    if source.group_id != target.group_id:
        raise ValueError("Пересчёт возможен только внутри одной группы единиц")
    if not quantity.is_finite():
        raise ValueError("Количество должно быть конечным числом")
    return Fraction(quantity) * Fraction(source.coefficient) / Fraction(target.coefficient)


def _required_text(value: str, message: str) -> str:
    value = value.strip()
    if not value or "\x00" in value:
        raise ValueError(message)
    return value


def _archive_state(value: str) -> str:
    if value not in {"ACTIVE", "ARCHIVED"}:
        raise ValueError("Выберите допустимое состояние архива")
    return value


def require_active_unit(db: Session, unit: Unit) -> None:
    group = db.get(UnitGroup, unit.group_id, with_for_update={"read": True})
    if group is None or group.archive_state != "ACTIVE" or unit.archive_state != "ACTIVE":
        raise ValueError("Для нового назначения выберите действующую единицу")


def _factor(value: str) -> str:
    try:
        number = Decimal(value.strip().replace(",", "."))
    except InvalidOperation as error:
        raise ValueError("Укажите положительный коэффициент пересчёта") from error
    if not number.is_finite() or number <= 0:
        raise ValueError("Коэффициент должен быть конечным числом больше нуля")
    # Reject exponents outside PostgreSQL NUMERIC before expanding them into text.
    if number.adjusted() > 131071 or number.as_tuple().exponent < -16383:
        raise ValueError("Коэффициент превышает допустимую точность")
    result = format(number, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def _group_reference(db: Session, current: UnitGroup | None, values: dict) -> tuple[ObjectReference, ...]:
    base_id = values["base_unit_id"]
    if current is None:
        # Creation reserves a fresh UNIT ID. The deferred FK resolves it before commit.
        if db.get(Unit, base_id) is not None:
            raise ValueError("Базовая единица создаётся вместе с новой группой")
    elif base_id != current.base_unit_id:
        raise ValueError("Базовую единицу группы нельзя заменить")
    return (ObjectReference("UNIT", base_id, "base_unit_id"),)


def _unit_reference(db: Session, current: Unit | None, values: dict) -> tuple[ObjectReference, ...]:
    group_id = values["group_id"]
    if current is not None and current.group_id != group_id:
        raise ValueError("Группу существующей единицы нельзя изменить")
    group = db.scalar(select(UnitGroup).where(UnitGroup.id == group_id).with_for_update(read=True, key_share=True))
    if group is None:
        raise ObjectNotFoundError("Группа единиц измерения не найдена")
    if current is None and group.archive_state != "ACTIVE":
        raise ValueError("Добавление единиц возможно только в действующую группу")
    if current is not None and current.id == group.base_unit_id and values["archive_state"] != "ACTIVE":
        raise ValueError("Базовая единица архивируется вместе с группой")
    if current is not None and Decimal(values["factor"]) != current.coefficient:
        if current.id == group.base_unit_id:
            raise ValueError("Коэффициент базовой единицы всегда равен 1")
        if _is_used(db, current):
            raise ObjectVersionConflictError("Коэффициент используемой единицы нельзя изменить")
    return (ObjectReference("UNIT-GRP", group_id, "group_id"),)


def _is_used(db: Session, unit: Unit) -> bool:
    from app.arm2 import deletion_relations as relations
    from app.arm2.deletion_history import historical_incoming

    models = relations.registered_models(relations.deletion_policies())
    return next(relations.incoming_foreign_keys(db, [unit], models), None) is not None or any(
        not reference.retired for reference in relations.incoming_logical(db, [unit])
    ) or historical_incoming(db, "UNIT", unit.id)


class GroupAdapter:
    def normalize(self, values):
        return {**values, "name": _required_text(values["name"], "Укажите наименование группы"),
                "archive_state": _archive_state(values["archive_state"])}

    def create_record(self, db, values):
        record = UnitGroup(id=next_id(db, "UNIT-GRP"), version=1, **values)
        db.add(record)
        db.flush()
        return record

    def lock_record(self, db, object_id):
        return db.get(UnitGroup, object_id, with_for_update=True, populate_existing=True)

    def apply(self, record, values):
        record.name = values["name"]
        record.archive_state = values["archive_state"]


class UnitAdapter:
    def normalize(self, values):
        return {
            **values,
            "name": _required_text(values["name"], "Укажите наименование единицы"),
            "symbol": _required_text(values["symbol"], "Укажите обозначение единицы"),
            "factor": _factor(values["factor"]),
            "archive_state": _archive_state(values["archive_state"]),
        }

    def create_record(self, db, values):
        # Only the transaction creating a group can see it before the reserved base exists.
        group = db.get(UnitGroup, values["group_id"])
        base_id = group.base_unit_id
        unit_id = base_id if db.get(Unit, base_id) is None else next_id(db, "UNIT")
        if unit_id == base_id and values["factor"] != "1":
            raise ValueError("Коэффициент базовой единицы всегда равен 1")
        record = Unit(id=unit_id, version=1, **values)
        db.add(record)
        db.flush()
        return record

    def lock_record(self, db, object_id):
        return db.get(Unit, object_id, with_for_update=True, populate_existing=True)

    def apply(self, record, values):
        record.name = values["name"]
        record.symbol = values["symbol"]
        record.factor = values["factor"]
        record.archive_state = values["archive_state"]


GROUP_ADAPTER = GroupAdapter()
UNIT_ADAPTER = UnitAdapter()


def register_unit_adapters(registry: ObjectRegistry) -> None:
    registry.attach_adapter("UNIT-GRP", GROUP_ADAPTER, reference_rules=(_group_reference,))
    registry.attach_adapter("UNIT", UNIT_ADAPTER, reference_rules=(_unit_reference,))


def _context(user: User) -> SaveContext:
    return SaveContext("HUMAN", str(user.id), "arm2-api-units")


def create_group(db: Session, user: User, name: str, base_name: str, base_symbol: str) -> tuple[UnitGroup, Unit]:
    context = _context(user)
    with db.begin_nested():
        base_id = next_id(db, "UNIT")
        group = create_object(
            db, object_type="UNIT-GRP", principal=user, context=context,
            values={"name": name, "base_unit_id": base_id, "archive_state": "ACTIVE"},
        ).record
        base = create_object(
            db, object_type="UNIT", principal=user, context=context,
            values={"name": base_name, "symbol": base_symbol, "group_id": group.id, "factor": "1",
                    "archive_state": "ACTIVE"},
        ).record
    return group, base


def create_unit(db: Session, user: User, group_id: str, values: dict) -> Unit:
    return create_object(
        db, object_type="UNIT", principal=user, context=_context(user),
        values={**values, "group_id": group_id, "archive_state": "ACTIVE"},
    ).record


def rename_group(db: Session, user: User, group_id: str, expected_version: int, name: str, *,
                 archive_state: str | None = None) -> UnitGroup:
    values = {"name": name}
    if archive_state is not None:
        values["archive_state"] = archive_state
    return update_object(
        db, object_type="UNIT-GRP", object_id=group_id, expected_version=expected_version, values=values,
        principal=user, context=_context(user), partial=True,
    ).record


def edit_unit(db: Session, user: User, unit_id: str, expected_version: int, values: dict) -> Unit:
    if "factor" in values:
        from app.arm2 import deletion_relations as relations

        # Use the same lock order as DEL so registered physical and logical uses
        # cannot change between the dependency check and the update.
        models = relations.registered_models(relations.deletion_policies())
        relations.lock_writes(db, models)
    return update_object(
        db, object_type="UNIT", object_id=unit_id, expected_version=expected_version, values=values,
        principal=user, context=_context(user), partial=True,
    ).record
