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
_FIELDS["CONTRACT-CELL-VER"]["basis_ids"] = "CONTRACT-OP-VALUE"
_TERMS = {
    "stages": {"stage_id": "CONTRACT-STAGE"},
    "areas": {"area_id": "CONTRACT-AREA"},
    "rates": {"rc_id": "CONTRACT-RC", "work_id": "WORK", "unit_id": "UNIT", "area_id": "CONTRACT-AREA"},
    "allocations": {"allocation_id": "CONTRACT-ALLOC", "area_id": "CONTRACT-AREA"},
}
_OPERANDS = {"op_id": "CONTRACT-OP", "rc_id": "CONTRACT-RC", "area_id": "CONTRACT-AREA"}


def _was_set(value):
    return value is not None and value != []


def _matches(kind, field, target, value):
    if field == "basis_ids":
        return isinstance(value, list) and kind == target[0] and target[1] in value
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
            value = ([{"territory_id": identifier}] if field == "territory_timeline"
                     else [identifier] if field == "basis_ids" else identifier)
            conditions = [HistoryEvent.changes.contains({field: {side: value}}) for side in ("before", "after")]
            conditions.append(HistoryEvent.related_objects.contains([
                {"object_type": kind, "object_id": identifier, "relation": field},
            ]))
            yield and_(HistoryEvent.object_type == source_type, or_(*conditions))
    for group, fields in _TERMS.items():
        patterns = [{"group": group, field: identifier} for field, referenced in fields.items() if referenced == kind]
        if group == "rates":
            patterns.extend({"group": group, "operands": [{field: identifier}]}
                            for field, referenced in _OPERANDS.items() if referenced == kind)
        if patterns:
            yield and_(HistoryEvent.object_type == "CONTRACT-REV", or_(*[
                HistoryEvent.changes.contains({"authored_conditions": {side: [pattern]}})
                for side in ("before", "after") for pattern in patterns
            ]))
    if kind == "CONTRACT":
        yield and_(HistoryEvent.object_type == "DOCUMENT", or_(*[
            HistoryEvent.related_objects.contains([{
                "relation": relation, "object_type": kind, "object_id": identifier,
            }]) for relation in ("document_parent", "document_parent_from", "document_parent_to")
        ]))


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


def _condition_references(value):
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            for field, kind in _TERMS.get(item.get("group"), {}).items():
                yield kind, item.get(field)
            if item.get("group") == "rates" and isinstance(item.get("operands"), list):
                for operand in item["operands"]:
                    if isinstance(operand, dict):
                        yield from ((kind, operand.get(field)) for field, kind in _OPERANDS.items())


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
        fields = _FIELDS.get(event.object_type, {})
        authored = event.changes.get("authored_conditions")
        if event.object_type == "CONTRACT-REV" and isinstance(authored, dict) and any(
            target in _condition_references(items) for items in authored.values()
        ):
            yield "Запись участвует в сохранённой истории условий договора"
            return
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
            if not isinstance(relation, dict) or (relation.get("object_type"), relation.get("object_id")) != target:
                continue
            relation_type = relation.get("relation")
            contract_document = (event.object_type == "DOCUMENT" and kind == "CONTRACT"
                                 and relation_type in {"document_parent", "document_parent_from", "document_parent_to"})
            if fields.get(relation_type) == kind or contract_document:
                yield "Запись участвует в сохранённой истории предметных связей"
                return
