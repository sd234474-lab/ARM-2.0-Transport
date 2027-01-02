"""Contract calculation read model. All amounts are rational until the display boundary."""

import hashlib
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from uuid import uuid4

from sqlalchemy import select

from app.arm2 import (
    contract_models as m,
)
from app.arm2 import (
    contract_store as store,
)
from app.arm2 import (
    contract_terms as terms,
)
from app.arm2.contract_calc import Result, distribute_money, exact, half_up, subcontract_price
from app.arm2.contract_matrix import _appendix_order, _order
from app.arm2.object_save import ObjectAuthorizationError, ObjectNotFoundError, SaveContext, update_object
from app.arm2.unit_models import Unit
from app.arm2.work_models import Work
from app.permissions import Permission, has_permission


def display(value, places=None):
    if value is None:
        return None
    x = half_up(exact(value), places)
    n, d = abs(x.numerator), x.denominator
    whole, rem = divmod(n, d)
    digits = ""
    for _ in range(100):
        if not rem:
            break
        digit, rem = divmod(rem * 10, d)
        digits += str(digit)
    if rem:
        return str(x)
    return ("-" if x < 0 else "") + str(whole) + ("." + digits if digits else "")


def source_text(text):
    return re.sub(r"[a-zA-Z0-9_-]{30,}", "", text)


def compare(actual, signed, prior=None):
    return dict(
        calc=display(actual),
        signed=display(signed),
        before=display(prior),
        change=display(actual - prior) if prior is not None and actual is not None else None,
        delta=display(actual - exact(signed)) if signed is not None and actual is not None else None,
    )


def balance(parts, signed):
    if not parts or signed is None:
        return None
    total = sum(v for _, v in parts)
    control = half_up(total, 2)
    rounded = sum(half_up(v, 2) for _, v in parts)
    correction = control - rounded
    result = dict(
        total=display(total),
        control=display(control),
        rounded=display(rounded),
        delta=display(correction),
        target=parts[-1][0],
        possible=False,
    )
    if control != half_up(exact(signed), 2):
        return result
    proof = distribute_money(
        parts, control, last_area=parts[-1][0], delta=correction, explanation="Округление частей"
    )
    result.update(possible=True, final=display(proof[-1].amount), last=display(proof[-1].computed))
    return result


def cell_base(operands, values, area):
    if any(t.rc_id for t in operands):
        raise ValueError("Для межэтапной позиции нет клеточной квоты")
    return sum(
        (
            values[t.op_id] * Fraction(t.numerator, t.denominator)
            for t in operands
            if t.op_id in values and t.area_id in (None, area)
        ),
        Fraction(),
    )


def slices(db, contract, revision):
    if not revision.effective_from or not contract.service_from or not contract.service_to:
        raise ValueError("Укажите применимость редакции и период работ")
    entries = terms.timeline(db, contract.id, revision)
    now = datetime.now(UTC)
    groups = {k: terms.condition_entries(k, pairs, pending_at=now) for k, pairs in entries.items()}
    end = contract.service_to + timedelta(days=1)
    bounds = sorted(
        {contract.service_from, end}
        | {
            d
            for pairs in entries.values()
            for row, _ in pairs
            for d in (row.valid_from, row.valid_to)
            if d and contract.service_from <= d < end
        }
    )
    for start, finish in zip(bounds, bounds[1:], strict=False):
        yield (
            start,
            finish,
            {k: terms._pick(pairs, start, revision.effective_from) for k, pairs in groups.items()},
        )


