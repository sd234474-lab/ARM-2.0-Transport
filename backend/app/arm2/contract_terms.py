"""Persist and resolve the typed conditions of a contractual revision."""

from datetime import date
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from sqlalchemy import select

from app.arm2 import contract_models as model
from app.arm2.contract_calc import (
    Condition,
    Method,
    Operand,
    Period,
    Rate,
    Term,
    Transfer,
    applicable,
    distribute_money,
    evaluate,
    exact,
    half_up,
    remaining,
    subcontract_price,
)
from app.arm2.contract_schema import _field

GROUPS = {
    "stages": (model.StageTerms, "stage_id"),
    "areas": (model.AreaTerms, "area_id"),
    "rates": (model.RateTerms, "rc_id"),
    "allocations": (model.AllocationTerms, "allocation_id"),
    "quantities": (model.ContractOpValue, "op_id"),
}
_TERM_KEYS = {
    "stages": "CONTRACT-STAGE", "areas": "CONTRACT-AREA", "rates": "CONTRACT-RC",
    "allocations": "CONTRACT-ALLOC",
}


def snapshot(row):
    return {col.key: serial(getattr(row, col.key)) for col in row.__table__.columns}


def serial(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, date):
        return value.isoformat()
    return value


def typed(cls, supplied, skip):
    columns = {c.key: c for c in cls.__table__.columns if c.key not in skip}
    if set(supplied) - columns.keys():
        raise ValueError("Команда содержит недопустимые поля условия")
    values = {}
    for key, column in columns.items():
        value = supplied.get(key)
        spec = _field(column)
        if value is not None and spec.types == (Decimal,):
            exact(value)
            value = Decimal(value)
        if value is not None and spec.types == (date,):
            if type(value) is not str:
                raise ValueError("Укажите дату в календарном формате")
            try:
                value = date.fromisoformat(value)
            except ValueError:
                raise ValueError("Укажите дату в календарном формате") from None
        if value is not None and type(value) not in spec.types or value is None and not column.nullable:
            raise ValueError("Заполните обязательные поля условия")
        if isinstance(value, str):
            value = value.strip()
            if not value or "\x00" in value or len(value) > 4000:
                raise ValueError("Проверьте текст условия")
        if type(value) is int and not 0 <= value <= (2**63 - 1 if column.type.__class__.__name__ == "BigInteger" else 2**31 - 1):
            raise ValueError("Число выходит за допустимый диапазон")
        values[key] = value
    return values


