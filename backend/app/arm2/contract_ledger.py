"""Period-scoped price matrices. All arithmetic precedes rendering and filtering."""

from collections import defaultdict
from fractions import Fraction as F

from sqlalchemy import select

from app.arm2 import contract_models as m
from app.arm2 import contract_price as price
from app.arm2 import contract_terms as terms
from app.arm2.contract_calc import Period, exact, half_up, remaining
from app.arm2.contract_price import display
from app.arm2.object_save import ObjectNotFoundError
from app.arm2.territory_models import Territory
from app.arm2.unit_models import Unit
from app.arm2.work_models import Work
from app.permissions import Permission, has_permission


def money(columns, applied, allow=True):
    """Round the control once. An application rounding difference is never a territorial correction."""
    active = [x for x in columns if x["cost"] is not None]
    if not active:
        return None
    precise = sum(F(c["cost"]) for c in active)
    control = half_up(precise, 2)
    rounded = sum(half_up(F(c["cost"]), 2) for c in active)
    delta = control - rounded
    for c in active:
        rounded_cost = half_up(F(c["cost"]), 2)
        last = c is active[-1]
        proposed = delta if last and allow else None
        correction = delta if last and applied else F()
        c.update(
            rounded=display(rounded_cost),
            proposal=display(proposed),
            applied=display(correction),
            forecast=display(rounded_cost + (proposed or 0)),
            final=display(rounded_cost + correction),
        )
    return dict(
        control=display(control),
        rounded=display(rounded),
        delta=display(delta),
        residual=display(0 if applied else delta),
        last=active[-1]["name"],
    )


def totals(cols):
    result = {}
    for k in (
        "base",
        "available",
        "volume",
        "original",
        "cost",
        "rounded",
        "proposal",
        "forecast",
        "applied",
        "final",
        "own",
    ):
        vals = [F(c[k]) for c in cols if c.get(k) is not None]
        result[k] = display(sum(vals)) if vals else None
    result["physical"] = {}
    for x in cols:
        for t in x["parts"]:
            if t["value"] is None:
                continue
            v = result["physical"].setdefault(t["op"], dict(value="0", contribution="0"))
            for k in ("value", "contribution"):
                v[k] = display(F(v[k]) + F(t[k]))
    return result


def selection(db, contract, revision, day):
    return next((p for start, end, p in price.slices(db, contract, revision) if start <= day < end), None)


def area_cells(db, user, contract, revision, day, area):
    from app.arm2.contract_matrix import _cells, _order

    price.require_read(user)
    active = selection(db, contract, revision, day)
    if not active or not any(a.area_id == area for a in active["areas"]):
        raise ObjectNotFoundError("Нет такого участка в периоде")
    cells = {}
    for q in active["quantities"]:
        if q.area_id != area or q.value is None:
            continue
        physical = _cells(db, contract, q, day, None, ids=True)
        if physical.get("combined"):
            continue
        for item in physical.get("items", []):
            if item["share"] != "0" and (item["share"] or F(item["volume"])):
                cells[item["id"]] = item["name"]
    return sorted(cells.values(), key=_order)


def targets(db, source, day):
    revisions = db.scalars(
        select(m.ContractRevision)
        .join(m.Contract, m.Contract.id == m.ContractRevision.contract_id)
        .where(
            m.Contract.kind == "SUB",
            m.ContractRevision.state == "APPROVED",
            m.ContractRevision.effective_from <= day,
        )
        .order_by(m.ContractRevision.effective_from.desc(), m.ContractRevision.approved_at.desc())
    ).all()
    result = defaultdict(list)
    for cid, v in {v.contract_id: v for v in reversed(revisions)}.items():
        c = db.get(m.Contract, cid)
        active = selection(db, c, v, day)
        if not active:
            continue
        mapping = {row.rc_id: row for row in active["rates"] if row.source_mk_term_id in source}
        if not mapping:
            continue
        related = {
            a.id: a
            for a in db.scalars(
                select(m.ContractAllocation).where(
                    m.ContractAllocation.sub_rc_id.in_(mapping.keys()),
                    m.ContractAllocation.contract_id == cid,
                )
            )
        }
        for a in active["allocations"]:
            link = related.get(a.allocation_id)
            if link is None:
                continue
            r = mapping.get(link.sub_rc_id)
            if r and link.source_mk_rc_id == source[r.source_mk_term_id].rc_id:
                result[r.source_mk_term_id].append((a, v, c, r))
    return result


def destination(row, v, c):
    return dict(term=row.id, revision=v.id, contract=c.id, number=c.number, name=c.name)


def transfer(a, source, available, day):
    item = terms._transfer(terms.snapshot_math(a), source.rc_id, Period(a.valid_from, a.valid_to))
    if item.access_only or available is None:
        return None
    return available - remaining(available, [item], source.rc_id, a.area_id, day)