def _subscription(db, contract, revision, day, row, picked):
    source = db.get(m.RateTerms, row.source_mk_term_id)
    if not source or db.get(m.ContractRc, row.rc_id).source_mk_rc_id != source.rc_id:
        raise ValueError("Не задана исходная позиция МК")
    links = [
        a
        for a in picked["allocations"]
        if db.get(m.ContractAllocation, a.allocation_id).sub_rc_id == row.rc_id
    ]
    if not links:
        raise ValueError("Нет назначения по этой позиции")
    raw = terms._transferred(db, contract, revision, day, source, links, datetime.now(UTC))
    mult = exact(row.multiplicity) if row.multiplicity is not None else Fraction(1)
    if mult <= 0 or row.coefficient is None:
        raise ValueError("Проверьте кратность и коэффициент")
    base = half_up(raw / mult, row.base_scale)
    volume = half_up(base * mult, row.volume_scale)
    proposed, tariff, cost = subcontract_price(
        exact(source.tariff), exact(row.coefficient), volume, exact(row.tariff)
    )
    data = dict(
        contract=source.contract_id,
        revision=source.revision_id,
        term=source.id,
        name=source.name,
        origin=source_text(source.source_locator),
        tariff=display(source.tariff),
        coefficient=display(row.coefficient),
        proposed=display(proposed),
        difference=display(tariff - proposed),
        assigned=display(raw),
        assignments=[
            dict(
                area=db.get(m.ContractArea, a.area_id).source_name if a.area_id else "Этап",
                source=source_text(a.source_locator),
                method=a.transfer_method,
                role=a.role,
                limit=display(a.stage_limit),
                amount=display(a.amount),
                share=str(Fraction(a.numerator, a.denominator)) if a.denominator else None,
            )
            for a in links
        ],
    )
    return Result(base, volume, cost, (), raw / mult), data


def _position(db, row, rc, result, sub, error, operands, previous):
    src = db.get(m.RateTerms, row.source_mk_term_id) if row.source_mk_term_id else row
    if not src:
        raise ValueError("Нет источника позиции")
    volume = result.volume if result else None
    amount = result.amount if result else None
    base = result.base if result else None
    before = previous.get((row.rc_id, row.area_id))
    doc = exact(row.amount) if row.amount is not None else None
    formula = []
    for i, t in enumerate(operands):
        op = db.get(m.ContractOp, t.op_id) if t.op_id else None
        factor = Fraction(t.numerator, t.denominator)
        part = result.inputs[i] if result and result.inputs else None
        formula.append(
            dict(
                op=t.op_id,
                area=t.area_id,
                name=op.name if op else "РЦ № " + (db.get(m.ContractRc, t.rc_id).position or "без номера"),
                rc=t.rc_id,
                unit=db.get(Unit, op.unit_id if op else src.unit_id).symbol,
                factor=display(factor),
                value=display(part / factor) if part is not None else None,
                contribution=display(part),
                subtract=bool(i and t.rc_id and row.method == "RESIDUAL_RC"),
            )
        )
    return dict(
        id=row.id,
        rc=row.rc_id,
        position=rc.position,
        name=row.name,
        scope=row.scope_level,
        work_id=src.work_id,
        work=db.get(Work, src.work_id).name,
        unit=db.get(Unit, src.unit_id).symbol,
        method=row.method,
        source=source_text(row.source_locator),
        area=db.get(m.ContractArea, row.area_id).source_name if row.area_id else None,
        formula=formula,
        sub=sub,
        error=error,
        raw_base=display(result.raw_base) if result else None,
        basis=compare(base, row.basis),
        volume=compare(volume, row.volume, before[0] if before else None),
        amount=compare(amount, doc, before[1] if before else None),
        match=result is not None
        and doc is not None
        and row.volume is not None
        and volume == exact(row.volume)
        and half_up(amount, 2) == half_up(doc, 2)
        and (row.basis is None or base == exact(row.basis)),
        tariff=display(row.tariff),
        raw_cost=display(volume * exact(row.tariff)) if result else None,
        multiple=display(row.multiplicity),
        proportion=str(Fraction(row.proportion_numerator, row.proportion_denominator))
        if row.proportion_denominator
        else None,
        scales=[row.base_scale, row.volume_scale, 2 if sub else row.money_scale],
        periods=[],
    )