def append_condition(db, user, contract, revision, group, supplied, operands):
    from app.arm2.contract_store import get, require_reference_access

    cls, identity_field = GROUPS[group]
    values = typed(cls, supplied, {"id", "contract_id", "revision_id"})
    identity = get(db, _TERM_KEYS[group], values[identity_field])
    if identity.contract_id != contract.id:
        raise ValueError("Условие относится к другому договору")
    end = values["valid_to"]
    period = Period(values["valid_from"], end)
    old = None
    # The contractual stage can include acceptance after the last day of services.
    latest = contract.service_to
    if group == "stages" and contract.term_end is not None:
        latest = contract.term_end
    if ((contract.service_from and period.start < contract.service_from)
            or (latest and (period.end is None or (period.end - latest).days > 1))):
        raise ValueError("Этап выходит за срок договора" if group == "stages"
                         else "Условие выходит за период работ по договору")
    old = None
    if values["supersedes_id"] is not None:
        old = db.get(cls, values["supersedes_id"])
        if (old is None or old.contract_id != contract.id or getattr(old, identity_field) != identity.id
                or old.revision_id == revision.id or not Period(old.valid_from, old.valid_to).covers(period)
                or getattr(old, "area_id", None) not in (None, values.get("area_id"))
                or db.get(model.ContractRevision, old.revision_id).approved_at is None):
            raise ValueError("Заменяемое условие не покрывает этот период или область")
    if operands and group != "rates":
        raise ValueError("Операнды относятся к расчётным строкам")
    if group == "rates":
        try:
            Method(values["method"])
        except ValueError:
            raise ValueError("Выберите допустимый способ расчёта") from None
        ratio = values["proportion_numerator"], values["proportion_denominator"]
        if values["method"] == Method.PROPORTIONAL_STAGE:
            if not all(ratio) or ratio[0] > ratio[1]:
                raise ValueError("Укажите положительную долю этапа не больше единицы")
        elif ratio != (None, None):
            raise ValueError("Доля этапа допустима только для пропорционального расчёта")
        if values["scope_level"] not in {"STAGE", "AREA", "CELL"}:
            raise ValueError("Выберите уровень детализации")
        if values["rounding_delta"] is not None and (
            values["area_id"] is None or values["area_order"] is None or not values["rounding_reason"]
        ):
            raise ValueError("Для разницы округления укажите территорию, её порядок и подтверждение")
        if contract.kind == "MK" and values["method"] == "DIRECT" and all(
            values[k] is None for k in ("basis", "volume")
        ):
            raise ValueError("Для прямой позиции нужен первичный объём")
        if any(values[key] is not None and values[key] < 0 for key in ("volume", "tariff", "amount", "basis")):
            raise ValueError("Объём, тариф и стоимость должны быть неотрицательными")
        if any(values[key] is not None and values[key] > 18 for key in ("base_scale", "volume_scale", "money_scale")):
            raise ValueError("Проверьте точность округления")
        if contract.kind == "MK":
            if not values["work_id"] or values["source_mk_term_id"] is not None:
                raise ValueError("Укажите вид работ муниципального контракта")
            require_reference_access(user, "WORK")
            require_reference_access(user, "UNIT")
            work = get(db, "WORK", values["work_id"], write=True)
            if not work.unit_id or work.unit_id != values["unit_id"]:
                raise ValueError("Для количественной строки выберите вид работы с подходящей единицей измерения")
            if old is None or old.work_id != work.id:
                if work.archive_state != "ACTIVE":
                    raise ValueError("Для нового назначения выберите действующий вид работы")
                from app.arm2.unit_store import require_active_unit

                require_active_unit(db, get(db, "UNIT", work.unit_id))
        elif values["work_id"] or values["unit_id"] or values["source_mk_term_id"] is None:
            raise ValueError("Вид работы и единица субподряда определяются исходной строкой контракта")
    if group == "allocations":
        if contract.kind != "SUB":
            raise ValueError("Назначения создаются в договоре субподряда")
        if values["role"] not in {"QUANTIFIED_TRANSFER", "TERRITORY_ACCESS"}:
            raise ValueError("Выберите назначение связи")
        if values["withdrawal_reason"] and (
            old is None or old.withdrawal_reason or any(getattr(old, key) != values[key] for key in
                ("area_id", "role", "transfer_method", "amount", "numerator", "denominator", "stage_limit"))
        ):
            raise ValueError("Для отмены укажите заменяемое назначение без изменения его условий")
        _transfer(values, identity.source_mk_rc_id, period)
        if values["area_id"]:
            area = get(db, "CONTRACT-AREA", values["area_id"])
            source = get(db, "CONTRACT-RC", identity.source_mk_rc_id)
            if area.contract_id != source.contract_id:
                raise ValueError("Территория относится к другому муниципальному контракту")
    row = cls(contract_id=contract.id, revision_id=revision.id, **values)
    db.add(row)
    db.flush()
    authored = snapshot(row)
    if group == "rates":
        terms = []
        for position, payload in enumerate(operands, 1):
            raw = typed(model.RateOperand, payload, {"contract_id", "terms_id", "position"})
            if (raw["op_id"] is None) == (raw["rc_id"] is None) or min(raw["numerator"], raw["denominator"]) == 0:
                raise ValueError("Укажите один операнд и положительный коэффициент")
            for key, kind in (("op_id", "CONTRACT-OP"), ("rc_id", "CONTRACT-RC"), ("area_id", "CONTRACT-AREA")):
                if raw[key] and get(db, kind, raw[key]).contract_id != contract.id:
                    raise ValueError("Операнд относится к другому договору")
            term = model.RateOperand(contract_id=contract.id, terms_id=row.id, position=position, **raw)
            db.add(term)
            terms.append(snapshot(term))
        authored["operands"] = terms
    return {"group": group, **authored}


def timeline(db, contract_id, revision, sections=GROUPS):
    by_id = {}
    current = revision
    while current is not None:
        if current.id in by_id or current.contract_id != contract_id:
            raise ValueError("Нарушена цепочка редакций договора")
        by_id[current.id] = current
        current = db.get(model.ContractRevision, current.predecessor_id) if current.predecessor_id else None
    return {
        group: [(row, by_id[row.revision_id]) for row in db.scalars(select(cls).where(
            cls.contract_id == contract_id, cls.revision_id.in_(by_id),
        ).order_by(cls.valid_from, cls.id))]
        for group, (cls, _) in GROUPS.items() if group in sections
    }


