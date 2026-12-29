"""Persist and resolve the typed conditions of a contractual revision."""

from datetime import date
from decimal import Decimal
from fractions import Fraction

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
    if contract.service_from and (
        period.start < contract.service_from or contract.service_to and
        (period.end is None or (period.end - contract.service_to).days > 1)
    ):
        raise ValueError("Условие выходит за период работ по договору")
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
        if values["scope_level"] not in {"STAGE", "AREA", "CELL"}:
            raise ValueError("Выберите уровень детализации")
        if any(values[key] < 0 for key in ("volume", "tariff", "amount")):
            raise ValueError("Объём, тариф и стоимость должны быть неотрицательными")
        if any(values[key] is not None and values[key] > 18 for key in ("base_scale", "volume_scale", "money_scale")):
            raise ValueError("Проверьте точность округления")
        if contract.kind == "MK":
            if not values["work_id"] or values["source_mk_term_id"] is not None:
                raise ValueError("Укажите вид работ муниципального контракта")
            require_reference_access(user, "WORK")
            require_reference_access(user, "UNIT")
            work = get(db, "WORK", values["work_id"], write=True)
            if work.archive_state != "ACTIVE" or work.unit_id != values["unit_id"] or not work.unit_id:
                raise ValueError("Для количественной строки выберите действующий вид работы с единицей измерения")
        elif values["work_id"] or values["unit_id"] or values["source_mk_term_id"] is None:
            raise ValueError("Вид работы и единица субподряда определяются исходной строкой контракта")
    if group == "allocations":
        if contract.kind != "SUB":
            raise ValueError("Назначения создаются в договоре субподряда")
        if values["role"] not in {"QUANTIFIED_TRANSFER", "TERRITORY_ACCESS"}:
            raise ValueError("Выберите назначение связи")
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
        if matching is not None:
            active.append(matching)
    return active


def municipal_rates(db, terms, quantities):
    ops = {row.id: row for row in db.scalars(select(model.ContractOp).where(
        model.ContractOp.id.in_({term.op_id for term in quantities}),
    ))}
    operands = {}
    for row in quantities:
        if row.value is None:
            continue
        source = ops[row.op_id]
        for area in (None, row.area_id):
            key = row.op_id, area
            prior = operands.get(key)
            operands[key] = Operand(source.contract_id, source.unit_id, exact(row.value) + (prior.value if prior else 0))
    formulas = {}
    for term in db.scalars(select(model.RateOperand).where(
        model.RateOperand.terms_id.in_([row.id for row in terms]),
    ).order_by(model.RateOperand.position)):
        formulas.setdefault(term.terms_id, []).append(Term("OP" if term.op_id else "RC", term.op_id or term.rc_id,
                                                             Fraction(term.numerator, term.denominator), term.area_id))
    return evaluate([
        Rate(row.rc_id, row.contract_id, row.unit_id, Method(row.method), exact(row.tariff),
             tuple(formulas.get(row.id, ())), exact(row.basis if row.basis is not None else row.volume),
             Fraction(row.proportion_numerator, row.proportion_denominator)
             if row.proportion_numerator and row.proportion_denominator else None,
             exact(row.multiplicity) if row.multiplicity is not None else Fraction(1),
             row.base_scale, row.volume_scale, row.money_scale, row.area_id)
        for row in terms
    ], operands)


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
        old_id = term.supersedes_id
        affected = _approved_terms(db, model.RateTerms, (
            (model.RateTerms.source_mk_term_id == old_id)
            & (model.RateTerms.valid_to.is_(None) | (model.RateTerms.valid_to > term.valid_from))
            & (True if term.valid_to is None else model.RateTerms.valid_from < term.valid_to)
        ))
        if affected:
            sub_term, _ = affected[0]
            subcontract = db.get(model.Contract, sub_term.contract_id)
            label = subcontract.number or subcontract.name or "без номера"
            raise ValueError(f"Изменяемое условие используется субподрядом «{label}». Сверьте его основание и лимит передачи")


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
        if assigned != exact(row.volume):
            raise ValueError("Объём субподряда расходится с подтверждёнными передачами")
        stage_key = stage_for[row.rc_id]
        if stage_key not in stage_totals:
            raise ValueError("Субподрядная строка действует вне своего этапа")
        stage_totals[stage_key] += amount
        result[row.id] = (assigned, exact(row.tariff), amount)
    return result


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
    for area in areas:
        if area != source.area_id:
            raise ValueError("Для территории передачи нет расчётного объёма сопоставимой области")
        available = exact(source.volume)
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
    for day in boundaries:
        picked = {name: _pick(rows, day, revision.effective_from) for name, rows in groups.items()}
        stages = {row.stage_id: row for row in picked["stages"]}
        if not stages:
            raise ValueError("Для части периода работ не задан этап")
        terms = picked["rates"]
        if not terms:
            raise ValueError("Для части периода работ нет расчётных строк")
        rates = db.scalars(select(model.ContractRc).where(model.ContractRc.id.in_([row.rc_id for row in terms])))
        stage_for = {rate.id: rate.stage_id for rate in rates}
        if len(terms) != len({row.rc_id for row in terms}):
            raise ValueError("Для нескольких областей одной строки требуется свод затрат по документальному основанию")
        totals = dict.fromkeys(stages, Fraction(0))
        if contract.kind == "MK":
            computed = municipal_rates(db, terms, picked["quantities"])
            for row in terms:
                result = computed[row.rc_id]
                if result.volume != exact(row.volume) or half_up(result.amount, 2) != half_up(exact(row.amount), 2):
                    raise ValueError("Объём или стоимость строки расходятся с расчётом")
                if stage_for[row.rc_id] not in stages:
                    raise ValueError("Расчётная строка действует вне своего этапа")
                totals[stage_for[row.rc_id]] += result.amount
                active_rates[row.id] = (result.volume, exact(row.tariff), result.amount)
        else:
            active_rates.update(_subcontract_totals(
                db, contract, revision, day, terms, picked["allocations"], totals, stage_for, now,
            ))
        for key, row in stages.items():
            total = half_up(totals[key], 2)
            if total != exact(row.approved_amount):
                raise ValueError("Сумма расчётных строк отличается от подтверждённой стоимости этапа")
            if key in active_stages and active_stages[key] != total:
                raise ValueError("Изменение суммы этапа требует отдельного документального подтверждения")
            active_stages[key] = total
    response = {"total": half_up(sum(active_stages.values(), Fraction(0)), 2),
                "stage_count": len(active_stages), "rate_count": len(active_rates)}
    if include_details:
        response.update(rates=active_rates, stages=active_stages)
    return response
