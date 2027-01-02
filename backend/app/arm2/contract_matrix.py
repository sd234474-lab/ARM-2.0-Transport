"""Read-only projections for one contract revision. No implicit geographic joins."""

import re
from collections import defaultdict
from datetime import UTC, datetime
from fractions import Fraction

from sqlalchemy import select

from app.arm2 import contract_cells, contract_terms
from app.arm2 import contract_models as m
from app.arm2.contract_calc import exact
from app.arm2.object_save import ObjectAuthorizationError, ObjectNotFoundError
from app.arm2.territory_models import Cell
from app.arm2.unit_models import Unit
from app.arm2.work_models import Work
from app.permissions import Permission, has_permission


def _order(label):
    return [int(s) if s.isdigit() else s for s in re.split(r"([0-9]+)", label or "")]


def _pick(section, entries, revision, day):
    pairs = contract_terms.condition_entries(section, entries, pending_at=datetime.now(UTC))
    return contract_terms._pick(pairs, day, revision.effective_from or day)


def _for_day(db, contract, revision, day):
    history = contract_terms.timeline(db, contract.id, revision, {"areas", "quantities"})
    areas = {r.area_id for r in _pick("areas", history["areas"], revision, day)}
    values = _pick("quantities", history["quantities"], revision, day)
    return areas, [q for q in values if q.area_id in areas]


def _appendix_order(areas, values):
    # The territory register can have a different order than the OP appendix.
    # Trust column references only for a complete, unambiguous mapping.
    columns = defaultdict(set)
    for value in values:
        match = re.search(r"!\$?([A-Z]+)\$?[0-9]+$", value.source_locator)
        if match:
            columns[value.area_id].add(match[1])
    if all(len(columns[a.id]) == 1 for a in areas):
        names = {a.id: next(iter(columns[a.id])) for a in areas}
        if len(set(names.values())) == len(areas):
            return sorted(areas, key=lambda a: (len(names[a.id]), names[a.id]))
    return sorted(areas, key=lambda a: _order(a.source_locator))


def matrix(db, user, contract, revision, day):
    day = day or revision.effective_from or contract.service_from
    if not day:
        raise ValueError("Укажите дату применимости")
    ids, values = _for_day(db, contract, revision, day)
    areas = db.scalars(select(m.ContractArea).where(
        m.ContractArea.contract_id == contract.id, m.ContractArea.id.in_(ids)
    ).order_by(m.ContractArea.id)).all()
    groups = defaultdict(dict)
    printed = defaultdict(set)
    totals = defaultdict(Fraction)
    for value in values:
        if value.printed_total is not None:
            printed[value.op_id].add(exact(value.printed_total))
        if value.value is not None:
            totals[value.op_id] += exact(value.value)
        groups[value.op_id][value.area_id] = {
            "id": value.id, "value": format(value.value, "f") if value.value is not None else None,
            "from": value.valid_from, "to": value.valid_to,
        }
    ops = db.scalars(select(m.ContractOp).where(
        m.ContractOp.contract_id == contract.id, m.ContractOp.id.in_(groups.keys())
    ).order_by(m.ContractOp.id)).all()
    units = {}
    if has_permission(user, Permission.ARM2_UNIT_VIEW):
        units = dict(db.execute(select(Unit.id, Unit.symbol).where(Unit.id.in_({op.unit_id for op in ops}))).all())

    def comparison(key):
        # The imported printed_total may itself be the sum of areas. Without
        # independent provenance only surface conflicts, never self-verify.
        if len(printed[key]) != 1 or key not in totals:
            return None
        reference, = printed[key]
        if reference != totals[key]:
            return {"reference": str(reference), "delta": str(totals[key] - reference)}
        return None

    return {
        "day": day, "contract": contract.number or contract.name,
        "areas": [{"id": a.id, "name": a.source_name} for a in _appendix_order(areas, values)],
        "rows": [{"name": op.name, "position": op.appendix_no, "unit": units.get(op.unit_id),
                  "comparison": comparison(op.id), "values": groups[op.id]} for op in sorted(ops, key=lambda op: _order(op.appendix_no))],
    }


def expand(db, user, contract, revision, day, value_id, view, version_id):
    _, values = _for_day(db, contract, revision, day)
    value = next((q for q in values if q.id == value_id), None)
    if value is None or value.value is None:
        raise ObjectNotFoundError("Нет значения в выбранной редакции на эту дату")
    if view == "rates":
        if not has_permission(user, Permission.ARM2_WORK_VIEW):
            raise ObjectAuthorizationError("Нет доступа к видам работ")
        return _rates(db, user, contract, revision, value)
    if not has_permission(user, Permission.ARM2_TERR_VIEW):
        raise ObjectAuthorizationError("Нет доступа к клеткам территории")
    return _cells(db, contract, value, day, version_id)