def condition_entries(group, entries, *, pending_at):
    _, identity = GROUPS[group]
    return [
        (row, Condition(str(row.id), getattr(row, identity), getattr(row, "area_id", None) if group != "areas" else None,
                        Period(row.valid_from, row.valid_to), rev.effective_from or date.max,
                        rev.approved_at or pending_at, rev.basis_document_revision_id or rev.id,
                        str(row.supersedes_id) if row.supersedes_id is not None else None))
        for row, rev in entries
    ]


def _pick(pairs, day, calculation_date):
    by_scope = {}
    for row, condition in pairs:
        by_scope.setdefault((condition.obligation, condition.area), []).append((row, condition))
    active = []
    for (identity, area), scoped in by_scope.items():
        if not any(item.period.contains(day) and item.effective_from <= calculation_date for _, item in scoped):
            continue
        selected = applicable([item for _, item in pairs if item.obligation == identity],
                              identity, day, calculation_date, area=area)
        matching = next((row for row, item in scoped if item == selected), None)
        if matching is not None and not getattr(matching, "withdrawal_reason", None):
            active.append(matching)
    return active


def physical_operands(ops, quantities):
    operands = {}
    unknown_totals = set()
    printed = {}
    for row in quantities:
        total = getattr(row, "printed_total", None)
        if total is not None:
            printed.setdefault(row.op_id, set()).add(exact(total))
        if row.value is None:
            unknown_totals.add((row.op_id, None))
            continue
        source = ops[row.op_id]
        for area in (None, row.area_id):
            key = row.op_id, area
            prior = operands.get(key)
            operands[key] = Operand(source.contract_id, source.unit_id, exact(row.value) + (prior.value if prior else 0))
    for key in unknown_totals:
        # A printed total can corroborate the sum of the supplied areas.
        # It never supplies a value for an area missing from the source.
        if key not in operands or printed.get(key[0]) != {operands[key].value}:
            operands.pop(key, None)
    return operands


def municipal_rates(db, terms, quantities, *, unrounded=frozenset(), completed=(), errors=None):
    ops = {row.id: row for row in db.scalars(select(model.ContractOp).where(
        model.ContractOp.id.in_({term.op_id for term in quantities}),
    ))}
    operands = physical_operands(ops, quantities)

    def key(rc, area):
        return rc + (":" + area if area else "")

    indexes = {(row.rc_id, row.area_id) for row in terms}
    by_id = {item.id: item for item in terms}
    formulas = {}
    for term in db.scalars(select(model.RateOperand).where(
        model.RateOperand.terms_id.in_([row.id for row in terms]),
    ).order_by(model.RateOperand.position)):
        identifier = term.op_id
        if term.rc_id:
            scope = term.area_id or by_id[term.terms_id].area_id
            identifier = key(term.rc_id, scope if (term.rc_id, scope) in indexes else None)
        formulas.setdefault(term.terms_id, []).append(Term("OP" if term.op_id else "RC", identifier,
                                                             Fraction(term.numerator, term.denominator), term.area_id))
    # Carry only volumes calculated and verified earlier in this same
    # preview. Do not re-evaluate a previous stage against today's OPs.
    inputs = [Rate(rc, contract_id, unit_id, Method.DIRECT, Fraction(0), direct=volume)
              for rc, contract_id, unit_id, volume in completed if not any(t.rc_id == rc for t in terms)]
    result = evaluate(inputs + [
        Rate(key(row.rc_id, row.area_id), row.contract_id, row.unit_id, Method(row.method), exact(row.tariff),
             tuple(formulas.get(row.id, ())),
             exact(row.basis if row.basis is not None else row.volume) if row.method == "DIRECT" else None,
             Fraction(row.proportion_numerator, row.proportion_denominator)
             if row.proportion_numerator and row.proportion_denominator else None,
             exact(row.multiplicity) if row.multiplicity is not None else Fraction(1),
             row.base_scale, row.volume_scale, None if row.rc_id in unrounded else row.money_scale, row.area_id)
        for row in terms
    ], operands, errors=errors)
    return {row.id: result[key(row.rc_id, row.area_id)] for row in terms if key(row.rc_id, row.area_id) in result}


