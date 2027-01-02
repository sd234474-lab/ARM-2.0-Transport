"""Confirm distribution of a physical quantity across the cells of a territory."""

from datetime import UTC, datetime
from fractions import Fraction
from uuid import uuid4

from sqlalchemy import select

from app.arm2 import contract_models as model
from app.arm2 import contract_store as store
from app.arm2.contract_calc import Condition, Period, applicable, applicable_period, distribute, exact
from app.arm2.object_save import ObjectAuthorizationError, ObjectNotFoundError, SaveContext, update_object
from app.arm2.territory_models import Cell, CellTerritoryPeriod, Territory
from app.models import User
from app.permissions import Permission, has_permission


def _window(row):
    return Period(row.valid_from, row.valid_to)


def _records(db, contract, version):
    if version.valid_from is None:
        raise ValueError("Укажите начало применимости распределения")
    period = _window(version)
    if not version.basis_ids or len(set(version.basis_ids)) != len(version.basis_ids):
        raise ValueError("Выберите неповторяющиеся основания распределения")
    links = set(db.scalars(select(model.CellVersionBasis.op_value_id).where(
        model.CellVersionBasis.version_id == version.id,
    )))
    if links != set(version.basis_ids):
        raise ValueError("Состав документального основания распределения не подтверждён")
    amounts = db.scalars(select(model.ContractOpValue).where(model.ContractOpValue.id.in_(links))).all()
    all_rows = db.execute(select(model.ContractOpValue, model.ContractRevision).join(
        model.ContractRevision, model.ContractRevision.id == model.ContractOpValue.revision_id,
    ).where(model.ContractOpValue.op_id == version.op_id,
            model.ContractRevision.state.in_(("APPROVED", "HISTORICAL")))).all()
    conditions = [Condition(row.id, row.op_id, row.area_id, _window(row), rev.effective_from, rev.approved_at,
                            rev.basis_document_revision_id, row.supersedes_id) for row, rev in all_rows]
    if len(amounts) > 1 and not version.notes:
        raise ValueError("Обоснуйте объединение исходных показателей")
    areas = set()
    for value in amounts:
        area = db.get(model.ContractArea, value.area_id)
        if (value.op_id != version.op_id or value.contract_id != contract.id or area is None
                or area.territory_id != version.territory_id or value.value is None or value.area_id in areas):
            raise ValueError("Показатель или область исходного объёма не соответствует распределению")
        areas.add(value.area_id)
        known_at = version.approved_at or datetime.now(UTC)
        segments = applicable_period(conditions, version.op_id, period, known_at.date(), area=value.area_id,
                                     known_at=known_at)
        if any(condition.id != value.id for _, condition in segments):
            raise ValueError("Исходный показатель применим только к части периода распределения")
    return period, sum((exact(row.value) for row in amounts), Fraction(0))


def _eligible_cells(db, version, period):
    # Geography uses the same table locks as DEL when modifying relationship periods.
    members = db.execute(select(CellTerritoryPeriod, Cell).join(Cell, Cell.id == CellTerritoryPeriod.cell_id).where(
        CellTerritoryPeriod.territory_id == version.territory_id,
        CellTerritoryPeriod.valid_to.is_(None) | (CellTerritoryPeriod.valid_to > period.start),
        True if period.end is None else CellTerritoryPeriod.valid_from < period.end,
    ).order_by(CellTerritoryPeriod.valid_from)).all()
    by_cell = {}
    for link, cell in members:
        if not _window(cell).covers(period):
            raise ValueError("Период распределения пересекает изменение состава клеток")
        by_cell.setdefault(cell.id, []).append(_window(link))
    for periods in by_cell.values():
        covered_start = periods[0].start
        covered_end = periods[0].end
        for item in periods[1:]:
            if covered_end != item.start:
                raise ValueError("Период распределения пересекает изменение состава клеток")
            covered_end = item.end
        if not Period(covered_start, covered_end).covers(period):
            raise ValueError("Период распределения пересекает изменение состава клеток")
    return set(by_cell)


def _measure(item, method):
    share = item.numerator is not None and item.denominator is not None
    if method == "SHARES" and share and item.volume is None and item.denominator > 0:
        return Fraction(item.numerator, item.denominator)
    if method == "PHYSICAL" and not share and item.volume is not None:
        return exact(item.volume)
    if method == "EVEN" and not share and item.volume is None:
        return Fraction(0)
    raise ValueError("Заполнение клетки не соответствует способу распределения")


def projection(db, contract, version):
    period, basis = _records(db, contract, version)
    territory = db.get(Territory, version.territory_id)
    if territory is None or not _window(territory).covers(period):
        raise ValueError("Территория действует только в части периода распределения")
    cells = _eligible_cells(db, version, period)
    items = list(db.scalars(select(model.ContractCellItem).where(model.ContractCellItem.version_id == version.id)))
    quantities = {item.cell_id: _measure(item, version.method) for item in items}
    complete = version.coverage == "COMPLETE"
    if quantities.keys() - cells or (complete and quantities.keys() != cells):
        raise ValueError("Проверьте соответствие клеток составу территории и заявленному охвату")
    output, rest = distribute(basis, quantities, version.method, complete, eligible_cells=len(cells))
    return {"basis": basis, "remaining": rest, "items": output, "complete": complete, "eligible_count": len(cells)}