def _records(db, contract, revision, previous):
    completed, stages, records, figures = {}, {}, {}, {}
    cached = {}
    for day, stop, picked in slices(db, contract, revision):
        rates = picked["rates"]
        for stage in picked["stages"]:
            key = stage.stage_id
            root = db.get(m.ContractStage, key)
            stages.setdefault(
                key,
                dict(
                    origin=stage.revision_id,
                    name=root.name,
                    number=root.number,
                    start=stage.valid_from,
                    end=stage.valid_to,
                    signed=stage.approved_amount,
                    lines=[],
                ),
            )
        errors = {}
        computed = {}
        if contract.kind == "MK":
            computed = terms.municipal_rates(
                db,
                rates,
                picked["quantities"],
                errors=errors,
                completed=[item for end, item in completed.values() if end and end <= day],
            )
        balances = reconcile(db, revision, rates, computed, picked["quantities"])
        if any(t.rounding_delta is not None for t in rates) and not errors and contract.kind == "MK":
            from dataclasses import replace

            try:
                _, values = terms._selected_municipal(
                    db,
                    rates,
                    picked["quantities"],
                    completed=[item for end, item in completed.values() if end and end <= day],
                )
                computed = {k: replace(v, amount=values[k]) for k, v in computed.items()}
            except ValueError as exc:
                for t in rates:
                    if t.rounding_delta is not None:
                        errors[t.rc_id + ":" + t.area_id] = str(exc)
        for row in rates:
            rc = db.get(m.ContractRc, row.rc_id)
            scope = (row.rc_id, row.area_id)
            error = errors.get(row.rc_id + (":" + row.area_id if row.area_id else ""))
            result, sub = computed.get(row.id), None
            if contract.kind == "SUB":
                try:
                    result, sub = _subscription(db, contract, revision, day, row, picked)
                except ValueError as exc:
                    error = str(exc)
            if row.id not in cached:
                cached[row.id] = db.scalars(
                    select(m.RateOperand)
                    .where(m.RateOperand.terms_id == row.id)
                    .order_by(m.RateOperand.position)
                ).all()
            stage = stages.get(rc.stage_id)
            if not stage:
                raise ValueError("Нет этапа для позиции")
            if result and row.area_id is None:
                completed[row.rc_id] = (stage["end"], (row.rc_id, contract.id, row.unit_id, result.volume))
            entry = _position(db, row, rc, result, sub, error, cached[row.id], previous)
            if result and contract.kind == "SUB":
                balances[row.id] = balance([(str(row.id), result.volume * exact(row.tariff))], row.amount)
                if balances[row.id]:
                    balances[row.id].update(name=row.name, residual="0", history=[], confirmed=False)
            entry.update(
                balance=balances.get(row.id),
                editable=row.revision_id == revision.id and revision.state == "DRAFT",
            )
            if error:
                entry["match"] = False
            if scope in records and (
                records[scope]["amount"] != entry["amount"] or records[scope]["volume"] != entry["volume"]
            ):
                records[scope].update(error="Разные условия периода. Уточните разбиение позиции", match=False)
                figures.pop(scope, None)
            elif result:
                figures[scope] = result.volume, result.amount
            if scope not in records:
                records[scope] = entry
                stage["lines"].append(entry)
            records[scope]["periods"].append(dict(start=day, end=stop, id=row.id, sub=sub))
    return stages, figures


def report(db, user, contract, revision):
    require_read(user)
    previous, budgets = {}, {}
    if revision.predecessor_id:
        prior = db.get(m.ContractRevision, revision.predecessor_id)
        prior_stages, previous = _records(db, contract, prior, {})
        for key, stage in prior_stages.items():
            if not all(r["amount"]["calc"] for r in stage["lines"]):
                continue
            budgets[key] = half_up(sum(Fraction(r["amount"]["calc"]) for r in stage["lines"]), 2)
    stages, _ = _records(db, contract, revision, previous)
    total = Fraction()
    valid = bool(stages)
    for key, stage in stages.items():
        rows = stage["lines"]
        basis = db.get(m.ContractRevision, stage.pop("origin"))
        stage["document"] = (
            basis.basis_document_id if has_permission(user, Permission.ARM2_DOCUMENT_VIEW) else None
        )
        stage["effective"] = basis.effective_from
        stage["document_date"] = basis.document_date
        rows.sort(key=lambda item: _order(item["position"]))
        value = None
        if rows and all(not r["error"] and r["amount"]["calc"] is not None for r in rows):
            value = half_up(sum(Fraction(r["amount"]["calc"]) for r in rows), 2)
            total += value
        else:
            valid = False
        stage["amount"] = compare(value, stage.pop("signed"), budgets.get(key))
        stage["match"] = stage["amount"]["delta"] == "0" and all(r["match"] for r in rows)
    summary = compare(
        total if valid else None, revision.signed_amount, sum(budgets.values()) if budgets else None
    )
    return dict(
        amount=summary,
        stages=sorted(stages.values(), key=lambda s: _order(str(s["number"]))),
        match=summary["delta"] == "0" and all(s["match"] for s in stages.values()),
    )


def require_read(user):
    if not all(
        has_permission(user, p)
        for p in (
            Permission.ARM2_CONTRACT_VIEW,
            Permission.ARM2_TERR_VIEW,
            Permission.ARM2_WORK_VIEW,
            Permission.ARM2_UNIT_VIEW,
        )
    ):
        raise ObjectAuthorizationError("Нет доступа к видам работ или единицам измерения")