def _selected_municipal(db, terms, quantities, *, completed=()):
    obligations = {}
    for row in terms:
        obligations.setdefault(row.rc_id, []).append(row)
    for records in obligations.values():
        if len(records) > 1 and any(row.area_id is None for row in records):
            raise ValueError("Для частичной замены требуется сопоставимый расчёт по территориям")
    rounding = {key for key, records in obligations.items() if any(r.rounding_delta is not None for r in records)}
    calculated = municipal_rates(db, terms, quantities, unrounded=rounding, completed=completed)
    effective = {key: value.amount for key, value in calculated.items()}
    for key in rounding:
        records = obligations[key]
        ordered = [row for row in records if row.area_order is not None]
        if len(ordered) != len(records) or len({row.area_order for row in ordered}) != len(records):
            raise ValueError("Для разницы округления требуется однозначный порядок территорий")
        ordered.sort(key=lambda row: row.area_order)
        delta = [row for row in records if row.rounding_delta is not None]
        if len(delta) != 1:
            raise ValueError("Для строки указывается одна документальная разница округления")
        mark = delta[0]
        items = distribute_money([(row.area_id, effective[row.id]) for row in ordered],
            sum((exact(row.amount) for row in ordered), Fraction(0)),
            last_area=mark.area_id, delta=exact(mark.rounding_delta), explanation=mark.rounding_reason)
        effective.update({row.id: item.amount for row, item in zip(ordered, items, strict=True)})
    return calculated, effective


def _area_volumes(source, terms, quantities, applicable_areas):
    if source.scope_level == "STAGE" or not terms or any(t.rc_id for t in terms):
        raise ValueError("У строки нет территориальной физической базы")
    by_key = {(q.op_id, q.area_id): q for q in quantities}
    areas = {source.area_id} if source.area_id else applicable_areas
    if not areas <= applicable_areas:
        raise ValueError("Территория строки неприменима")
    amounts = {}
    for area in areas:
        values = []
        for term in terms:
            if term.area_id is not None and term.area_id != area:
                continue
            row = by_key.get((term.op_id, area))
            if row is None:
                raise ValueError("Не задана применимость показателя к территории")
            if row.value is not None:
                values.append(exact(row.value) * Fraction(term.numerator, term.denominator))
        if values:
            amounts[area] = sum(values, Fraction(0))
    total = sum(amounts.values(), Fraction(0))
    base = half_up(total, source.base_scale)
    multiplier = exact(source.multiplicity) if source.multiplicity is not None else Fraction(1)
    volume = half_up(base * multiplier, source.volume_scale)
    if volume != exact(source.volume):
        raise ValueError("Территориальная база не соответствует объёму строки")
    return {area: value * volume / total if total else Fraction(0) for area, value in amounts.items()}


def _area_projection(db, source, quantities, areas):
    terms = list(db.scalars(select(model.RateOperand).where(model.RateOperand.terms_id == source.id)))
    return _area_volumes(source, terms, quantities, {a.area_id for a in areas})