def _cells(db, contract, value, day, version_id, *, ids=False):
    territory = db.get(m.ContractArea, value.area_id).territory_id
    versions = db.scalars(select(m.ContractCellVersion).join(
        m.CellVersionBasis, m.CellVersionBasis.version_id == m.ContractCellVersion.id
    ).where(
        m.ContractCellVersion.contract_id == contract.id, m.ContractCellVersion.op_id == value.op_id,
        m.ContractCellVersion.territory_id == territory, m.CellVersionBasis.op_value_id == value.id,
    ).order_by(m.ContractCellVersion.valid_from.desc(), m.ContractCellVersion.id)).all()
    versions = [v for v in versions if value.id in v.basis_ids]
    current = None
    if any(v.approved_at and v.valid_from <= day and (not v.valid_to or day < v.valid_to) for v in versions):
        current = contract_cells.version_at(db, value.op_id, territory, day, day, area_id=value.area_id)
        if current not in versions:
            current = None
    chosen = current
    if version_id:
        chosen = next((v for v in versions if v.id == version_id), None)
        if not chosen:
            raise ObjectNotFoundError("Версия не относится к выбранному значению")
    result = {"versions": [{"id": v.id, "from": v.valid_from, "to": v.valid_to, "current": v == current,
                            "state": v.state, "certainty": v.certainty, "method": v.method} for v in versions]}
    if chosen is None:
        return result
    projection = contract_cells.projection(db, contract, chosen)
    basis = projection["basis"]
    parts = []
    items = db.execute(select(m.ContractCellItem, Cell.name).join(Cell, Cell.id == m.ContractCellItem.cell_id)
                       .where(m.ContractCellItem.version_id == chosen.id).order_by(Cell.name))
    for item, name in items:
        volume = projection["items"][item.cell_id]
        share = volume / basis if basis else None
        if chosen.method == "SHARES":
            share = Fraction(item.numerator, item.denominator)
        elif chosen.method == "EVEN" and not basis:
            share = Fraction(1, projection["eligible_count"])
        parts.append({**({"id": item.cell_id} if ids else {}), "name": name, "volume": str(volume), "share": str(share) if share is not None else None})
    return {**result, "selected": chosen.id, "basis": str(basis), "combined": len(chosen.basis_ids) > 1,
            "source": chosen.source_locator, "complete": projection["complete"], "items": parts,
            "remaining": str(projection["remaining"]), "allocated": str(basis - projection["remaining"])}


def _rates(db, user, contract, revision, value):
    history = contract_terms.timeline(db, contract.id, revision, {"rates", "quantities", "areas"})
    # A physical input can span several stages. Resolve each distinct slice of the revision.
    dates = {d for rows in history.values() for row, _ in rows for d in (row.valid_from, row.valid_to)
             if d and value.valid_from <= d and (not value.valid_to or d < value.valid_to)}
    active = {}
    for day in sorted(dates):
        if value not in _pick("quantities", history["quantities"], revision, day):
            continue
        if not any(a.area_id == value.area_id for a in _pick("areas", history["areas"], revision, day)):
            continue
        for rate in _pick("rates", history["rates"], revision, day):
            if rate.area_id in (None, value.area_id):
                active[rate.id] = rate
    operands = defaultdict(list)
    for item in db.scalars(select(m.RateOperand).where(
        m.RateOperand.contract_id == contract.id, m.RateOperand.terms_id.in_(active.keys())
    ).order_by(m.RateOperand.position)):
        operands[item.terms_id].append(item)
    result = []
    for rate in active.values():
        terms = operands[rate.id]
        matches = [t for t in terms if t.op_id == value.op_id and t.area_id in (None, value.area_id)]
        if not matches:
            continue
        rc = db.get(m.ContractRc, rate.rc_id)
        stage = db.get(m.ContractStage, rc.stage_id)
        unit = db.get(Unit, rate.unit_id) if rate.unit_id and has_permission(user, Permission.ARM2_UNIT_VIEW) else None
        factor = sum(Fraction(t.numerator, t.denominator) for t in matches)
        formula = []
        for term in terms:
            name = (db.get(m.ContractOp, term.op_id).name if term.op_id
                    else "РЦ № " + db.get(m.ContractRc, term.rc_id).position)
            formula.append({"name": name, "factor": str(Fraction(term.numerator, term.denominator)),
                            "subtract": bool(term.rc_id and rate.method == "RESIDUAL_RC" and term != terms[0])})
        result.append({
            "term": rate.id, "position": rc.position, "stage": stage.name, "name": rate.name,
            "work": db.get(Work, rate.work_id).name if rate.work_id else None,
            "unit": unit.symbol if unit else None, "from": rate.valid_from, "to": rate.valid_to,
            "method": rate.method, "factor": str(factor), "contribution": str(exact(value.value) * factor),
            "formula": formula, "multiple": str(exact(rate.multiplicity)) if rate.multiplicity is not None else "1",
            "proportion": str(Fraction(rate.proportion_numerator, rate.proportion_denominator))
            if rate.proportion_denominator else None,
            "volume": None if rate.volume is None else format(rate.volume, "f"), "basis": format(rate.basis, "f") if rate.basis is not None else None,
            "tariff": format(rate.tariff, "f"), "amount": None if rate.amount is None else format(rate.amount, "f"),
        })
    return sorted(result, key=lambda r: (r["from"], _order(r["position"])))