def estimate(base, selected, multiple, tariff):
    volume = selected * multiple
    return dict(
        base=display(selected),
        percent=display(selected * 100 / base) if base else None,
        volume=display(volume),
        cost=display(volume * tariff),
    )


def detail(
    db,
    user,
    contract,
    revision,
    term_id,
    day,
    area=None,
    chosen=(),
    stage=False,
    components=(),
    *,
    picked=None,
):
    require_read(user)
    if not has_permission(user, Permission.ARM2_TERR_VIEW):
        raise ObjectAuthorizationError("Нет доступа к территориям")
    picked = picked or next(
        (p for start, stop, p in slices(db, contract, revision) if start <= day < stop), None
    )
    row = picked and next((r for r in picked["rates"] if r.id == term_id), None)
    if not row:
        raise ObjectNotFoundError("Нет такой позиции на выбранную дату")
    operands = db.scalars(
        select(m.RateOperand).where(m.RateOperand.terms_id == row.id).order_by(m.RateOperand.position)
    ).all()
    applicable = {a.area_id for a in picked["areas"] if row.area_id in (None, a.area_id)}
    inputs = {(q.area_id, q.op_id): q for q in picked["quantities"] if q.area_id in applicable}
    areas = _appendix_order([db.get(m.ContractArea, k) for k in sorted(applicable)], inputs.values())
    result = dict(areas=[], cells=[], estimate=None, complete=False)
    if row.method in ("DIRECT", "RESIDUAL_RC", "PROPORTIONAL_STAGE") or any(o.rc_id for o in operands):
        return result
    mult = exact(row.multiplicity) if row.multiplicity is not None else Fraction(1)
    tariff = exact(row.tariff)
    for a in areas:
        values, parts, by_cell, names = {}, [], defaultdict(dict), {}
        ok = True
        for t in operands:
            if t.area_id and t.area_id != a.id:
                continue
            q = inputs.get((a.id, t.op_id))
            factor = Fraction(t.numerator, t.denominator)
            v = exact(q.value) if q and q.value is not None else None
            op = db.get(m.ContractOp, t.op_id)
            part = dict(
                id=q.id if q else None,
                op=t.op_id,
                name=op.name,
                unit=db.get(Unit, op.unit_id).symbol,
                source=source_text(q.source_locator) if q else None,
                value=display(v),
                factor=display(factor),
                contribution=display(v * factor) if v is not None else None,
                version=None,
            )
            parts.append(part)
            if v is None:
                if not q:
                    ok = False
                continue
            values[t.op_id] = v
            if area != a.id:
                continue
            from app.arm2.contract_matrix import _cells

            physical = _cells(db, contract, q, day, None, ids=True)
            if not physical.get("complete") or physical.get("combined"):
                ok = False
                part["remaining"] = physical.get("remaining", display(v))
                continue
            part["version"] = next(ver for ver in physical["versions"] if ver["current"])
            part["origin"] = source_text(physical["source"])
            for item in physical["items"]:
                if item["share"] == "0":
                    continue
                names[item["id"]] = item["name"]
                by_cell[item["id"]][t.op_id] = (Fraction(item["volume"]), item["share"])
        if not parts:
            continue
        base = cell_base(operands, values, a.id) if values else None
        result["areas"].append(
            dict(
                id=a.id,
                name=a.source_name,
                parts=parts,
                base=display(base),
                amount=display(base * mult * tariff) if base is not None else None,
            )
        )
        if a.id != area or base is None:
            continue
        bases = {}
        for key in sorted(names, key=lambda k: _order(names[k])):
            data = by_cell[key]
            amount = cell_base(operands, {k: v[0] for k, v in data.items()}, a.id)
            bases[key] = amount
            result["cells"].append(
                dict(
                    id=key,
                    name=names[key],
                    base=display(amount),
                    once=display(amount * tariff),
                    stage_volume=display(amount * mult),
                    cost=display(amount * mult * tariff),
                    percent=display(amount * 100 / base) if base and ok else None,
                    items=[
                        dict(
                            name=part["name"],
                            physical=display(data[part["op"]][0]),
                            share=data[part["op"]][1],
                            factor=part["factor"],
                            value=display(data[part["op"]][0] * Fraction(part["factor"])),
                        )
                        for part in parts
                        if part["op"] in data
                    ],
                )
            )
        result["complete"] = ok and bool(bases) and sum(bases.values()) == base
        if chosen and components:
            raise ValueError("Выберите либо клетки, либо составляющие")
        if chosen:
            if not result["complete"] or not set(chosen) <= bases.keys():
                raise ValueError("Неполное распределение или клетки другой территории")
            selected = sum(bases[k] for k in set(chosen))
        elif components:
            if not set(components) <= values.keys():
                raise ValueError("Нет значения выбранного показателя")
            selected = cell_base(operands, {k: values[k] for k in set(components)}, a.id)
        else:
            continue
        result["estimate"] = estimate(base, selected, mult if stage else 1, tariff)
    if area and not any(a["id"] == area for a in result["areas"]):
        raise ValueError("Территория не относится к этой позиции")
    return result