def geographic_breakdown(db, contract, revision, rate_id, *, day, calculation_date, level, area_id=None, known_at=None):
    from app.arm2 import contract_cells

    if contract.kind != "MK":
        raise ValueError("Разбивка основана на физических показателях муниципального контракта")
    raw = timeline(db, contract.id, revision, {"areas", "rates", "quantities"})
    active = {name: condition_entries(name, [(row, originating_revision) for row, originating_revision in rows
        if originating_revision.approved_at is not None
        and (known_at is None or originating_revision.approved_at <= known_at)],
        pending_at=revision.approved_at) for name, rows in raw.items()}
    all_areas = areas = _pick(active["areas"], day, calculation_date)
    projections = {}
    if area_id:
        areas = [row for row in areas if row.area_id == area_id]
    area_keys = {row.area_id for row in areas}
    if not area_keys:
        raise ValueError("На указанную дату не действуют территории обязательства")
    amounts = _pick(active["quantities"], day, calculation_date)
    selected = []
    for area in sorted(area_keys):
        precise = [(row, rule) for row, rule in active["rates"] if rule.area in (None, area)]
        by_rate = {}
        for row, rule in precise:
            by_rate.setdefault(rule.obligation, []).append((row, rule))
        rates = []
        for key, candidates in by_rate.items():
            if not any(item.period.contains(day) and item.effective_from <= calculation_date for _, item in candidates):
                continue
            rule = applicable([r for _, r in candidates], key, day, calculation_date, area=area)
            rate = next(row for row, condition in candidates if rule == condition)
            rates.append(rate)
        target = next((row for row in rates if row.rc_id == rate_id), None)
        if target is None:
            continue
        if target.scope_level == "STAGE" or (level == "CELL" and target.scope_level != "CELL"):
            raise ValueError("У строки нет подтверждённой детализации указанного уровня")
        # A global rate without an explicit physical operand cannot be
        # apportioned to an area from a total or an approved tariff alone.
        if target.area_id is None and target.method in {Method.DIRECT, Method.PROPORTIONAL_STAGE}:
            raise ValueError("Исходный объём строки не привязан к этой территории")
        current_quantities = [row for row in amounts if row.area_id == area]
        graph, physical_sources = _relevant_quantities(db, rates, target, current_quantities)
        if level == "AREA":
            if target.area_id is None:
                if target.id not in projections:
                    projections[target.id] = _area_projection(db, target, amounts, all_areas)
                volume = projections[target.id].get(area)
                if volume is None:
                    continue
                selected.append({"area": area, "volume": volume, "cost": volume * exact(target.tariff)})
            else:
                result = municipal_rates(db, graph, physical_sources)[target.id]
                selected.append({"area": area, "volume": result.volume, "cost": result.amount})
            continue
        region = db.get(model.ContractArea, area)
        if target.method == Method.DIRECT:
            raise ValueError("Прямой объём строки не содержит распределения по клеткам")
        items = {}
        for quantity in physical_sources:
            if quantity.value is None:
                continue
            cells = contract_cells.version_at(db, quantity.op_id, region.territory_id, day, calculation_date,
                                              known_at=known_at, area_id=area)
            if cells.basis_ids != [quantity.id]:
                raise ValueError("Подтверждённое клеточное распределение не выделяет объём этой договорной территории")
            allocation = contract_cells.projection(db, contract, cells)
            if not allocation["complete"]:
                raise ValueError("Для выбранной территории доступно только неполное распределение")
            for cell, volume in allocation["items"].items():
                items.setdefault(cell, []).append(SimpleNamespace(op_id=quantity.op_id, area_id=area, value=volume))
        if not items:
            raise ValueError("Нет подтверждённых распределений физических показателей")
        if any(len(quantities) != sum(q.value is not None for q in physical_sources) for quantities in items.values()):
            raise ValueError("Распределения показателей покрывают разные клетки")
        for cell, volumes in sorted(items.items()):
            from app.arm2.contract_price import cell_base

            terms = db.scalars(select(model.RateOperand).where(model.RateOperand.terms_id == target.id)).all()
            base = cell_base(terms, {q.op_id: q.value for q in volumes}, area)
            volume = base * (exact(target.multiplicity) if target.multiplicity is not None else 1)
            selected.append({"area": area, "cell": cell, "volume": volume, "cost": volume * exact(target.tariff)})
    if not selected:
        raise ValueError("Нет применимого расчёта по указанной территории")
    return selected


def _relevant_quantities(db, rates, target, quantities):
    by_rc = {row.rc_id: row for row in rates}
    operands = {}
    for row in db.scalars(select(model.RateOperand).where(model.RateOperand.terms_id.in_([r.id for r in rates]))):
        operands.setdefault(row.terms_id, []).append(row)
    pending = [target.id]
    traced = set()
    relevant = set()
    while pending:
        term_id = pending.pop()
        if term_id in traced:
            continue
        traced.add(term_id)
        for term in operands.get(term_id, ()):
            if term.op_id:
                relevant.add(term.op_id)
            elif term.rc_id in by_rc:
                pending.append(by_rc[term.rc_id].id)
    return [row for row in rates if row.id in traced], [row for row in quantities if row.op_id in relevant]


