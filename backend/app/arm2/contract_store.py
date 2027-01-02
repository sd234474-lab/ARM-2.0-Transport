"""Subject validation and common SAVE adapters for the contractual foundation."""

from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import select, text

from app.arm2 import contract_models as model
from app.arm2.contract_calc import exact
from app.arm2.contract_schema import _COLS, MODELS, _field
from app.arm2.counterparty_models import Counterparty
from app.arm2.document_file_models import (
    DocumentFile,
    DocumentFileCorrection,
    DocumentRevision,
    DocumentRevisionContext,
    RevisionFile,
)
from app.arm2.document_models import Document
from app.arm2.history_models import HistoryEvent
from app.arm2.ids import next_id
from app.arm2.object_registry import OBJECT_REGISTRY, ObjectReference
from app.arm2.object_save import (
    ObjectAuthorizationError,
    ObjectNotFoundError,
    ObjectVersionConflictError,
    SaveContext,
    create_object,
    update_object,
)
from app.arm2.organization_models import Organization
from app.arm2.territory_models import Cell, Territory
from app.arm2.unit_models import Unit
from app.arm2.unit_store import require_active_unit
from app.arm2.work_models import Work
from app.models import User
from app.permissions import Permission, has_permission

REFERENCE_TYPES = {
    model.Contract: {"customer_cp_id": "CP", "contractor_cp_id": "CP", "customer_org_id": "ORG",
                     "contractor_org_id": "ORG"},
    model.ContractRevision: {"predecessor_id": "CONTRACT-REV", "basis_document_id": "DOCUMENT"},
    model.ContractStage: {},
    model.ContractArea: {"territory_id": "TERR"},
    model.ContractOp: {"unit_id": "UNIT"},
    model.ContractOpValue: {"revision_id": "CONTRACT-REV", "op_id": "CONTRACT-OP", "area_id": "CONTRACT-AREA",
                            "supersedes_id": "CONTRACT-OP-VALUE"},
    model.ContractRc: {"stage_id": "CONTRACT-STAGE", "source_mk_rc_id": "CONTRACT-RC"},
    model.ContractAllocation: {"source_mk_rc_id": "CONTRACT-RC", "sub_rc_id": "CONTRACT-RC"},
    model.ContractCellVersion: {"op_id": "CONTRACT-OP", "territory_id": "TERR", "supersedes_id": "CONTRACT-CELL-VER"},
    model.ContractCellItem: {"version_id": "CONTRACT-CELL-VER", "cell_id": "CELL"},
}
_TARGETS = {**MODELS, "CP": Counterparty, "ORG": Organization, "UNIT": Unit, "TERR": Territory, "CELL": Cell,
            "DOCUMENT": Document, "WORK": Work}


def lock_contract_writes(db):
    # Stable lock order covers derived cross-contract and revision decisions.
    db.execute(text("SELECT pg_advisory_xact_lock(850910023)"))
    tables = sorted(cls.__tablename__ for cls in MODELS.values())
    db.execute(text("LOCK TABLE " + ", ".join(tables) + " IN ROW EXCLUSIVE MODE"))


def get(db, kind, identifier, *, write=False):
    OBJECT_REGISTRY.require(kind).validate_id(identifier)
    instance = db.get(_TARGETS[kind], identifier, with_for_update=write, populate_existing=write)
    if instance is None:
        raise ObjectNotFoundError("Связанная запись не найдена")
    return instance


_REFERENCE_ACCESS = {
    "CP": Permission.ARM2_CP_VIEW, "ORG": Permission.ARM2_ORG_VIEW, "UNIT": Permission.ARM2_UNIT_VIEW,
    "TERR": Permission.ARM2_TERR_VIEW, "CELL": Permission.ARM2_TERR_VIEW,
    "DOCUMENT": Permission.ARM2_DOCUMENT_VIEW, "WORK": Permission.ARM2_WORK_VIEW,
}
_STABLE_SCOPE = {
    "CONTRACT-OP-VALUE": {"revision_id", "op_id", "area_id"},
    "CONTRACT-RC": {"stage_id", "source_mk_rc_id"},
    "CONTRACT-ALLOC": {"source_mk_rc_id", "sub_rc_id"},
    "CONTRACT-CELL-VER": {"op_id", "territory_id"},
    "CONTRACT-CELL-ITEM": {"version_id", "cell_id"},
}


def require_reference_access(user, kind):
    permission = _REFERENCE_ACCESS.get(kind)
    if permission is not None and not has_permission(user, permission):
        raise ObjectAuthorizationError("Нет права выбирать запись из связанного справочника")