def ledger(db, user, contract, revision, day, term=None, selected=None):
    price.require_read(user)
    active = selection(db, contract, revision, day)
    if active is None:
        raise ValueError("Дата вне периода работ")
    rates = [r for r in active["rates"] if term is None or r.id == term]
    if term is not None and not rates:
        raise ObjectNotFoundError("Нет позиции в этом периоде")
    sub = contract.kind == "SUB"
    sources = {r.id: db.get(m.RateTerms, r.source_mk_term_id) if sub else r for r in rates}
    outbound = targets(db, sources, day) if not sub else {}
    links = defaultdict(list)
    if sub:
        for a in active["allocations"]:
            links[db.get(m.ContractAllocation, a.allocation_id).sub_rc_id].append(a)
    cache = {}
    views = []
    for r in rates:
        src = sources[r.id]
        if not src or db.get(m.ContractRc, r.rc_id).source_mk_rc_id not in (None, src.rc_id):
            raise ValueError("Неверная связь с исходной позицией")
        mk = db.get(m.Contract, src.contract_id)
        origin = db.get(m.ContractRevision, src.revision_id) if sub else revision
        if sub and origin.state == "DRAFT":
            raise ValueError("Источник ещё не утверждён")
        if origin.id not in cache:
            cache[origin.id] = selection(db, mk, origin, day)
        current = cache[origin.id]
        if not current or src not in current["rates"]:
            raise ValueError("Недействующее основание расчёта")
        columns = price.detail(db, user, mk, origin, src.id, day, picked=current)["areas"]
        allocations = links[r.rc_id]
        if sub and not allocations:
            raise ValueError("Нет назначения по этой позиции")
        by_area = defaultdict(list)
        for a in allocations:
            by_area[a.area_id].append(a)
        if sub:
            columns = [col for col in columns if col["id"] in by_area]
        direct = not columns
        if direct:
            for aid in dict.fromkeys(
                [a.area_id for a in allocations] + [a.area_id for a, *_ in outbound.get(src.id, [])]
            ):
                if aid:
                    columns.append(
                        dict(id=aid, name=db.get(m.ContractArea, aid).source_name, parts=[], base=None)
                    )
        available = {}
        if not direct and src.scope_level != "STAGE" and src.volume is not None and origin.state != "DRAFT":
            available = terms._area_projection(db, src, current["quantities"], current["areas"])
        mk_rate = exact(src.tariff)
        multiplier = exact(src.multiplicity or 1)
        tariff = exact(r.tariff)
        root = db.get(m.ContractRc, r.rc_id)
        original = db.get(m.ContractRc, src.rc_id)
        stage = db.get(m.ContractStage, root.stage_id)
        entry = dict(
            id=r.id,
            work=db.get(Work, src.work_id).name,
            work_id=src.work_id,
            position=root.position,
            stage=stage.number,
            stage_name=stage.name,
            unit=db.get(Unit, src.unit_id).symbol,
            source=destination(src, origin, mk),
            current=destination(r, revision, contract),
            source_position=original.position,
            day=day,
            document=origin.basis_document_id
            if has_permission(user, Permission.ARM2_DOCUMENT_VIEW)
            else None,
            columns=columns,
            multiple=display(multiplier),
            source_tariff=display(mk_rate),
            tariff=display(tariff),
            outgoing=[],
            coefficient=display(r.coefficient),
            method=src.method,
        )
        for col in columns:
            aid = col["id"]
            territory = db.get(Territory, db.get(m.ContractArea, aid).territory_id)
            base = F(col["base"]) if col["base"] is not None else None
            value = available.get(aid, base * multiplier if base is not None else None)
            assigned = value
            if sub:
                parts = [transfer(a, src, value, day) for a in by_area[aid]]
                assigned = (
                    sum(x for x in parts if x is not None) if any(x is not None for x in parts) else None
                )
            col.update(
                region=territory.name,
                territory=territory.id,
                available=display(value),
                volume=display(assigned),
                cost=display(assigned * tariff) if assigned is not None else None,
                original=display(assigned * mk_rate) if assigned is not None else None,
                links=[],
                methods=[
                    a.transfer_method if a.role != "TERRITORY_ACCESS" else "ACCESS" for a in by_area[aid]
                ],
            )
            own = value
            for a, v, c, t in outbound.get(src.id, []):
                if a.area_id != aid:
                    continue
                qty = transfer(a, src, value, day)
                if qty is not None:
                    own -= qty
                col["links"].append(
                    dict(
                        **destination(t, v, c),
                        volume=display(qty),
                        cost=display(qty * exact(t.tariff)) if qty is not None else None,
                    )
                )
            col["own"] = display(own) if not sub else None
            col["own_cost"] = display(own * tariff) if not sub and own is not None else None
        for a, v, c, t in outbound.get(src.id, []):
            if a.area_id is None:
                entry["outgoing"].append(
                    dict(**destination(t, v, c), volume=display(transfer(a, src, exact(src.volume), day)))
                )
        if sub:
            calculated, data = price._subscription(db, contract, revision, day, r, active)
            raw = F(data["assigned"])
            entry.update(
                raw_tariff=display(mk_rate * exact(r.coefficient)),
                proposed=data["proposed"],
                application=dict(
                    raw_base=display(calculated.raw_base),
                    raw_cost=display(raw * tariff),
                    multiple=display(r.multiplicity or 1),
                    base=display(calculated.base),
                    volume=display(calculated.volume),
                    raw=display(calculated.volume * tariff),
                    amount=display(calculated.amount),
                    diff=display(calculated.volume - raw),
                    effect=display(calculated.amount - half_up(raw * tariff, 2)),
                    distributed=display(raw),
                    control=display(half_up(raw * tariff, 2)),
                ),
            )
        full = sum(F(x["cost"]) for x in columns if x["cost"] is not None)
        proof = None
        if not sub and not direct and full == exact(r.volume or 0) * tariff:
            calc = terms.municipal_rates(db, [r], current["quantities"], errors={})
            proof = price.reconcile(db, revision, [r], calc, current["quantities"]).get(r.id)
        entry["balance"] = money(
            columns, bool(proof and proof["confirmed"]), bool(proof and proof["possible"]) or sub
        )
        entry["total"] = totals(columns)
        entry["accessible"] = display(src.volume)
        entry["assignments"] = data["assignments"] if sub else []
        entry["subset"] = totals([x for x in columns if selected is None or x["id"] in selected])
        views.append(entry)
    return views