def _area_scopes(db, versions):
    ids = {key for row in versions for key in row.basis_ids}
    areas = dict(db.execute(select(model.ContractOpValue.id, model.ContractOpValue.area_id).where(
        model.ContractOpValue.id.in_(ids)
    )).all())
    if set(areas) != ids or any(not row.basis_ids for row in versions):
        raise ValueError("Не установлена договорная территория распределения")
    return {row.id: frozenset(areas[key] for key in row.basis_ids) for row in versions}


def _same_scope(db, candidates, version):
    scopes = _area_scopes(db, [*candidates, version])
    target = scopes[version.id]
    for row in candidates:
        if scopes[row.id] != target and (version.supersedes_id == row.id or (
            scopes[row.id] & target and (_window(row).contains(version.valid_from)
                                         or _window(version).contains(row.valid_from))
        )):
            raise ValueError("Распределения имеют несовместимый состав договорных территорий")
    return [row for row in candidates if scopes[row.id] == target]


def version_at(db, op_id, territory_id, day, calculation_date, *, known_at=None, area_id=None):
    rows = db.scalars(select(model.ContractCellVersion).where(
        model.ContractCellVersion.op_id == op_id, model.ContractCellVersion.territory_id == territory_id,
        model.ContractCellVersion.state.in_(("APPROVED", "HISTORICAL")),
    )).all()
    if area_id is not None:
        scopes = _area_scopes(db, rows)
        rows = [row for row in rows if area_id in scopes[row.id]]
    conditions = [
        Condition(row.id, row.op_id, row.territory_id, _window(row), row.valid_from,
                  row.approved_at, row.source_locator, row.supersedes_id)
        for row in rows
    ]
    witness = applicable(conditions, op_id, day, calculation_date, area=territory_id, known_at=known_at)
    return next(row for row in rows if row.id == witness.id)


def save_distribution(db, user, contract_id, contract_version, values, basis_ids, items):
    from app.arm2.deletion_relations import deletion_policies, lock_writes, registered_models

    store.lock_contract_writes(db)
    lock_writes(db, registered_models(deletion_policies()))
    contract = store.get(db, "CONTRACT", contract_id, write=True)
    store.check_version(contract, contract_version)
    if contract.archive_state != "ACTIVE" or contract.kind != "MK":
        raise ValueError("Распределение относится к действующему муниципальному контракту")
    if len(set(basis_ids)) != len(basis_ids):
        raise ValueError("Исходный показатель указан несколько раз")
    correlation = str(uuid4())
    context = SaveContext("HUMAN", str(user.id), "arm2-contracts", correlation)
    with db.begin_nested():
        version = store.save(db, user, "CONTRACT-CELL-VER", {**values, "contract_id": contract_id},
                             correlation_id=correlation)
        for basis_id in basis_ids:
            store.get(db, "CONTRACT-OP-VALUE", basis_id)
            db.add(model.CellVersionBasis(version_id=version.id, op_value_id=basis_id))
        for item in items:
            store.save(db, user, "CONTRACT-CELL-ITEM", {**item, "version_id": version.id}, correlation_id=correlation)
        db.flush()
        update_object(db, object_type="CONTRACT-CELL-VER", object_id=version.id, expected_version=version.version,
                      values={}, principal=user, context=context, partial=True, server_values={"basis_ids": basis_ids})
        result = projection(db, contract, version)
        store.advance_contract(db, user, contract, correlation)
    return contract, version, result


def confirm(db, user, contract_id, version_id, expected_version, contract_version):
    from app.arm2.deletion_relations import deletion_policies, lock_writes, registered_models

    store.lock_contract_writes(db)
    lock_writes(db, registered_models(deletion_policies()))
    principal = db.get(User, user.id, populate_existing=True)
    if principal is None or not principal.active or principal.deleted_at or not has_permission(
        principal, Permission.ARM2_CONTRACT_APPROVE,
    ):
        raise ObjectAuthorizationError("Нет права утверждать распределение")
    contract = store.get(db, "CONTRACT", contract_id, write=True)
    version = store.get(db, "CONTRACT-CELL-VER", version_id, write=True)
    if version.contract_id != contract_id:
        raise ObjectNotFoundError("Версия распределения не найдена")
    store.check_version(contract, contract_version)
    store.check_version(version, expected_version)
    if contract.archive_state != "ACTIVE" or version.state != "DRAFT":
        raise ValueError("Утвердить можно только черновик действующего договора")
    result = projection(db, contract, version)
    now = datetime.now(UTC)
    candidates = list(db.scalars(select(model.ContractCellVersion).where(
        model.ContractCellVersion.op_id == version.op_id, model.ContractCellVersion.territory_id == version.territory_id,
        model.ContractCellVersion.state.in_(("APPROVED", "HISTORICAL")),
    )))
    candidates = _same_scope(db, candidates, version)
    rows = [Condition(row.id, row.op_id, row.territory_id, _window(row), row.valid_from,
                      row.approved_at or now, row.source_locator, row.supersedes_id) for row in [*candidates, version]]
    applicable_period(rows, version.op_id, _window(version), max(now.date(), version.valid_from), area=version.territory_id)
    correlation = str(uuid4())
    context = SaveContext("HUMAN", str(user.id), "arm2-contracts", correlation)
    with db.begin_nested():
        update_object(db, object_type="CONTRACT-CELL-VER", object_id=version.id, expected_version=version.version,
                      values={}, principal=user, context=context, partial=True,
                      server_values={"state": "APPROVED", "approved_at": now})
        store.advance_contract(db, user, contract, correlation)
    return contract, version, result