def reconcile(db, revision, rates, computed, quantities):
    groups = defaultdict(list)
    for r in rates:
        if r.id in computed:
            groups[r.rc_id].append(r)
    balances = {}
    for records in groups.values():
        if len(records) > 1:
            if any(r.area_order is None or not r.area_id for r in records) or len(
                {r.area_order for r in records}
            ) != len(records):
                continue
            records.sort(key=lambda r: r.area_order)
        r = records[-1]
        parts = [(a.area_id or str(a.id), computed[a.id].volume * exact(a.tariff)) for a in records]
        scope = {a.area_id: db.get(m.ContractArea, a.area_id).source_name for a in records if a.area_id}
        if len(records) == 1 and not r.area_id and r.method in ("SUM_OP", "WEIGHTED_SUM_OP", "SINGLE_OP"):
            ops = db.scalars(select(m.RateOperand).where(m.RateOperand.terms_id == r.id)).all()
            by_area = defaultdict(dict)
            for q in quantities:
                if q.value is not None and any(
                    t.op_id == q.op_id and t.area_id in (None, q.area_id) for t in ops
                ):
                    by_area[q.area_id][q.op_id] = exact(q.value)
            areas = _appendix_order([db.get(m.ContractArea, k) for k in sorted(by_area)], quantities)
            if areas and not any(t.rc_id for t in ops):
                quota = [
                    (a.id, cell_base(ops, by_area[a.id], a.id) * exact(r.multiplicity or 1) * exact(r.tariff))
                    for a in areas
                ]
                if sum(v for _, v in quota) == parts[0][1]:
                    parts = quota
                    scope = {a.id: a.source_name for a in areas}
        signed = sum(exact(a.amount) for a in records) if all(a.amount is not None for a in records) else None
        check = balance(parts, signed)
        if not check:
            continue
        if len(parts) > 1 and len(records) == 1 and len({a.source_locator for a in areas}) != len(areas):
            check["possible"] = False
        token = hashlib.sha256(
            str((parts, signed, [(a.id, computed[a.id], a.tariff) for a in records])).encode()
        ).hexdigest()
        history = [
            entry
            for entry in revision.authored_conditions
            if entry.get("group") == "balance" and entry["term"] == r.id
        ]
        confirmed = bool(history and history[-1]["token"] == token and history[-1]["confirm"])
        check.update(
            token=token,
            confirmed=confirmed,
            history=history,
            name=scope.get(check["target"], r.name),
            residual="0" if confirmed else check["delta"],
            split=len(records) > 1,
        )
        if any(
            a.volume is None
            or exact(a.volume) != computed[a.id].volume
            or (a.basis is not None and exact(a.basis) != computed[a.id].base)
            for a in records
        ):
            check["possible"] = False
        balances[r.id] = check
    return balances