def _transfer(values, obligation, period):
    method = values["transfer_method"]
    role = values["role"]
    area = values["area_id"]
    numerator, denominator, quantity = (values[key] for key in ("numerator", "denominator", "amount"))
    if role == "TERRITORY_ACCESS":
        if area is None or any(value is not None for value in (numerator, denominator, quantity, values["stage_limit"])):
            raise ValueError("Доступ к территории не содержит физический лимит")
        return Transfer(obligation, area, period, "FULL", access_only=True)
    if method == "FULL" and numerator is None and denominator is None and quantity is None:
        amount = None
    elif method == "SHARE" and numerator and denominator and numerator <= denominator and quantity is None:
        amount = Fraction(numerator, denominator)
    elif method == "FIXED" and numerator is None and denominator is None and quantity is not None and quantity >= 0:
        amount = exact(quantity)
    else:
        raise ValueError("Метод передачи не соответствует указанному количеству или доле")
    return Transfer(obligation, area, period, method, amount)


def _approved_terms(db, cls, terms_filter):
    return list(db.execute(select(cls, model.ContractRevision).join(
        model.ContractRevision, model.ContractRevision.id == cls.revision_id,
    ).where(model.ContractRevision.state.in_(("APPROVED", "HISTORICAL")), terms_filter)))


def check_downstream(db, revision):
    terms = db.scalars(select(model.RateTerms).where(
        model.RateTerms.revision_id == revision.id, model.RateTerms.supersedes_id.is_not(None),
    ))
    for term in terms:
        old = db.get(model.RateTerms, term.supersedes_id)
        affected = _approved_terms(db, model.RateTerms, (
            (model.RateTerms.source_mk_term_id == old.id)
            & (model.RateTerms.valid_to.is_(None) | (model.RateTerms.valid_to > term.valid_from))
            & (True if term.valid_to is None else model.RateTerms.valid_from < term.valid_to)
        ))
        if not affected:
            continue
        sub_term, _ = affected[0]
        subcontract = db.get(model.Contract, sub_term.contract_id)
        label = subcontract.number or subcontract.name or "без номера"
        if (old.area_id, old.unit_id, old.work_id, old.scope_level) != (
            term.area_id, term.unit_id, term.work_id, term.scope_level,
        ):
            raise ValueError(f"Область или единица обновлённой строки несопоставима с субподрядом «{label}»")
        allocations = _approved_terms(db, model.AllocationTerms, model.AllocationTerms.allocation_id.in_(
            select(model.ContractAllocation.id).where(model.ContractAllocation.source_mk_rc_id == term.rc_id),
        ))
        window = Period(term.valid_from, term.valid_to)
        if not allocations:
            raise ValueError(f"Для связанного субподряда «{label}» отсутствует подтверждённая передача")
        days = {window.start}
        days.update(bound for row, _ in allocations for bound in (row.valid_from, row.valid_to)
                    if bound is not None and window.contains(bound))
        conditions = condition_entries("allocations", allocations, pending_at=revision.approved_at)
        for day in sorted(days):
            applicable_transfers = _pick(conditions, day, revision.effective_from)
            transfers = [_transfer(snapshot_math(row), term.rc_id, Period(row.valid_from, row.valid_to))
                         for row in applicable_transfers]
            if any(not entry.access_only and entry.area != term.area_id for entry in transfers):
                raise ValueError(f"Область передач субподряда «{label}» не сопоставима с обновлённой строкой")
            try:
                remaining(exact(term.volume), transfers, term.rc_id, term.area_id, day)
            except ValueError:
                raise ValueError(f"Обновлённый объём не покрывает утверждённые передачи субподряда «{label}»") from None