def _basis(db, values):
    document_id = values["basis_document_id"]
    revision_id = values["basis_document_revision_id"]
    if document_id is None and revision_id is None:
        return
    if not document_id or not revision_id:
        raise ValueError("Выберите принятую редакцию документа-основания")
    doc = get(db, "DOCUMENT", document_id, write=True)
    revision = db.get(DocumentRevision, revision_id)
    context = db.get(DocumentRevisionContext, revision_id)
    parent = ("CONTRACT", values["contract_id"])
    if (doc.parent_type, doc.parent_id) != parent or revision is None or (
        context is None or (context.parent_type, context.parent_id) != parent
    ):
        raise ValueError("Основание должно принадлежать этому договору")
    files = db.scalars(select(RevisionFile.file_id).where(
        RevisionFile.revision_id == revision_id, RevisionFile.document_id == document_id,
    ).order_by(RevisionFile.position)).all()
    if (revision.document_id != document_id or not files or list(files) != revision.file_ids
            or db.scalar(select(DocumentFileCorrection.file_id).where(
                DocumentFileCorrection.file_id.in_(files),
            ).limit(1))):
        raise ValueError("В основании нет принятого и проверяемого комплекта файлов")


def _initial_amendment(db, contract, values):
    # The first numerical snapshot may rest on a single accepted bundle:
    # underlying municipal contract first, effective amendment second.
    if values["basis_kind"] != "AMENDMENT" or values["predecessor_id"] is not None:
        return
    if (contract.kind != "MK" or not contract.service_from or values["effective_from"] != contract.service_from
            or not values["document_date"] or not values["basis_document_revision_id"]):
        raise ValueError("Для первого расчёта по ДС нужен МК и применимость с начала работ")
    revision = db.get(DocumentRevision, values["basis_document_revision_id"])
    if len(revision.file_ids) != 2 or len(set(db.scalars(select(DocumentFile.sha256).where(
        DocumentFile.id.in_(revision.file_ids), DocumentFile.document_id == revision.document_id,
    )))) != 2:
        raise ValueError("Примите одним комплектом исходный контракт и дополнительное соглашение")