def change(db, user, identifier, revision_id, cmd):
    from decimal import Decimal

    from app.models import User

    store.lock_contract_writes(db)
    user = db.get(User, user.id, populate_existing=True)
    if (
        not user
        or not user.active
        or user.deleted_at
        or not has_permission(user, Permission.ARM2_CONTRACT_EDIT)
    ):
        raise ObjectAuthorizationError("Нет права изменять договор")
    c = store.get(db, "CONTRACT", identifier, write=True)
    rev = store.get(db, "CONTRACT-REV", revision_id, write=True)
    if rev.contract_id != c.id or rev.state != "DRAFT" or c.archive_state != "ACTIVE":
        raise ValueError("Можно изменять только черновик этого действующего договора")
    store.check_version(c, cmd.contract_version)
    store.check_version(rev, cmd.expected_version)
    before = report(db, user, c, rev)
    key = str(uuid4())
    reason = cmd.reason.strip()
    if not reason and cmd.save:
        raise ValueError("Укажите основание изменения")
    entry = dict(group="price", author=str(user.id), time=datetime.now(UTC).isoformat(), reason=reason)
    if cmd.op and (cmd.term or cmd.confirm is not None) or cmd.confirm is not None and cmd.fields:
        raise ValueError("Разделите изменение условий и подтверждение")
    if cmd.op:
        q = db.get(m.ContractOpValue, cmd.op)
        if not q or q.revision_id != rev.id or q.contract_id != c.id or set(cmd.fields) != {"value"}:
            raise ValueError("Выберите значение ОП текущего черновика")
        value = cmd.fields["value"]
        if value is None or exact(value) < 0:
            raise ValueError("Укажите неотрицательное значение ОП")
        entry.update(op=q.id, previous=display(q.value), value=value)
        store.save(
            db,
            user,
            "CONTRACT-OP-VALUE",
            dict(value=Decimal(value), status="VALUE" if exact(value) else "EXPLICIT_ZERO"),
            identifier=q.id,
            version=q.version,
            correlation_id=key,
        )
    else:
        row = db.get(m.RateTerms, cmd.term) if cmd.term else None
        if not row or row.contract_id != c.id or row.revision_id != rev.id:
            raise ValueError("Выберите позицию текущего черновика")
        entry.update(term=row.id)
        if cmd.confirm is not None:
            if not has_permission(user, Permission.ARM2_CONTRACT_APPROVE):
                raise ObjectAuthorizationError("Для балансировки нужны права утверждения")
            check = next(
                (x.get("balance") for s in before["stages"] for x in s["lines"] if x["id"] == row.id), None
            )
            if (
                not check
                or check["token"] != cmd.token
                or check["target"] != cmd.target
                or (cmd.confirm and (not check["possible"] or check["delta"] == "0"))
                or check["confirmed"] == cmd.confirm
            ):
                raise ValueError("Поправка неприменима. Повторите проверку расчёта")
            entry.update(
                group="balance", token=cmd.token, confirm=cmd.confirm, target=cmd.target, delta=check["delta"]
            )
            if check["split"]:
                row.rounding_delta = Decimal(check["delta"]) if cmd.confirm else None
                row.rounding_reason = reason if cmd.confirm else None
        else:
            if not cmd.fields or set(cmd.fields) - {
                "basis",
                "volume",
                "amount",
                "tariff",
                "multiplicity",
                "coefficient",
            }:
                raise ValueError("Выберите изменяемый реквизит")
            entry.update(fields=cmd.fields, previous={k: display(getattr(row, k)) for k in cmd.fields})
            for field, value in cmd.fields.items():
                if field == "coefficient" and c.kind != "SUB":
                    raise ValueError("Коэффициент относится к субподряду")
                if (
                    value is None
                    and field in ("tariff", "coefficient")
                    or value is not None
                    and (exact(value) < 0 or field in ("multiplicity", "coefficient") and exact(value) == 0)
                ):
                    raise ValueError("Проверьте значение и знак реквизита")
                setattr(row, field, None if value is None else Decimal(value))
            if c.kind == "MK" and row.method == "DIRECT" and row.basis is None and row.volume is None:
                raise ValueError("Укажите исходный объём")
    db.flush()
    if cmd.save:
        rev = update_object(
            db,
            object_type="CONTRACT-REV",
            object_id=rev.id,
            expected_version=cmd.expected_version,
            values={},
            principal=user,
            context=SaveContext("HUMAN", str(user.id), "arm2-contracts", key),
            partial=True,
            server_values={"authored_conditions": [*rev.authored_conditions, entry]},
        ).record
        store.advance_contract(db, user, c, key)
    after = report(db, user, c, rev)

    def differences(old, new):
        for k in ("basis", "volume", "amount"):
            if k in new:
                prev = old[k]["calc"]
                value = new[k]["calc"]
                new[k]["before"] = prev
                new[k]["change"] = display(Fraction(value) - Fraction(prev)) if value and prev else None

    differences(before, after)
    for old, new in zip(before["stages"], after["stages"], strict=True):
        differences(old, new)
        for a, b in zip(old["lines"], new["lines"], strict=True):
            differences(a, b)
    return dict(before=before, after=after, contract_version=c.version, revision_version=rev.version)
