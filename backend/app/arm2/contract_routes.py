"""Contract cards and their document parent endpoint."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr
from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from app.arm2 import contract_cells, contract_matrix, contract_price
from app.arm2 import contract_store as store
from app.arm2.contract_calc import Period, applicable_period, exact
from app.arm2.contract_models import (
    Contract,
    ContractAllocation,
    ContractArea,
    ContractCellItem,
    ContractCellVersion,
    ContractOp,
    ContractRc,
    ContractRevision,
    ContractStage,
    RateOperand,
    RateTerms,
)
from app.arm2.contract_terms import (
    GROUPS,
    condition_entries,
    geographic_breakdown,
    preview_revision,
    snapshot,
    timeline,
)
from app.arm2.counterparty_models import Counterparty
from app.arm2.document_file_routes import translated
from app.arm2.http_limits import bounded_route
from app.arm2.organization_models import Organization
from app.arm2.read_routes import _text_match
from app.arm2.territory_models import Cell, Territory
from app.arm2.unit_models import Unit
from app.arm2.work_models import Work
from app.auth import Db, require_permission
from app.models import User
from app.permissions import Permission, has_permission

router = APIRouter(prefix="/contract", route_class=bounded_route(64 * 1024, "Слишком большой запрос договора"))
Viewer = Annotated[User, Depends(require_permission(Permission.ARM2_CONTRACT_VIEW))]
Editor = Annotated[User, Depends(require_permission(Permission.ARM2_CONTRACT_EDIT))]


class ContractCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["MK", "SUB"]
    number: StrictStr | None = None
    name: StrictStr | None = None
    subject: StrictStr | None = None
    customer_cp_id: StrictStr | None = None
    customer_org_id: StrictStr | None = None
    contractor_cp_id: StrictStr | None = None
    contractor_org_id: StrictStr | None = None
    document_date: date | None = None
    signed_on: date | None = None
    service_from: date | None = None
    service_to: date | None = None
    term_end: date | None = None
    ikz: StrictStr | None = None
    eis_url: StrictStr | None = None
    archive_state: Literal["ACTIVE", "ARCHIVED"] = "ACTIVE"
    note: StrictStr | None = None


class ContractUpdate(ContractCreate):
    expected_version: StrictInt = Field(gt=0)


class ContractSearch(BaseModel):
    q: str = Field("", max_length=150)
    limit: int = Field(50, ge=1, le=100)
    offset: int = Field(0, ge=0, le=1000000)
    kind: Literal["MK", "SUB"] | None = None
    archive_state: Literal["ACTIVE", "ARCHIVED"] | None = None
    work_id: StrictStr | None = None
    approved: bool | None = None


PositiveVersion = Annotated[StrictInt, Field(gt=0)]
CellValue = StrictStr | StrictInt | None


class RevisionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: PositiveVersion
    basis_kind: Literal["ORIGINAL", "AMENDMENT"]
    predecessor_id: StrictStr | None = None
    basis_document_id: StrictStr | None = None
    basis_document_revision_id: StrictStr | None = None
    document_date: date | None = None
    signed_on: date | None = None
    effective_from: date | None = None
    signed_amount: StrictStr | None = None


class RevisionUpdate(RevisionWrite):
    expected_version: PositiveVersion


class RevisionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: PositiveVersion
    expected_version: PositiveVersion
    key: UUID


class ConditionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: PositiveVersion
    expected_version: PositiveVersion
    group: Literal["stages", "areas", "rates", "allocations", "quantities"]
    identity: dict[str, CellValue] | None = None
    values: dict[str, CellValue]
    operands: list[dict[str, CellValue]] = Field(default_factory=list, max_length=100)


class PhysicalWork(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: PositiveVersion
    name: StrictStr
    unit_id: StrictStr
    appendix_no: StrictStr | None = None
    note: StrictStr | None = None


class CellItemWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cell_id: StrictStr
    numerator: StrictInt | None = Field(default=None, ge=0, le=2**63 - 1)
    denominator: StrictInt | None = Field(default=None, gt=0, le=2**63 - 1)
    volume: StrictStr | None = None


class DistributionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: PositiveVersion
    op_id: StrictStr
    territory_id: StrictStr
    supersedes_id: StrictStr | None = None
    valid_from: date
    valid_to: date | None = None
    source_locator: StrictStr
    method: Literal["EVEN", "SHARES", "PHYSICAL"]
    certainty: Literal["CONDITIONAL", "REFINED", "PASSPORT"]
    coverage: Literal["COMPLETE", "INCOMPLETE"]
    notes: StrictStr | None = None
    basis_ids: list[StrictStr] = Field(min_length=1, max_length=100)
    items: list[CellItemWrite] = Field(min_length=1, max_length=200)


class DistributionApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: PositiveVersion
    expected_version: PositiveVersion


def _results(db, user, *, query=None, identifier=None):
    approved_price = select(ContractRevision.signed_amount).where(
        ContractRevision.contract_id == Contract.id, ContractRevision.state == "APPROVED",
    ).order_by(ContractRevision.approved_at.desc(), ContractRevision.id.desc()).correlate(Contract).limit(1).scalar_subquery()
    columns = [approved_price.label("approved_price")]
    joins = []
    for field in ("customer_cp", "customer_org", "contractor_cp", "contractor_org"):
        party_cls, permission = ((Counterparty, Permission.ARM2_CP_VIEW) if field.endswith("_cp")
                                 else (Organization, Permission.ARM2_ORG_VIEW))
        if has_permission(user, permission):
            party = aliased(party_cls)
            joins.append((party, party.id == getattr(Contract, field + "_id")))
            columns.append(party.name.label(field + "_name"))
    statement = select(Contract, *columns)
    for party, condition in joins:
        statement = statement.outerjoin(party, condition)
    if identifier is not None:
        statement = statement.where(Contract.id == identifier)
    if query is not None:
        if query.kind:
            statement = statement.where(Contract.kind == query.kind)
        if query.archive_state:
            statement = statement.where(Contract.archive_state == query.archive_state)
        if q := query.q.strip():
            statement = statement.where(or_(_text_match(Contract.name, q), _text_match(Contract.number, q)))
        if query.work_id:
            store.require_reference_access(user, "WORK")
            work = store.get(db, "WORK", query.work_id)
            source = aliased(RateTerms)
            statement = statement.where(select(RateTerms.id).outerjoin(source, source.id == RateTerms.source_mk_term_id)
                .where(RateTerms.contract_id == Contract.id,
                       or_(RateTerms.work_id == work.id, source.work_id == work.id)).exists())
        if query.approved is not None:
            predicate = select(ContractRevision.id).where(
                ContractRevision.contract_id == Contract.id, ContractRevision.state != "DRAFT",
            ).exists()
            statement = statement.where(predicate if query.approved else ~predicate)
    return statement


def _public(result, *, detail=False):
    row, *labels = result
    names = {key: label for key, label in zip(result._fields[1:], labels, strict=True)}
    base = {
        "id": row.id, "version": row.version, "kind": row.kind, "number": row.number,
        "name": row.name or row.number or "Договор без названия",
        "customer_name": names.get("customer_cp_name") or names.get("customer_org_name"),
        "contractor_name": names.get("contractor_cp_name") or names.get("contractor_org_name"),
        "service_from": row.service_from, "service_to": row.service_to, "archive_state": row.archive_state,
        "approved_price": format(names["approved_price"], "f") if names.get("approved_price") is not None else None,
    }
    if detail:
        base.update({field: getattr(row, field) for field in ContractCreate.model_fields})
        base["display_name"] = row.name or row.number or "Договор без названия"
    return base


@router.get("/search")
def search(db: Db, user: Viewer, query: Annotated[ContractSearch, Query()]):
    def operation():
        statement = _results(db, user, query=query)
        count = db.scalar(select(func.count()).select_from(statement.subquery()))
        total = db.scalar(select(func.count()).select_from(Contract))
        items = db.execute(statement.order_by(Contract.number.asc().nulls_last(), Contract.id)
                           .limit(query.limit).offset(query.offset))
        return {"items": [_public(item) for item in items], "matched": count, "total": total,
                "limit": query.limit, "offset": query.offset}
    return translated(db, operation)


@router.get("/{identifier}")
def get_record(identifier: str, db: Db, user: Viewer):
    def operation():
        row = store.get(db, "CONTRACT", identifier)
        return _public(db.execute(_results(db, user, identifier=row.id)).one(), detail=True)
    return translated(db, operation)


@router.post("", status_code=201)
def post_record(body: ContractCreate, db: Db, user: Editor):
    def operation():
        row = store.save(db, user, "CONTRACT", body.model_dump())
        result = _public(db.execute(_results(db, user, identifier=row.id)).one(), detail=True)
        db.commit()
        return result
    return translated(db, operation)


@router.put("/{identifier}")
def put_record(identifier: str, body: ContractUpdate, db: Db, user: Editor):
    def operation():
        row = store.save(db, user, "CONTRACT", body.model_dump(exclude={"expected_version"}, exclude_unset=True),
                         identifier=identifier, version=body.expected_version)
        result = _public(db.execute(_results(db, user, identifier=row.id)).one(), detail=True)
        db.commit()
        return result
    return translated(db, operation)


def _revision(db, identifier, revision_id):
    from app.arm2.object_save import ObjectNotFoundError

    record = store.get(db, "CONTRACT-REV", revision_id)
    if record.contract_id != identifier:
        raise ObjectNotFoundError("Редакция договора не найдена")
    return record


def _revision_public(row, user):
    profile = snapshot(row)
    profile.pop("authored_conditions")
    if not has_permission(user, Permission.ARM2_DOCUMENT_VIEW):
        profile["basis_document_id"] = None
        profile["basis_document_revision_id"] = None
    return profile


@router.get("/{identifier}/revisions")
def revisions(identifier: str, db: Db, user: Viewer,
              offset: Annotated[int, Query(ge=0, le=1000000)] = 0):
    def operation():
        contract = store.get(db, "CONTRACT", identifier)
        records = db.scalars(select(ContractRevision).where(ContractRevision.contract_id == contract.id)
                             .order_by(ContractRevision.approved_at.desc().nulls_first(), ContractRevision.id)
                             .offset(offset).limit(50))
        return [_revision_public(row, user) for row in records]
    return translated(db, operation)


@router.get("/{identifier}/revisions/{revision_id}")
def revision_detail(identifier: str, revision_id: str, db: Db, user: Viewer):
    return translated(db, lambda: _revision_public(_revision(db, identifier, revision_id), user))


def _write_revision(db, user, identifier, body, revision_id=None):
    values = body.model_dump(exclude={"expected_version", "contract_version"})
    if values["basis_document_id"] is not None:
        from app.arm2.document_store import parent_access

        parent_access(db, user, "CONTRACT", identifier)
    contract, revision = store.save_revision(db, user, identifier, values,
        contract_version=body.contract_version, identifier=revision_id, version=getattr(body, "expected_version", None))
    result = {"revision": _revision_public(revision, user), "contract_version": contract.version}
    db.commit()
    return result


@router.post("/{identifier}/revisions", status_code=201)
def post_revision(identifier: str, body: RevisionWrite, db: Db, user: Editor):
    return translated(db, lambda: _write_revision(db, user, identifier, body))


@router.put("/{identifier}/revisions/{revision_id}")
def put_revision(identifier: str, revision_id: str, body: RevisionUpdate, db: Db, user: Editor):
    return translated(db, lambda: _write_revision(db, user, identifier, body, revision_id))


@router.post("/{identifier}/revisions/{revision_id}/conditions", status_code=201)
def post_condition(identifier: str, revision_id: str, body: ConditionWrite, db: Db, user: Editor):
    def operation():
        if body.group == "rates" and body.values.get("rounding_delta") is not None:
            raise ValueError("Подтвердите поправку в расчёте цены")
        contract, revision, condition = store.add_condition(db, user, identifier, revision_id, body.group,
            body.values, body.operands, identity=body.identity, version=body.expected_version,
            contract_version=body.contract_version)
        result = {"condition": condition, "revision_version": revision.version, "contract_version": contract.version}
        db.commit()
        return result
    return translated(db, operation)


@router.get("/{identifier}/revisions/{revision_id}/preview")
def preview(identifier: str, revision_id: str, db: Db, _: Viewer):
    def operation():
        contract = store.get(db, "CONTRACT", identifier)
        revision = _revision(db, identifier, revision_id)
        if contract.service_from is None or contract.service_to is None:
            raise ValueError("Укажите период работ в договоре")
        report = preview_revision(db, contract, revision, now=datetime.now(UTC))
        total = report["total"]
        report["matches_signed_amount"] = (
            revision.signed_amount is not None and total == exact(revision.signed_amount)
        )
        report["total"] = format(total.numerator / Decimal(total.denominator), ".2f")
        report["signed_amount"] = None if revision.signed_amount is None else format(revision.signed_amount, "f")
        return report
    return translated(db, operation)


@router.post("/{identifier}/revisions/{revision_id}/approve")
def approve(identifier: str, revision_id: str, body: RevisionAction, db: Db, user: Editor):
    def operation():
        result = store.approve_revision(db, user, identifier, revision_id, version=body.expected_version,
                                       contract_version=body.contract_version, correlation_id=str(body.key))
        db.commit()
        return {"contract_version": result["CONTRACT"], "revision_version": result["CONTRACT-REV"]}
    return translated(db, operation)


@router.get("/{identifier}/physical-work")
def physical_work(identifier: str, db: Db, _: Viewer, offset: Annotated[int, Query(ge=0, le=1000000)] = 0):
    def operation():
        contract = store.get(db, "CONTRACT", identifier)
        return [snapshot(row) for row in db.scalars(select(ContractOp).where(ContractOp.contract_id == contract.id)
                 .order_by(ContractOp.name, ContractOp.id).offset(offset).limit(50))]
    return translated(db, operation)


@router.post("/{identifier}/physical-work", status_code=201)
def post_physical_work(identifier: str, body: PhysicalWork, db: Db, user: Editor):
    from uuid import uuid4

    def operation():
        store.lock_contract_writes(db)
        contract = store.get(db, "CONTRACT", identifier, write=True)
        store.check_version(contract, body.contract_version)
        if contract.archive_state != "ACTIVE":
            raise ValueError("Архивный договор доступен для чтения")
        correlation = str(uuid4())
        with db.begin_nested():
            row = store.save(db, user, "CONTRACT-OP", {"contract_id": contract.id,
                **body.model_dump(exclude={"contract_version"})}, correlation_id=correlation)
            store.advance_contract(db, user, contract, correlation)
        result = {"item": snapshot(row), "contract_version": contract.version}
        db.commit()
        return result
    return translated(db, operation)


def _distribution_result(contract, version, result):
    def ratio(value):
        return {"numerator": str(value.numerator), "denominator": str(value.denominator)}

    return {"contract_version": contract.version, "version": snapshot(version), "basis": ratio(result["basis"]),
            "remaining": ratio(result["remaining"]), "items": {key: ratio(v) for key, v in result["items"].items()}}


@router.post("/{identifier}/cell-versions", status_code=201)
def post_distribution(identifier: str, body: DistributionWrite, db: Db, user: Editor):
    def operation():
        contract, version, result = contract_cells.save_distribution(
            db, user, identifier, body.contract_version,
            body.model_dump(exclude={"contract_version", "items", "basis_ids"}),
            body.basis_ids, [item.model_dump() for item in body.items],
        )
        response = _distribution_result(contract, version, result)
        db.commit()
        return response
    return translated(db, operation)


@router.post("/{identifier}/cell-versions/{version_id}/approve")
def approve_distribution(identifier: str, version_id: str, body: DistributionApprove, db: Db, user: Editor):
    def operation():
        response = _distribution_result(*contract_cells.confirm(
            db, user, identifier, version_id, body.expected_version, body.contract_version,
        ))
        db.commit()
        return response
    return translated(db, operation)


_RECORDS = {"stages": ContractStage, "areas": ContractArea, "quantities": ContractOp, "rates": ContractRc}


def _section_data(db, user, contract, revision, section, offset):
    rows = timeline(db, contract.id, revision, {section})[section]
    key = GROUPS[section][1]
    data = []
    for row, origin in rows[offset:offset + 50]:
        root = db.get(_RECORDS[section], getattr(row, key))
        record = {"id": root.id, "from": row.valid_from, "to": row.valid_to, "current_revision": origin.id == revision.id}
        if section == "stages":
            record.update(name=root.name, number=root.number, amount=format(row.approved_amount, "f"))
        elif section == "areas":
            territory = db.get(Territory, root.territory_id) if has_permission(user, Permission.ARM2_TERR_VIEW) else None
            record.update(name=root.source_name, territory=territory.name if territory else None)
        elif section == "quantities":
            area = db.get(ContractArea, row.area_id)
            unit = db.get(Unit, root.unit_id) if has_permission(user, Permission.ARM2_UNIT_VIEW) else None
            record.update(name=root.name, area=area.source_name, unit=unit.symbol if unit else None,
                          volume=None if row.value is None else format(row.value, "f"), value_status=row.status,
                          condition_id=row.id)
        elif section == "rates":
            stage = db.get(ContractStage, root.stage_id)
            source = db.get(RateTerms, row.source_mk_term_id) if row.source_mk_term_id else row
            unit = db.get(Unit, source.unit_id) if source and has_permission(user, Permission.ARM2_UNIT_VIEW) else None
            work = db.get(Work, source.work_id) if source and has_permission(user, Permission.ARM2_WORK_VIEW) else None
            record.update(name=row.name, condition_id=row.id, stage=stage.name, number=root.position,
                          unit=unit.symbol if unit else None, work=work.name if work else None,
                          volume=None if row.volume is None else format(row.volume, "f"), tariff=format(row.tariff, "f"),
                          amount=None if row.amount is None else format(row.amount, "f"),
                          method=row.method)
        data.append(record)
    return {"items": data, "matched": len(rows)}


class PriceCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt
    contract_version: StrictInt
    save: bool = False
    term: StrictInt | None = None
    op: StrictStr | None = None
    fields: dict[str, StrictStr | None] = Field(default_factory=dict)
    reason: str = Field("", max_length=500)
    confirm: bool | None = None
    token: str | None = None
    target: str | None = None


@router.get("/{identifier}/revisions/{revision_id}/ledger-cells")
def ledger_cells(identifier: str, revision_id: str, day: date, area: str, db: Db, user: Viewer):
    from app.arm2 import contract_ledger

    return translated(
        db,
        lambda: contract_ledger.area_cells(
            db, user, store.get(db, "CONTRACT", identifier),
            _revision(db, identifier, revision_id), day, area,
        ),
    )


@router.get("/{identifier}/revisions/{revision_id}/ledger")
def ledger(
    identifier: str, revision_id: str, day: date, db: Db, user: Viewer,
    term: int | None = None, selected: Annotated[list[str] | None, Query()] = None,
):
    from app.arm2 import contract_ledger

    return translated(
        db,
        lambda: contract_ledger.ledger(
            db, user, store.get(db, "CONTRACT", identifier),
            _revision(db, identifier, revision_id), day, term, selected,
        ),
    )


@router.get("/{identifier}/revisions/{revision_id}/price")
def price(identifier: str, revision_id: str, db: Db, user: Viewer, history: bool = True):
    result = translated(
        db,
        lambda: contract_price.report(
            db, user, store.get(db, "CONTRACT", identifier), _revision(db, identifier, revision_id)
        ),
    )
    if not history:
        for stage in result["stages"]:
            for line in stage["lines"]:
                if line["balance"]:
                    line["balance"].pop("history", None)
    return result


@router.get("/{identifier}/revisions/{revision_id}/balance-history/{term}")
def balance_history(identifier: str, revision_id: str, term: int, db: Db, user: Viewer):
    def operation():
        contract_price.require_read(user)
        revision = _revision(db, identifier, revision_id)
        return [{k: row[k] for k in ("author", "time", "reason", "delta", "confirm")}
                for row in revision.authored_conditions if row.get("group") == "balance" and row.get("term") == term]

    return translated(db, operation)


@router.get("/{identifier}/revisions/{revision_id}/price/{term_id}")
def price_parts(
    identifier: str,
    revision_id: str,
    term_id: int,
    day: date,
    db: Db,
    user: Viewer,
    area: str | None = None,
    chosen: Annotated[list[str] | None, Query()] = None,
    stage: bool = False,
    components: Annotated[list[str] | None, Query()] = None,
):
    return translated(
        db,
        lambda: contract_price.detail(
            db,
            user,
            store.get(db, "CONTRACT", identifier),
            _revision(db, identifier, revision_id),
            term_id,
            day,
            area,
            chosen or (),
            stage,
            components or (),
        ),
    )


@router.post("/{identifier}/revisions/{revision_id}/price")
def price_update(identifier: str, revision_id: str, body: PriceCommand, db: Db, user: Editor):
    def operation():
        result = contract_price.change(db, user, identifier, revision_id, body)
        if body.save:
            db.commit()
        else:
            db.rollback()
        return result

    return translated(db, operation)


@router.get("/{identifier}/revisions/{revision_id}/matrix")
def op_matrix(identifier: str, revision_id: str, db: Db, user: Viewer, day: date | None = None):
    return translated(
        db,
        lambda: contract_matrix.matrix(
            db,
            user,
            store.get(db, "CONTRACT", identifier),
            _revision(db, identifier, revision_id),
            day,
        ),
    )


@router.get("/{identifier}/revisions/{revision_id}/matrix/{value_id}/{view}")
def op_details(identifier: str, revision_id: str, value_id: str, view: Literal["rates", "cells"],
               day: date, db: Db, user: Viewer, version_id: str | None = None):
    return translated(db, lambda: contract_matrix.expand(
        db, user, store.get(db, "CONTRACT", identifier), _revision(db, identifier, revision_id),
        day, value_id, view, version_id,
    ))


@router.get("/{identifier}/revisions/{revision_id}/conditions/{section}")
def condition_list(identifier: str, revision_id: str, section: Literal["stages", "areas", "quantities", "rates"],
                   db: Db, user: Viewer, offset: Annotated[int, Query(ge=0, le=1000000)] = 0):
    def operation():
        contract = store.get(db, "CONTRACT", identifier)
        revision = _revision(db, identifier, revision_id)
        return _section_data(db, user, contract, revision, section, offset)
    return translated(db, operation)


@router.get("/{identifier}/revisions/{revision_id}/conditions/{section}/previous")
def previous_conditions(identifier: str, revision_id: str, section: Literal["stages", "areas", "quantities", "rates"],
                        db: Db, user: Editor):
    def operation():
        contract = store.get(db, "CONTRACT", identifier)
        revision = _revision(db, identifier, revision_id)
        if revision.state != "DRAFT" or not revision.predecessor_id:
            return []
        prior = _revision(db, identifier, revision.predecessor_id)
        histories = timeline(db, contract.id, prior, {section})[section]
        options = []
        for row, origin in histories:
            if origin.state == "DRAFT":
                continue
            root = db.get(_RECORDS[section], getattr(row, GROUPS[section][1]))
            values = snapshot(row)
            for key in ("id", "contract_id", "revision_id", "version", "supersedes_id"):
                values.pop(key, None)
            operands = []
            if section == "rates":
                operands = [
                    {key: getattr(term, key) for key in ("op_id", "rc_id", "area_id", "numerator", "denominator")}
                    for term in db.scalars(select(RateOperand).where(RateOperand.terms_id == row.id)
                                           .order_by(RateOperand.position))
                ]
            name = getattr(row, "name", None) or getattr(root, "name", None) or root.source_name
            options.append({"id": row.id, "name": name, "values": values, "operands": operands})
        return options
    return translated(db, operation)


@router.get("/{identifier}/revisions/{revision_id}/rates/{rate_id}/applicability")
def applicable_rate(identifier: str, revision_id: str, rate_id: str, db: Db, user: Viewer,
                    start: date, calculation_date: date, end: date | None = None,
                    area_id: str | None = None, known_at: datetime | None = None, document_revision_id: str | None = None):
    def operation():
        from app.arm2.object_save import ObjectNotFoundError

        contract = store.get(db, "CONTRACT", identifier)
        revision = _revision(db, identifier, revision_id)
        rate = store.get(db, "CONTRACT-RC", rate_id)
        if rate.contract_id != contract.id:
            raise ObjectNotFoundError("Расчётная строка договора не найдена")
        if area_id and store.get(db, "CONTRACT-AREA", area_id).contract_id != contract.id:
            raise ObjectNotFoundError("Территория договора не найдена")
        if known_at is not None and known_at.tzinfo is None:
            raise ValueError("Укажите часовой пояс даты расчёта")
        document_allowed = has_permission(user, Permission.ARM2_DOCUMENT_VIEW)
        if document_revision_id:
            store.require_reference_access(user, "DOCUMENT")
        raw = timeline(db, contract.id, revision, {"rates"})["rates"]
        rows = [(row, origin) for row, origin in raw if row.rc_id == rate.id and origin.approved_at is not None]
        pairs = condition_entries("rates", rows, pending_at=datetime.now(UTC))
        record_by_id = {cond.id: row for row, cond in pairs}
        segments = applicable_period(
            [cond for _, cond in pairs], rate.id, Period(start, end), calculation_date,
            area=area_id, known_at=known_at, basis=document_revision_id,
        )
        return [{"valid_from": window.start, "valid_to": window.end,
                 "basis_document_revision_id": cond.basis if document_allowed else None,
                 "name": record_by_id[cond.id].name, "volume": format(record_by_id[cond.id].volume, "f"),
                 "tariff": format(record_by_id[cond.id].tariff, "f"), "amount": format(record_by_id[cond.id].amount, "f")}
                for window, cond in segments]
    return translated(db, operation)


@router.get("/{identifier}/revisions/{revision_id}/rates/{rate_id}/breakdown")
def rate_breakdown(identifier: str, revision_id: str, rate_id: str, db: Db, user: Viewer,
                   day: date, calculation_date: date, level: Literal["AREA", "CELL"],
                   area_id: str | None = None, known_at: datetime | None = None):
    def operation():
        from app.arm2.object_save import ObjectNotFoundError

        contract = store.get(db, "CONTRACT", identifier)
        revision = _revision(db, identifier, revision_id)
        rate = store.get(db, "CONTRACT-RC", rate_id)
        if rate.contract_id != contract.id:
            raise ObjectNotFoundError("Расчётная строка договора не найдена")
        if known_at is not None and known_at.tzinfo is None:
            raise ValueError("Укажите часовой пояс даты расчёта")
        rows = geographic_breakdown(db, contract, revision, rate.id, day=day, calculation_date=calculation_date,
                                    level=level, area_id=area_id, known_at=known_at)
        return [
            {"area": db.get(ContractArea, row["area"]).source_name,
             "cell": db.get(Cell, row["cell"]).name if row.get("cell") and has_permission(user, Permission.ARM2_TERR_VIEW) else None,
             **{key: {"numerator": str(row[key].numerator), "denominator": str(row[key].denominator)}
                for key in ("volume", "cost")}}
            for row in rows
        ]
    return translated(db, operation)


@router.get("/{identifier}/links")
def contract_links(identifier: str, db: Db, _: Viewer, offset: Annotated[int, Query(ge=0, le=1000000)] = 0):
    def operation():
        contract = store.get(db, "CONTRACT", identifier)
        municipal = aliased(ContractRc)
        subcontract = aliased(ContractRc)
        target = aliased(Contract)
        statement = select(ContractAllocation, municipal, subcontract, target).join(
            municipal, municipal.id == ContractAllocation.source_mk_rc_id,
        ).join(subcontract, subcontract.id == ContractAllocation.sub_rc_id)
        if contract.kind == "MK":
            statement = statement.join(target, target.id == subcontract.contract_id).where(
                municipal.contract_id == contract.id,
            )
        else:
            statement = statement.join(target, target.id == municipal.contract_id).where(
                subcontract.contract_id == contract.id,
            )
        count = db.scalar(select(func.count()).select_from(statement.subquery()))
        entries = db.execute(statement.order_by(target.number, ContractAllocation.id).offset(offset).limit(50))
        return {"matched": count, "items": [
            {"id": allocation.id, "related_id": other.id, "name": other.name, "number": other.number,
             "initial_position": mk.position, "subcontract_position": sub.position}
            for allocation, mk, sub, other in entries
        ]}
    return translated(db, operation)


@router.get("/{identifier}/sources")
def source_rates(identifier: str, db: Db, user: Viewer,
                 q: Annotated[str, Query(max_length=150)] = "", offset: Annotated[int, Query(ge=0, le=1000000)] = 0):
    def operation():
        contract = store.get(db, "CONTRACT", identifier)
        if contract.kind != "SUB":
            raise ValueError("Исходные строки подбираются для договора субподряда")
        query = select(RateTerms, Contract, ContractStage).join(
            ContractRevision, ContractRevision.id == RateTerms.revision_id,
        ).join(ContractRc, ContractRc.id == RateTerms.rc_id).join(
            ContractStage, ContractStage.id == ContractRc.stage_id,
        ).join(Contract, Contract.id == RateTerms.contract_id).where(
            Contract.kind == "MK", Contract.archive_state == "ACTIVE", ContractRevision.state == "APPROVED",
        )
        if q.strip():
            query = query.where(or_(_text_match(Contract.number, q.strip()), _text_match(RateTerms.name, q.strip())))
        results = db.execute(query.order_by(Contract.number, ContractStage.number, RateTerms.name,
                                           RateTerms.valid_from.desc()).offset(offset).limit(50))
        return [
            {"id": row.id, "rate_id": row.rc_id, "name": row.name, "stage": stage.name, "number": mk.number,
             "tariff": format(row.tariff, "f"), "from": row.valid_from, "to": row.valid_to,
             "work": db.get(Work, row.work_id).name if row.work_id and has_permission(user, Permission.ARM2_WORK_VIEW) else None,
             "unit": db.get(Unit, row.unit_id).symbol if row.unit_id and has_permission(user, Permission.ARM2_UNIT_VIEW) else None}
            for row, mk, stage in results
        ]
    return translated(db, operation)


@router.get("/{identifier}/physical-work/{op_id}/cell-versions")
def list_distributions(identifier: str, op_id: str, db: Db, user: Viewer,
                       offset: Annotated[int, Query(ge=0, le=1000000)] = 0):
    def operation():
        from app.arm2.object_save import ObjectNotFoundError

        contract = store.get(db, "CONTRACT", identifier)
        work = store.get(db, "CONTRACT-OP", op_id)
        if work.contract_id != contract.id:
            raise ObjectNotFoundError("Показатель договора не найден")
        versions = db.scalars(select(ContractCellVersion).where(ContractCellVersion.op_id == op_id)
                             .order_by(ContractCellVersion.valid_from.desc(), ContractCellVersion.id)
                             .offset(offset).limit(50)).all()
        names_allowed = has_permission(user, Permission.ARM2_TERR_VIEW)
        return [{"id": row.id, "from": row.valid_from, "to": row.valid_to, "state": row.state,
                 "coverage": row.coverage, "certainty": row.certainty,
                 "territory": db.get(Territory, row.territory_id).name if names_allowed else None}
                for row in versions]
    return translated(db, operation)


@router.get("/{identifier}/cell-versions/{version_id}")
def distribution_detail(identifier: str, version_id: str, db: Db, user: Viewer):
    def operation():
        from app.arm2.object_save import ObjectNotFoundError

        contract = store.get(db, "CONTRACT", identifier)
        version = store.get(db, "CONTRACT-CELL-VER", version_id)
        if version.contract_id != contract.id:
            raise ObjectNotFoundError("Версия распределения не найдена")
        data = _distribution_result(contract, version, contract_cells.projection(db, contract, version))
        if has_permission(user, Permission.ARM2_TERR_VIEW):
            names = db.execute(select(Cell.id, Cell.name).join(ContractCellItem, ContractCellItem.cell_id == Cell.id)
                               .where(ContractCellItem.version_id == version.id)).all()
            data["cell_names"] = dict(names)
        return data
    return translated(db, operation)