def _refs(kind, db, current, values):
    lock_contract_writes(db)
    cls = MODELS[kind]
    types = dict(REFERENCE_TYPES[cls])
    if "contract_id" in values:
        types["contract_id"] = "CONTRACT"
    output = []
    resolved = {}
    for field, referenced in types.items():
        identifier = values[field]
        if identifier is None:
            continue
        row = get(db, referenced, identifier)
        if current is None or getattr(current, field) != identifier:
            if getattr(row, "archive_state", None) in {"ARCHIVED", "Архивный"} or getattr(row, "state", None) == "ARCHIVED":
                raise ValueError("Архивная запись недоступна для нового назначения")
            if referenced == "UNIT":
                require_active_unit(db, row)
        resolved[field] = row
        output.append(ObjectReference(referenced, identifier, field))
    if kind == "CONTRACT":
        if values["kind"] not in {"MK", "SUB"}:
            raise ValueError("Выберите тип договора")
        forbidden = ("customer_org_id", "contractor_cp_id") if values["kind"] == "MK" else (
            "customer_cp_id", "contractor_org_id", "ikz", "eis_url",
        )
        if any(values[field] is not None for field in forbidden):
            raise ValueError("Стороны или реквизиты не соответствуют типу договора")
        if current is not None and current.kind != values["kind"] and db.scalar(
            select(model.ContractRevision.id).where(model.ContractRevision.contract_id == current.id).limit(1),
        ):
            raise ValueError("Тип договора с редакциями изменить нельзя")
        if current is not None and db.scalar(select(model.ContractRevision.id).where(
            model.ContractRevision.contract_id == current.id, model.ContractRevision.state != "DRAFT",
        ).limit(1)) and any(
            getattr(current, field) != value for field, value in values.items()
            if field not in {"archive_state", "note", "revision_epoch"}
        ):
            raise ValueError("Утверждённые реквизиты изменяются в новой редакции")
        if values["eis_url"] and urlsplit(values["eis_url"]).scheme != "https":
            raise ValueError("Укажите ссылку ЕИС по HTTPS")
        if values["archive_state"] not in {"ACTIVE", "ARCHIVED"}:
            raise ValueError("Выберите допустимое состояние договора")
        if values["service_from"] and values["service_to"] and values["service_to"] < values["service_from"]:
            raise ValueError("Окончание работ должно быть не раньше начала")
    if kind == "CONTRACT-REV":
        _basis(db, values)
        if values["basis_kind"] not in {"ORIGINAL", "AMENDMENT"} or (
            values["basis_kind"] == "ORIGINAL" and values["predecessor_id"] is not None
        ):
            raise ValueError("Выберите основание и предыдущую редакцию")
        _initial_amendment(db, resolved["contract_id"], values)
        previous = resolved.get("predecessor_id")
        if previous is not None and previous.state not in {"APPROVED", "HISTORICAL"}:
            raise ValueError("Соглашение должно ссылаться на утверждённую редакцию")
    if kind == "CONTRACT-OP" and resolved["contract_id"].kind != "MK":
        raise ValueError("Первичный физический показатель принадлежит муниципальному контракту")
    if kind == "CONTRACT-RC":
        source = resolved.get("source_mk_rc_id")
        if (resolved["contract_id"].kind == "MK") != (source is None):
            raise ValueError("Для субподрядной строки требуется исходная строка муниципального контракта")
        if source is not None and get(db, "CONTRACT", source.contract_id).kind != "MK":
            raise ValueError("Исходная строка должна принадлежать муниципальному контракту")
    if kind == "CONTRACT-ALLOC":
        if (resolved["contract_id"].kind != "SUB"
                or resolved["sub_rc_id"].source_mk_rc_id != resolved["source_mk_rc_id"].id):
            raise ValueError("Проверьте исходную и субподрядную строки назначения")
    if "contract_id" in values:
        for field in ("predecessor_id", "revision_id", "stage_id", "op_id", "supersedes_id", "sub_rc_id", "area_id"):
            row = resolved.get(field)
            if row is not None and row.contract_id != values["contract_id"]:
                raise ValueError("Связанная запись относится к другому договору")
    if kind == "CONTRACT-OP-VALUE" and resolved["revision_id"].state != "DRAFT":
        raise ValueError("Условия утверждённой редакции защищены")
    if kind == "CONTRACT-OP-VALUE":
        quantity, status = values["value"], values["status"]
        if not ((status == "MISSING" and quantity is None) or (status == "EXPLICIT_ZERO" and quantity == 0)
                or (status == "VALUE" and quantity is not None and quantity > 0)):
            raise ValueError("Укажите объём или явно отметьте отсутствие значения")
        former = resolved.get("supersedes_id")
        if former is not None and (former.op_id != values["op_id"] or former.area_id != values["area_id"]):
            raise ValueError("Ссылка на замену относится к другому показателю или территории")
    if kind == "CONTRACT-CELL-VER":
        if values["method"] not in {"EVEN", "SHARES", "PHYSICAL"}:
            raise ValueError("Выберите способ распределения объёма")
        if values["certainty"] not in {"CONDITIONAL", "REFINED", "PASSPORT"}:
            raise ValueError("Выберите степень подтверждения распределения")
        if values["coverage"] not in {"COMPLETE", "INCOMPLETE"}:
            raise ValueError("Укажите полноту распределения объёма")
        former = resolved.get("supersedes_id")
        if former is not None and (former.op_id != values["op_id"] or former.territory_id != values["territory_id"]):
            raise ValueError("Прежнее распределение относится к другому показателю или территории")
    if kind == "CONTRACT-CELL-ITEM" and resolved["version_id"].state != "DRAFT":
        raise ValueError("Утверждённое распределение защищено")
    return tuple(output)


class ContractAdapter:
    def __init__(self, kind, cls):
        self.kind = kind
        self.cls = cls

    def normalize(self, values):
        result = {}
        for key, value in values.items():
            if isinstance(value, str):
                if "\x00" in value:
                    raise ValueError("Текст содержит недопустимый символ")
                value = value.strip() or None
            if value is not None:
                field = _field(_COLS[self.kind][key])
                if field.types == (Decimal,):
                    exact(value)
                    value = Decimal(value)
                if field.types == (date,) and isinstance(value, str):
                    value = date.fromisoformat(value)
            if value is None and not _COLS[self.kind][key].nullable:
                raise ValueError("Заполните обязательные поля")
            result[key] = value
        start, end = result.get("valid_from"), result.get("valid_to")
        if end is not None and (start is None or end <= start):
            raise ValueError("Конец периода должен быть позже начала")
        return result

    def create_record(self, db, values):
        if self.kind in {"CONTRACT-REV", "CONTRACT-CELL-VER"}:
            values = {**values, "state": "DRAFT", "approved_at": None}
        row = self.cls(id=next_id(db, self.kind), **values)
        db.add(row)
        db.flush()
        return row

    def lock_record(self, db, object_id):
        lock_contract_writes(db)
        return get(db, self.kind, object_id, write=True)

    def apply(self, record, values):
        if getattr(record, "state", "DRAFT") != "DRAFT":
            raise ValueError("Утверждённая версия защищена")
        fixed_scope = _STABLE_SCOPE.get(self.kind, set()) | {"contract_id"}
        for field, value in values.items():
            if field in fixed_scope and value != getattr(record, field):
                raise ValueError("Владелец записи неизменяем")
            setattr(record, field, value)


