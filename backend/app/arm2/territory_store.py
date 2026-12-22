"""Temporal rules and SAVE adapters for the ARM2 geography directory."""

from datetime import date
from functools import partial

from sqlalchemy import select, text

from app.arm2.ids import next_id
from app.arm2.object_registry import OBJECT_REGISTRY, ObjectReference
from app.arm2.object_save import (
    ObjectNotFoundError,
    ObjectVersionConflictError,
    SaveContext,
    create_object,
    update_object,
)
from app.arm2.territory_models import (
    Cell,
    CellTerritoryPeriod,
    CellWialonPeriod,
    Territory,
    TerritoryDistrictPeriod,
    period_snapshot,
)
from app.models import District

MODELS = {"TERR": Territory, "CELL": Cell}
PERIODS = {
    "district_periods": (TerritoryDistrictPeriod, ("district_id",)),
    "territory_periods": (CellTerritoryPeriod, ("territory_id",)),
    "wialon_periods": (CellWialonPeriod, ("resource_id", "zone_id")),
}
FIELDS = {
    "TERR": ("district_periods",),
    "CELL": ("territory_periods", "wialon_periods"),
}


def lock_writes(db):
    # Serializes cross-owner interval checks. Acquire before reading any mutable geography.
    db.execute(text("SELECT pg_advisory_xact_lock(850910021)"))
    names = sorted(model.__tablename__ for model in (*MODELS.values(), *(spec[0] for spec in PERIODS.values())))
    db.execute(text("LOCK TABLE " + ", ".join(names) + " IN ROW EXCLUSIVE MODE"))


def get(db, kind, identifier, *, lock=False):
    OBJECT_REGISTRY.require(kind).validate_id(identifier)
    record = db.get(MODELS[kind], identifier, with_for_update=lock, populate_existing=lock)
    if record is None:
        raise ObjectNotFoundError("Запись географии не найдена")
    return record


def _interval(value):
    return value["valid_from"], value["valid_to"]


def _within(child, parent):
    start, end = child
    lower, upper = parent
    return lower <= start and (upper is None or end is not None and end <= upper)


def _overlap(first, second):
    start, end = first
    other_start, other_end = second
    return (end is None or other_start < end) and (other_end is None or start < other_end)


def _validate_bounds(start, end):
    if end is not None and start >= end:
        raise ValueError("Конец периода должен быть позже начала")


def _reference_rules(kind, db, current, values):
    lifetime = _interval(values)
    references = []
    for field in FIELDS[kind]:
        model, keys = PERIODS[field]
        owner = model.territory_id if kind == "TERR" else model.cell_id
        for period in values[field]:
            interval = _interval(period)
            if not _within(interval, lifetime):
                raise ValueError("Связь выходит за срок действия записи")
            if field == "territory_periods":
                territory = get(db, "TERR", period["territory_id"])
                if not _within(interval, (territory.valid_from, territory.valid_to)):
                    raise ValueError("Принадлежность выходит за срок действия территории")
                references.append(ObjectReference("TERR", territory.id, f"territory_periods/{period['valid_from']}"))
            if field == "district_periods":
                district = db.scalar(select(District.id).where(District.id == period["district_id"])
                                     .with_for_update(read=True, key_share=True))
                if district is None:
                    raise ObjectNotFoundError(f"Микрорайон District #{period['district_id']} не найден")
            if field != "territory_periods":
                query = select(model).where(*(getattr(model, key) == period[key] for key in keys))
                if current is not None:
                    query = query.where(owner != current.id)
                if any(_overlap(interval, (row.valid_from, row.valid_to)) for row in db.scalars(query)):
                    raise ObjectVersionConflictError("Район или зона Wialon уже назначены на этот период")
    if kind == "CELL":
        periods = values["territory_periods"]
        if (not periods or periods[0]["valid_from"] != lifetime[0] or periods[-1]["valid_to"] != lifetime[1]
                or any(first["valid_to"] != second["valid_from"] for first, second in zip(periods, periods[1:], strict=False))):
            raise ValueError("Клетка должна принадлежать одной территории на протяжении всего срока действия")
    elif current is not None:
        memberships = db.scalars(select(CellTerritoryPeriod).where(CellTerritoryPeriod.territory_id == current.id))
        if any(not _within((row.valid_from, row.valid_to), lifetime) for row in memberships):
            raise ObjectVersionConflictError("Сначала завершите принадлежность клеток территории")
    return tuple(references)


