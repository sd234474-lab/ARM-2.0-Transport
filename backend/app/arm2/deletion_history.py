"""Historical domain links for the shared physical deletion preflight."""

from sqlalchemy import and_, or_, select

from app.arm2.contract_schema import MODELS
from app.arm2.contract_store import REFERENCE_TYPES
from app.arm2.history_models import HistoryEvent
from app.arm2.history_store import fields_at_version

# Only persisted, typed relationship fields are evidence. Descriptions and
# unrelated text in the same history event never count as a link.
_FIELDS = {
    "CELL": {"territory_timeline": "TERR", "wialon_timeline": None},
    "TERR": {"district_timeline": None},
    "WORK": {"parent_id": "WORK", "unit_id": "UNIT", "metka_work_type_id": None},
    "UNIT": {"group_id": "UNIT-GRP"},
    "UNIT-GRP": {"base_unit_id": "UNIT"},
    **{kind: {**REFERENCE_TYPES[cls], **({"contract_id": "CONTRACT"} if "contract_id" in cls.__table__.c else {})}
       for kind, cls in MODELS.items()},
}
_FIELDS["CONTRACT-REV"]["basis_document_revision_id"] = "DOCUMENT-REV"


def _was_set(value):
    return value is not None and value != []


def _matches(kind, field, target, value):
    if field == "territory_timeline":
        return isinstance(value, list) and any(
            isinstance(link, dict) and (kind, link.get("territory_id")) == target for link in value
        )
    return isinstance(value, str) and (kind, value) == target


def _incoming_filters(target):
    kind, identifier = target
    for source_type, fields in _FIELDS.items():
        for field, referenced_type in fields.items():
            if referenced_type != kind:
                continue
            value = [{"territory_id": identifier}] if field == "territory_timeline" else identifier
            conditions = [HistoryEvent.changes.contains({field: {side: value}}) for side in ("before", "after")]
            conditions.append(HistoryEvent.related_objects.contains([
                {"object_type": kind, "object_id": identifier, "relation": field},
            ]))
            yield and_(HistoryEvent.object_type == source_type, or_(*conditions))


def historical_incoming(db, kind, identifier):
    filters = tuple(_incoming_filters((kind, identifier)))
    if not filters:
        return False
    return db.scalar(select(HistoryEvent.event_id).where(
        HistoryEvent.operation.in_(("CREATED", "UPDATED")), or_(*filters),
    ).limit(1)) is not None


def _entries(db, target):
    kind, identifier = target
    own = and_(HistoryEvent.object_type == kind, HistoryEvent.object_id == identifier) if kind in _FIELDS else None
    filters = tuple(_incoming_filters(target)) + ((own,) if own is not None else ())
    if filters:
        yield from db.scalars(select(HistoryEvent).where(
            HistoryEvent.operation.in_(("CREATED", "UPDATED")), or_(*filters),
        ).order_by(HistoryEvent.event_id).execution_options(yield_per=100))


def blockers(db, kind, row):
    """Treat a selected batch as unrelated to the proof that a link ever existed."""
    target = (kind, row.id)
    outgoing = _FIELDS.get(kind)
    if outgoing is None and kind not in {"DOCUMENT", "DOCUMENT-REV"}:
        return
    if outgoing is not None:
        witnessed = fields_at_version(db, kind, row.id, row.version, outgoing)
        current = {key: getattr(row, key) for key in outgoing}
        if witnessed != current:
            yield "Полнота истории связей записи не подтверждена"
            return
        if any(_was_set(value) for value in current.values()):
            yield "У записи есть сохранённая предметная связь"
            return
    for event in _entries(db, target):
        source = (event.object_type, event.object_id)
        fields = _FIELDS[event.object_type]
        for field in fields.keys() & event.changes.keys():
            change = event.changes[field]
            if not isinstance(change, dict) or set(change) != {"before", "after"}:
                if source == target:
                    yield "История связей записи содержит непроверенное изменение"
                    return
                continue
            if (source == target and any(_was_set(value) for value in change.values())
                    or fields[field] is not None and any(
                        _matches(fields[field], field, target, value) for value in change.values()
                    )):
                yield "Запись участвует в сохранённой истории предметных связей"
                return
        for relation in event.related_objects:
            if (isinstance(relation, dict) and fields.get(relation.get("relation")) == kind
                    and (relation.get("object_type"), relation.get("object_id")) == target):
                yield "Запись участвует в сохранённой истории предметных связей"
                return