_ADAPTERS = {kind: ContractAdapter(kind, cls) for kind, cls in MODELS.items()}
_RULES = {kind: partial(_refs, kind) for kind in MODELS}


def register_contract_adapters(registry):
    for kind, adapter in _ADAPTERS.items():
        registry.attach_adapter(kind, adapter, reference_rules=(_RULES[kind],))


def save(db, user, kind, values, *, identifier=None, version=None, correlation_id=None):
    lock_contract_writes(db)
    cls = MODELS[kind]
    principal = db.get(User, user.id, populate_existing=True)
    if principal is None or not principal.active or principal.deleted_at or not has_permission(
        principal, Permission.ARM2_CONTRACT_EDIT,
    ):
        raise ObjectAuthorizationError("Нет права изменять договор")
    current = None if identifier is None else get(db, kind, identifier, write=True)
    for field, referenced in REFERENCE_TYPES[cls].items():
        if values.get(field) is not None and (current is None or values[field] != getattr(current, field)):
            require_reference_access(principal, referenced)
    context = SaveContext("HUMAN", str(user.id), "arm2-contracts", correlation_id)
    if identifier is None:
        return create_object(db, object_type=kind, values=values, principal=user, context=context).record
    return update_object(db, object_type=kind, object_id=identifier, expected_version=version, values=values,
                         principal=user, context=context, partial=True).record


def check_version(row, expected):
    if type(expected) is not int or expected != row.version:
        raise ObjectVersionConflictError("Запись изменилась. Откройте актуальную карточку")


def save_revision(db, user, contract_id, values, *, contract_version, identifier=None, version=None):
    lock_contract_writes(db)
    contract = get(db, "CONTRACT", contract_id, write=True)
    check_version(contract, contract_version)
    if contract.archive_state != "ACTIVE":
        raise ValueError("Редакции архивного договора доступны для чтения")
    if identifier is not None and get(db, "CONTRACT-REV", identifier).contract_id != contract_id:
        raise ObjectNotFoundError("Редакция договора не найдена")
    correlation_id = str(uuid4())
    with db.begin_nested():
        revision = save(db, user, "CONTRACT-REV", {**values, "contract_id": contract_id},
                        identifier=identifier, version=version, correlation_id=correlation_id)
        if identifier is None or revision.version != version:
            advance_contract(db, user, contract, correlation_id)
    return contract, revision


def advance_contract(db, user, contract, correlation_id):
    return update_object(
        db, object_type="CONTRACT", object_id=contract.id, expected_version=contract.version,
        values={}, principal=user, context=SaveContext("HUMAN", str(user.id), "arm2-contracts", correlation_id),
        partial=True, server_values={"revision_epoch": contract.revision_epoch + 1},
    ).record


def add_condition(db, user, contract_id, revision_id, group, values, operands, *, identity, version, contract_version):
    from app.arm2.contract_terms import _TERM_KEYS, GROUPS, append_condition

    lock_contract_writes(db)
    contract = get(db, "CONTRACT", contract_id, write=True)
    revision = get(db, "CONTRACT-REV", revision_id, write=True)
    if revision.contract_id != contract.id:
        raise ObjectNotFoundError("Редакция договора не найдена")
    check_version(contract, contract_version)
    check_version(revision, version)
    if contract.archive_state != "ACTIVE" or revision.state != "DRAFT":
        raise ValueError("Условия можно добавлять только в черновик действующего договора")
    correlation_id = str(uuid4())
    with db.begin_nested():
        if identity is not None:
            if group not in _TERM_KEYS:
                raise ValueError("Для значения показателя выберите существующий показатель и территорию")
            row = save(db, user, _TERM_KEYS[group], {**identity, "contract_id": contract_id},
                       correlation_id=correlation_id)
            values = {**values, GROUPS[group][1]: row.id}
        if group == "quantities":
            row = save(db, user, "CONTRACT-OP-VALUE", {**values, "contract_id": contract_id,
                       "revision_id": revision.id}, correlation_id=correlation_id)
            from app.arm2.contract_terms import snapshot

            authored = {"group": group, **snapshot(row)}
        else:
            authored = append_condition(db, user, contract, revision, group, values, operands)
        next_revision = update_object(
            db, object_type="CONTRACT-REV", object_id=revision.id, expected_version=version, values={},
            principal=user, context=SaveContext("HUMAN", str(user.id), "arm2-contracts", correlation_id),
            partial=True, server_values={"authored_conditions": [*revision.authored_conditions, authored]},
        ).record
        advance_contract(db, user, contract, correlation_id)
    return contract, next_revision, authored