class GeographyAdapter:
    def __init__(self, kind):
        self.kind = kind
        self.model = MODELS[kind]

    def normalize(self, values):
        result = dict(values)
        for key in ("name", "description", "source_id", "address_description"):
            if key in result and result[key] is not None:
                result[key] = result[key].strip() or None
                if result[key] is not None and "\x00" in result[key]:
                    raise ValueError("Текст содержит недопустимый символ")
        if not result["name"]:
            raise ValueError("Укажите название")
        result["valid_from"] = date.fromisoformat(result["valid_from"])
        result["valid_to"] = date.fromisoformat(result["valid_to"]) if result["valid_to"] else None
        _validate_bounds(*_interval(result))
        if result["state"] not in {"ACTIVE", "ARCHIVED"} or (result["state"] == "ARCHIVED" and result["valid_to"] is None):
            raise ValueError("Для архива укажите дату окончания")
        for field in FIELDS[self.kind]:
            keys = PERIODS[field][1]
            periods = []
            for item in result[field]:
                if set(item) != {*keys, "valid_from", "valid_to"}:
                    raise ValueError("Некорректный состав периода")
                start = date.fromisoformat(item["valid_from"])
                end = date.fromisoformat(item["valid_to"]) if item["valid_to"] is not None else None
                _validate_bounds(start, end)
                periods.append({**item, "valid_from": start, "valid_to": end})
            periods.sort(key=lambda row: (row["valid_from"], *(row[key] for key in keys)))
            for index, period in enumerate(periods):
                if any(_overlap(_interval(period), _interval(other)) for other in periods[:index]
                       if field != "district_periods" or period["district_id"] == other["district_id"]):
                    raise ValueError("Периоды связи пересекаются")
            result[field] = periods
        return result

    def create_record(self, db, values):
        row = self.model(id=next_id(db, self.kind), version=1)
        self.apply(row, values)
        db.add(row)
        db.flush()
        return row

    def lock_record(self, db, object_id):
        return get(db, self.kind, object_id, lock=True)

    def apply(self, record, values):
        if record.id is not None and record.version is not None and record.name is not None:
            if record.source_id != values["source_id"]:
                raise ValueError("Исходный идентификатор неизменяем")
        for key, value in values.items():
            if key not in PERIODS:
                setattr(record, key, value)
                continue
            model, target_keys = PERIODS[key]
            existing = {(row.valid_from, *(getattr(row, field) for field in target_keys)): row
                        for row in getattr(record, key)}
            for item in value:
                prior = existing.pop((item["valid_from"], *(item[field] for field in target_keys)), None)
                if prior is None:
                    getattr(record, key).append(model(**item))
                elif prior.valid_to != item["valid_to"]:
                    if prior.valid_to is not None:
                        raise ValueError("Закрытый период связи неизменяем")
                    prior.valid_to = item["valid_to"]
            if existing:
                raise ValueError("Удалять периоды связи через карточку нельзя")


ADAPTERS = {kind: GeographyAdapter(kind) for kind in MODELS}
REFERENCE_RULES = {kind: partial(_reference_rules, kind) for kind in MODELS}


def register_territory_adapters(registry):
    for kind, adapter in ADAPTERS.items():
        registry.attach_adapter(kind, adapter, reference_rules=(REFERENCE_RULES[kind],))


def snapshot(kind, row):
    return {
        "id": row.id, "name": row.name, "description": row.description, "source_id": row.source_id,
        "display_order": row.display_order, "state": row.state, "version": row.version,
        "valid_from": row.valid_from.isoformat(), "valid_to": row.valid_to.isoformat() if row.valid_to else None,
        "created_at": row.created_at.isoformat(),
        **({"address_description": row.address_description} if kind == "CELL" else {}),
        **{field: period_snapshot(getattr(row, field), *PERIODS[field][1]) for field in FIELDS[kind]},
    }


def create(db, user, kind, values, links, *, source_id=None, context=None):
    lock_writes(db)
    interval = {key: values[key] for key in ("valid_from", "valid_to")}
    periods = {field: [{**target, **interval} for target in links.get(field, [])] for field in FIELDS[kind]}
    return create_object(
        db, object_type=kind, principal=user, context=context or SaveContext("HUMAN", str(user.id), "arm2-geography"),
        values={**values, "source_id": source_id, **periods},
    ).record


def _replace_links(current, field, targets, effective, end, object_start):
    keys = PERIODS[field][1]
    result = [dict(period) for period in current]
    active = [p for p in result if p["valid_from"] <= effective and (p["valid_to"] is None or effective < p["valid_to"])]
    desired = {tuple(target[key] for key in keys): target for target in targets}
    existing = {tuple(period[key] for key in keys): period for period in active}
    if set(existing) == set(desired):
        return result
    if effective < object_start or end is not None and effective >= end:
        raise ValueError("Дата изменения вне срока действия записи")
    for identity, period in existing.items():
        if identity not in desired:
            if period["valid_to"] is not None or period["valid_from"] == effective:
                raise ValueError("Для изменения требуется дата после начала незакрытого периода")
            period["valid_to"] = effective
    for identity, target in desired.items():
        if identity not in existing:
            result.append({**target, "valid_from": effective, "valid_to": end})
    return result


def edit(db, user, kind, identifier, version, values, links, *, confirmed=False, effective=None):
    lock_writes(db)
    row = get(db, kind, identifier, lock=True)
    before = snapshot(kind, row)
    candidate = {**{key: value for key, value in before.items() if key not in {"id", "version", "created_at"}}, **values}
    new_end = candidate["valid_to"]
    if links or new_end != before["valid_to"] or candidate["state"] != before["state"]:
        if not confirmed or effective is None:
            raise ValueError("Подтвердите изменение и укажите дату действия")
    if candidate["state"] == "ARCHIVED" and before["state"] != "ARCHIVED" and new_end != effective:
        raise ValueError("Дата окончания должна совпадать с датой архивирования")
    if new_end != before["valid_to"] and new_end != effective:
        raise ValueError("Дата окончания должна совпадать с датой действия")
    for field in FIELDS[kind]:
        periods = candidate[field]
        if field in links:
            periods = _replace_links(periods, field, links[field], effective, new_end, candidate["valid_from"])
        if new_end is not None and new_end != before["valid_to"]:
            for period in periods:
                if period["valid_to"] is None and period["valid_from"] < new_end:
                    period["valid_to"] = new_end
        candidate[field] = periods
    return update_object(
        db, object_type=kind, object_id=identifier, expected_version=version, values=candidate, principal=user,
        context=SaveContext("HUMAN", str(user.id), "arm2-geography"),
    ).record


def as_of(period, day):
    return period["valid_from"] <= day and (period["valid_to"] is None or day < period["valid_to"])