def _subcontract_totals(db, contract, revision, day, terms, allocations, stage_totals, stage_for, now):
    source_ids = {row.source_mk_term_id for row in terms}
    sources = {row.id: row for row in db.scalars(select(model.RateTerms).where(model.RateTerms.id.in_(source_ids)))}
    rc_by_id = {row.id: row for row in db.scalars(select(model.ContractRc).where(
        model.ContractRc.id.in_([r.rc_id for r in terms]),
    ))}
    link_by_id = {row.id: row for row in db.scalars(select(model.ContractAllocation).where(
        model.ContractAllocation.id.in_([a.allocation_id for a in allocations]),
    ))}
    result = {}
    for row in terms:
        source = sources.get(row.source_mk_term_id)
        owner = rc_by_id[row.rc_id]
        if source is None or owner.source_mk_rc_id != source.rc_id or row.coefficient is None:
            raise ValueError("Укажите подтверждённое исходное условие и коэффициент субподряда")
        mk = db.get(model.Contract, source.contract_id)
        if (mk.kind != "MK" or mk.service_from is None or mk.service_to is None
                or not mk.service_from <= day <= mk.service_to):
            raise ValueError("Исходный контракт не действует на дату выполнения работ")
        active = _pick(condition_entries("rates", _approved_terms(
            db, model.RateTerms, model.RateTerms.rc_id == source.rc_id,
        ), pending_at=now), day, revision.effective_from)
        if source.id not in {term.id for term in active}:
            raise ValueError("Указанное условие муниципального контракта неприменимо")
        proposed, _, amount = subcontract_price(exact(source.tariff), exact(row.coefficient), exact(row.volume),
                                                exact(row.tariff))
        if row.supersedes_id is None and proposed != exact(row.tariff):
            raise ValueError("Тариф субподряда расходится с подтверждённым коэффициентом")
        if amount != exact(row.amount):
            raise ValueError("Стоимость субподрядной строки расходится с расчётом")
        current_allocations = [a for a in allocations if link_by_id[a.allocation_id].sub_rc_id == row.rc_id]
        if not current_allocations:
            raise ValueError("Для субподрядной строки не указана передача работ")
        assigned = _transferred(db, contract, revision, day, source, current_allocations, now)
        assigned = _signed_assignment(row, assigned)
        if assigned != exact(row.volume):
            raise ValueError("Объём субподряда расходится с подтверждёнными передачами")
        stage_key = stage_for[row.rc_id]
        if stage_key not in stage_totals:
            raise ValueError("Субподрядная строка действует вне своего этапа")
        stage_totals[stage_key] += amount
        result[row.id] = (assigned, exact(row.tariff), amount)
    return result


def _signed_assignment(row, assigned):
    multiplier = exact(row.multiplicity) if row.multiplicity is not None else Fraction(1)
    if multiplier <= 0:
        raise ValueError("Кратность должна быть положительной")
    base = half_up(assigned / multiplier, row.base_scale)
    if row.basis is not None and base != exact(row.basis):
        raise ValueError("База субподряда расходится с подтверждёнными передачами")
    return half_up(base * multiplier, row.volume_scale)


def _transferred(db, contract, revision, day, source, selected, now):
    other_terms = _approved_terms(db, model.AllocationTerms, model.AllocationTerms.allocation_id.in_(
        select(model.ContractAllocation.id).where(model.ContractAllocation.source_mk_rc_id == source.rc_id,
                                                  model.ContractAllocation.contract_id != contract.id),
    ))
    others = _pick(condition_entries("allocations", other_terms, pending_at=now), day, revision.effective_from)
    own = [_transfer(snapshot_math(row), source.rc_id, Period(row.valid_from, row.valid_to)) for row in selected]
    all_transfers = [*own, *(_transfer(snapshot_math(row), source.rc_id, Period(row.valid_from, row.valid_to))
                            for row in others)]
    areas = {t.area for t in own if not t.access_only}
    assigned = Fraction(0)
    available_by_area = {source.area_id: exact(source.volume)}
    if areas - {source.area_id}:
        if source.area_id is not None or None in areas:
            raise ValueError("Для территории передачи нет расчётного объёма сопоставимой области")
        def active(group):
            cls = GROUPS[group][0]
            rows = _approved_terms(db, cls, cls.contract_id == source.contract_id)
            return _pick(condition_entries(group, rows, pending_at=now), day, revision.effective_from)

        available_by_area = _area_projection(db, source, active("quantities"), active("areas"))
    for area in areas:
        if area not in available_by_area:
            # FULL conveys everything applicable, including an area with no
            # reported operands. Never infer a quantity for FIXED or SHARE.
            if (area is None or area not in {a.area_id for a in active("areas")}
                    or any(t.method != "FULL" for t in own if t.area == area)):
                raise ValueError("Нет подтверждённого объёма на территории передачи")
            remaining(Fraction(0), all_transfers, source.rc_id, area, day)
            continue
        available = available_by_area[area]
        remaining(available, all_transfers, source.rc_id, area, day)
        assigned += available - remaining(available, own, source.rc_id, area, day)
    if any(row.stage_limit is not None and assigned > exact(row.stage_limit) for row in selected):
        raise ValueError("Переданный объём превышает подтверждённый лимит этапа")
    return assigned


def snapshot_math(row):
    return {col.key: getattr(row, col.key) for col in row.__table__.columns}