def approve_revision(db, user, contract_id, identifier, *, version, contract_version, correlation_id):
    from app.arm2.contract_terms import check_downstream, preview_revision

    lock_contract_writes(db)
    principal = db.get(User, user.id, populate_existing=True)
    if principal is None or not principal.active or principal.deleted_at or not has_permission(
        principal, Permission.ARM2_CONTRACT_APPROVE,
    ):
        raise ObjectAuthorizationError("Нет права утверждать редакции договора")
    revision = get(db, "CONTRACT-REV", identifier, write=True)
    if revision.contract_id != contract_id:
        raise ObjectNotFoundError("Редакция договора не найдена")
    contract = get(db, "CONTRACT", revision.contract_id, write=True)
    existing = db.scalars(select(HistoryEvent).where(HistoryEvent.correlation_id == correlation_id)).all()
    if existing:
        events = {(e.object_type, e.object_id, e.version_before) for e in existing
                  if e.actor_id == str(user.id) and e.source == "arm2-contract-approval" }
        expected = {("CONTRACT", contract.id, contract_version), ("CONTRACT-REV", revision.id, version)}
        if events != expected or len(existing) != 2:
            raise ObjectVersionConflictError("Ключ подтверждения уже использован для другой команды")
        return {e.object_type: e.version_after for e in existing}
    if revision.version != version or contract.version != contract_version:
        raise ObjectVersionConflictError("Договор или редакция изменились. Откройте актуальную карточку")
    if revision.state != "DRAFT":
        raise ObjectVersionConflictError("Редакция уже утверждена")
    if contract.archive_state != "ACTIVE" or not all((contract.number, contract.name, contract.subject,
            contract.customer_cp_id or contract.customer_org_id, contract.contractor_cp_id or contract.contractor_org_id,
            contract.service_from, contract.service_to)):
        raise ValueError("Заполните реквизиты, стороны и период действия договора")
    if contract.document_date is None or (
        revision.basis_kind == "ORIGINAL" and revision.document_date != contract.document_date
    ):
        raise ValueError("Укажите дату основного договора")
    if not all((revision.effective_from,
                revision.basis_document_id, revision.basis_document_revision_id)) or revision.signed_amount is None:
        raise ValueError("Укажите подписанное основание, дату применимости и сумму")
    another = db.scalar(select(model.ContractRevision.id).where(
        model.ContractRevision.contract_id == contract.id,
        model.ContractRevision.state != "DRAFT",
        model.ContractRevision.predecessor_id.is_not_distinct_from(revision.predecessor_id),
    ).limit(1))
    if another:
        raise ObjectVersionConflictError("Для этого основания уже утверждена редакция")
    now = datetime.now(UTC)
    with db.begin_nested():
        _basis(db, {field: getattr(revision, field) for field in
                   ("basis_document_id", "basis_document_revision_id", "contract_id")})
        _initial_amendment(db, contract, vars(revision))
        report = preview_revision(db, contract, revision, now=now)
        if report["total"] != exact(revision.signed_amount):
            raise ValueError("Итог по этапам расходится с подписанной суммой договора")
        if contract.kind == "MK":
            check_downstream(db, revision)
        context = SaveContext("HUMAN", str(user.id), "arm2-contract-approval", correlation_id)
        for kind, row, server_values in (
            ("CONTRACT-REV", revision, {"state": "APPROVED", "approved_at": now}),
            ("CONTRACT", contract, {"revision_epoch": contract.revision_epoch + 1}),
        ):
            update_object(db, object_type=kind, object_id=row.id, expected_version=row.version,
                          values={}, principal=user, context=context, partial=True, server_values=server_values)
    return {"CONTRACT": contract.version, "CONTRACT-REV": revision.version}