def preview_revision(db, contract, revision, *, now, include_details=False):
    if revision.effective_from is None:
        raise ValueError("Укажите дату применимости редакции")
    if contract.service_from is None or contract.service_to is None:
        raise ValueError("Укажите период работ в договоре")
    entries = timeline(db, contract.id, revision)
    # Evaluate each boundary in the witnessed service period. Values for one
    # stable stage/rate are not implicitly summed across time slices.
    boundaries = sorted({contract.service_from} | {
        bound for rows in entries.values() for row, _ in rows for bound in (row.valid_from, row.valid_to)
        if bound is not None and contract.service_from <= bound <= contract.service_to
    })
    groups = {name: condition_entries(name, rows, pending_at=now) for name, rows in entries.items()}
    active_stages = {}
    active_rates = {}
    seen_rates = {}
    stage_budgets = {}
    stage_lines = {}
    for day in boundaries:
        picked = {name: _pick(rows, day, revision.effective_from) for name, rows in groups.items()}
        stages = {row.stage_id: row for row in picked["stages"]}
        if not stages:
            raise ValueError("Для части периода работ не задан этап")
        terms = picked["rates"]
        if not terms:
            raise ValueError("Для части периода работ нет расчётных строк")
        if any(row.volume is None or row.amount is None for row in terms):
            raise ValueError("Заполните объём и стоимость по документу во всех позициях")
        rates = db.scalars(select(model.ContractRc).where(model.ContractRc.id.in_([row.rc_id for row in terms])))
        stage_for = {rate.id: rate.stage_id for rate in rates}
        for key, stage in stages.items():
            budget = exact(stage.approved_amount)
            if stage_budgets.setdefault(key, budget) != budget:
                raise ValueError("Изменение суммы этапа требует отдельного документального подтверждения")
        totals = dict.fromkeys(stages, Fraction(0))
        if contract.kind == "MK":
            completed = []
            for rc, versions in seen_rates.items():
                if len(versions) != 1:
                    continue
                previous, end = next(iter(versions.values()))
                if end is not None and end <= day and previous.area_id is None:
                    completed.append((rc, contract.id, previous.unit_id, active_rates[previous.id][0]))
            computed, effective = _selected_municipal(db, terms, picked["quantities"], completed=completed)
            if any(row.rounding_delta is not None for row in terms) and revision.state=="DRAFT":
                from app.arm2.contract_price import reconcile

                checks=reconcile(db,revision,terms,computed,picked["quantities"])
                for r in terms:
                    if r.rounding_delta is not None and r.revision_id==revision.id and not checks.get(r.id,{}).get("confirmed"):
                        raise ValueError("Повторно подтвердите балансировку после изменения исходных данных")
            for row in terms:
                result, amount = computed[row.id], effective[row.id]
                if ((row.basis is not None and result.base != exact(row.basis)) or result.volume != exact(row.volume)
                        or half_up(amount, 2) != half_up(exact(row.amount), 2)):
                    raise ValueError("Объём или стоимость строки расходятся с расчётом")
                if stage_for[row.rc_id] not in stages:
                    raise ValueError("Расчётная строка действует вне своего этапа")
                end = stages[stage_for[row.rc_id]].valid_to
                seen_rates.setdefault(row.rc_id, {})[row.id] = (row, end)
                totals[stage_for[row.rc_id]] += amount
                active_rates[row.id] = (result.volume, exact(row.tariff), amount)
        else:
            active_rates.update(_subcontract_totals(
                db, contract, revision, day, terms, picked["allocations"], totals, stage_for, now,
            ))
        # Winter and summer can occupy different intervals of the same
        # stage. Count a recurring obligation once across all boundaries.
        for row in terms:
            stage = stage_for[row.rc_id]
            key = row.rc_id, row.area_id
            value = active_rates[row.id]
            if stage_lines.setdefault(stage, {}).setdefault(key, value) != value:
                raise ValueError("Нельзя объединить разные условия одной позиции без расчёта по периодам")
    for key, budget in stage_budgets.items():
        lines = stage_lines.get(key, {})
        total = half_up(sum((value[2] for value in lines.values()), Fraction(0)), 2)
        if not lines or total != budget:
            raise ValueError("Сумма расчётных строк отличается от подтверждённой стоимости этапа")
        active_stages[key] = total
    response = {"total": half_up(sum(active_stages.values(), Fraction(0)), 2),
                "stage_count": len(active_stages), "rate_count": len(active_rates)}
    if include_details:
        response.update(rates=active_rates, stages=active_stages)
    return response
