"""One-time transactional application of a private contractual manifest."""

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, or_, select, text

from app.arm2 import contract_cells, contract_store
from app.arm2 import document_file_storage as files
from app.arm2.contract_calc import exact
from app.arm2.contract_input import (
    PARTY_ACTIONS,
    ManifestError,
    MetkaWorkInput,
    _verified_local,
    dry_run,
    party_input,
    read_manifest,
)
from app.arm2.contract_models import (
    Contract,
    ContractImportReceipt,
    ContractOpValue,
    ContractRevision,
    RateTerms,
    StageTerms,
)
from app.arm2.contract_terms import preview_revision
from app.arm2.counterparty_models import Counterparty
from app.arm2.counterparty_store import create_counterparty
from app.arm2.deletion_relations import deletion_policies, lock_writes, registered_models
from app.arm2.document_file_models import DocumentFile
from app.arm2.document_file_store import publish_prepared_revision_in_transaction
from app.arm2.document_kind_models import DocumentKind
from app.arm2.document_kind_store import create_document_kind
from app.arm2.document_store import parent_access
from app.arm2.ids import is_canonical_id, next_id
from app.arm2.object_save import ObjectAuthorizationError, SaveContext
from app.arm2.organization_models import Organization
from app.arm2.organization_store import create_organization
from app.arm2.work_models import Work
from app.arm2.work_store import save_work
from app.config import settings
from app.domain import audit
from app.models import User, WorkType
from app.permissions import Permission, has_permission
from app.work_types import work_dict

BASE = "e47ec95cc7ded2a8839d946a78b0bcaf54ec4f95"
TARGET_DB = "arm2_issue101_test"
TARGET_PROJECT = "arm2-issue101-test"

_WITNESSES = {
    "CP": {"name", "inn"}, "ORG": {"name", "inn"}, "UNIT": {"name", "symbol"},
    "TERR": {"name", "source_id"}, "CELL": {"name", "source_id"},
    "DOC-KIND": {"name"}, "METKA-WORK": {"name", "code"},
}
_LINKS = {"stages": "stage_id", "areas": "area_id", "rates": "rc_id", "allocations": "allocation_id",
          "quantities": "id"}


def _scope(db, manifest, *, project, image_sha, expected_sha):
    revision = db.scalar(text("SELECT version_num FROM alembic_version"))
    database = db.scalar(select(func.current_database()))
    if (settings().app_env != "test" or settings().arm2_document_storage_provider != "LOCAL"
            or database != TARGET_DB or revision not in {"0080", "0081"} or project != TARGET_PROJECT
            or manifest.target != TARGET_PROJECT or manifest.base_sha != BASE
            or image_sha != expected_sha or len(expected_sha) != 40
            or any(c not in "0123456789abcdef" for c in expected_sha)):
        raise ManifestError("Не подтверждён целевой контур, миграция, файловый провайдер или образ")


def _reused(db, rows):
    result = {}
    seen = set()
    for entry in rows:
        key = entry.kind, entry.identifier
        if key in seen or entry.witness_field not in _WITNESSES[entry.kind]:
            raise ManifestError(f"Проверьте однозначность существующей записи {entry.key}")
        seen.add(key)
        if entry.kind in {"METKA-WORK", "DOC-KIND"}:
            row = db.get(WorkType if entry.kind == "METKA-WORK" else DocumentKind, entry.identifier)
        else:
            row = contract_store.get(db, entry.kind, entry.identifier)
        if row is None or getattr(row, entry.witness_field, None) != entry.witness:
            raise ManifestError(f"Реквизиты существующей записи изменились: {entry.key}")
        if entry.kind != "METKA-WORK" and getattr(row, "version", None) != entry.expected_version:
            raise ManifestError(f"Версия существующей записи изменилась: {entry.key}")
        result[entry.key] = {"id": entry.identifier}
    return result


class OriginalLedger:
    """Append and flush a private recovery record before publishing each original."""

    def __init__(self, path, namespace):
        self.path = path
        self.namespace = namespace

    def append(self, item):
        plan = {key: item[key] for key in ("id", "storage_ref", "sha256", "size", "token")}
        data = (json.dumps(plan, ensure_ascii=False) + "\n").encode()
        with os.fdopen(os.open(self.path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "ab") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    def recover(self, db, *, committed=False):
        if not self.path.exists():
            return
        if self.path.is_symlink() or self.path.stat().st_size > 1024 * 1024:
            raise ManifestError("Не подтверждён приватный журнал восстановления")
        plan = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
        prefix = f"{files.document_root()}/process/{self.namespace}/"
        for item in plan:
            identifier = item["id"]
            if not is_canonical_id("FILE", identifier) or not item["storage_ref"].startswith(prefix + identifier + "/"):
                raise ManifestError("Оригинал в журнале не относится к этому пакету")
            path = files.private_path(item["token"])
            row = db.get(DocumentFile, identifier)
            if row:
                if not committed or row.storage_ref != item["storage_ref"] or not files.verify_remote(row):
                    raise ManifestError("Восстановление требует сверки сохранённого оригинала")
            elif committed:
                raise ManifestError("По сохранённому пакету отсутствует запись об оригинале")
            elif not files.remove_original(SimpleNamespace(**item)):
                raise ManifestError("Хранилище не подтвердило откат оригинала")
            path.unlink(missing_ok=True)
        self.path.unlink()


def _document(db, user, action, values, parent, attachments, root, ledger):
    if set(values) != {"name", "kind_id"}:
        raise ManifestError("Для документа укажите название и существующий вид")
    parent_access(db, user, "CONTRACT", parent.id, edit=True)
    prepared = []
    for key in action.attachments:
        record = attachments[key]
        path = _verified_local(root, record.file, record.sha256, maximum=settings().max_file_bytes)
        plan = files.prepare_original(path, file_id=next_id(db, "FILE"), namespace=ledger.namespace,
                                      name=values["name"], original_upload_name=Path(record.file).name)
        if plan["sha256"] != record.sha256:
            files.private_path(plan["token"]).unlink(missing_ok=True)
            raise ManifestError("Оригинал изменился после проверки манифеста")
        try:
            ledger.append(plan)
        except BaseException:
            files.private_path(plan["token"]).unlink(missing_ok=True)
            raise
        files.ensure_original(plan)
        prepared.append({**plan, "existing": False})
    saved = publish_prepared_revision_in_transaction(db, {"parent_type": "CONTRACT", "parent_id": parent.id,
        "kind_id": values["kind_id"], "document_name": values["name"], "files": prepared},
        user, SaveContext("HUMAN", str(user.id), "arm2-contract-import", ledger.namespace))
    return {"id": saved["document_id"], "revision": saved["revision_id"]}


def _replace_list_refs(rows, index):
    return [{field: index[value[1:]]["id"] if isinstance(value, str) and value.startswith("@") else value
             for field, value in row.items()} for row in rows]


def _party(db, user, action, values, correlation_id):
    kind = PARTY_ACTIONS[action.action]
    model, create = (Counterparty, create_counterparty) if kind == "CP" else (Organization, create_organization)
    values = party_input(action.action, values)
    candidates = list(db.scalars(
        select(model).where(func.btrim(model.inn) == values["inn"]).limit(2).with_for_update()
    ))
    identity_fields = ["ogrn"]
    if values["kpp"] is not None:
        identity_fields.append("kpp")
    if kind == "CP":
        identity_fields.append("type")
    if candidates:
        row = candidates[0]
        if len(candidates) != 1 or any((getattr(row, field) or "").strip() != values[field]
                                       for field in identity_fields):
            raise ManifestError(f"Дубликат или расхождение реквизитов стороны договора: {action.key}")
        return {"id": row.id, "reused": True}
    row = create(db, principal=user,
                 context=SaveContext("HUMAN", str(user.id), "arm2-contract-import", correlation_id), **values)
    return {"id": row.id, "reused": False}


def _metka_work(db, user, action):
    incoming = MetkaWorkInput.model_validate(action.values)
    values = incoming.model_dump(exclude={"source_number", "source_version"})
    values.update(id=incoming.source_number, version=incoming.source_version, description="")
    candidates = list(db.scalars(select(WorkType).where(or_(
        WorkType.id == incoming.source_number, WorkType.code == incoming.code,
        WorkType.model_index == incoming.model_index, func.lower(WorkType.name) == func.lower(incoming.name),
    )).with_for_update()))
    if candidates:
        row = candidates[0]
        if len(candidates) != 1 or any(getattr(row, field) != value for field, value in values.items()):
            raise ManifestError(f"В каталоге Метки конфликт исходного ID, кода или индекса: {action.key}")
        return {"id": row.id, "reused": True}
    row = WorkType(**values)
    db.add(row)
    db.flush()
    audit(db, user.id, "WORK_TYPE_IMPORTED", "work_type", row.id, None, work_dict(row))
    return {"id": row.id, "reused": False}


def _execute(db, manifest, user, index, root, ledger):
    attachments = {entry.key: entry for entry in manifest.attachments}
    catalogue = [action for action in manifest.actions if action.action == "metka-work-type"]
    if catalogue:
        if user.role != "ADMIN_OPERATOR":
            raise ObjectAuthorizationError("Для загрузки каталога Метки требуется роль администратора")
        db.execute(text("SELECT pg_advisory_xact_lock(7009, 1)"))
    for action in manifest.actions:
        kind = action.action
        values = {**action.values, **{key: index[ref.ref][ref.value] for key, ref in action.references.items()}}
        parent_id = index[action.parent]["id"] if action.parent else None
        if kind in PARTY_ACTIONS:
            result = _party(db, user, action, values, ledger.namespace)
        elif kind == "contract-basis-kind":
            if not has_permission(user, Permission.ARM2_DOC_KIND_EDIT):
                raise ObjectAuthorizationError("Нет права создания вида документа договора")
            name = "Основание договора"
            if db.scalar(select(DocumentKind.id).where(
                func.lower(func.btrim(DocumentKind.name)) == func.lower(name)
            ).limit(1)):
                raise ManifestError("Вид основания договора уже есть. Проверьте его и укажите в reuse")
            row = create_document_kind(db, name, applicable_object_types=["CONTRACT"],
                max_current_documents=None, principal=user,
                context=SaveContext("HUMAN", str(user.id), "arm2-contract-import", ledger.namespace))
            result = {"id": row.id, "reused": False}
        elif kind == "metka-work-type":
            result = _metka_work(db, user, action)
        elif kind == "work":
            row = save_work(db, user, {"short_name": None, "unit_id": None, "parent_id": None,
                "metka_work_type_id": None, "description": None, "archive_state": "ACTIVE", **values},
                correlation_id=ledger.namespace)
            result = {"id": row.id}
        elif kind == "contract":
            from app.arm2.contract_routes import ContractCreate

            if db.scalar(select(Contract.id).where(Contract.number == values.get("number")).limit(1)):
                raise ManifestError(f"Номер договора уже используется: {action.key}")
            row = contract_store.save(db, user, "CONTRACT", ContractCreate.model_validate(values).model_dump(),
                                      correlation_id=ledger.namespace)
            result = {"id": row.id}
        elif kind == "condition":
            revision = contract_store.get(db, "CONTRACT-REV", parent_id)
            contract = contract_store.get(db, "CONTRACT", revision.contract_id)
            group = values.pop("group", None)
            if group not in _LINKS:
                raise ManifestError("Неизвестный вид условия в пакете")
            child = _replace_list_refs([action.child], index)[0] if action.child is not None else None
            _, _, term = contract_store.add_condition(db, user, contract.id, revision.id, group, values,
                _replace_list_refs(action.operands, index), identity=child, version=revision.version,
                contract_version=contract.version)
            result = {"id": term[_LINKS[group]], "condition": term["id"]}
        elif kind == "approve":
            revision = contract_store.get(db, "CONTRACT-REV", parent_id)
            contract = contract_store.get(db, "CONTRACT", revision.contract_id)
            contract_store.approve_revision(db, user, contract.id, revision.id, version=revision.version,
                contract_version=contract.version, correlation_id=str(uuid5(NAMESPACE_URL, ledger.namespace + action.key)))
            result = {"id": revision.id}
        elif kind == "approve-distribution":
            version = contract_store.get(db, "CONTRACT-CELL-VER", parent_id)
            contract = contract_store.get(db, "CONTRACT", version.contract_id)
            contract_cells.confirm(db, user, contract.id, version.id, version.version, contract.version)
            result = {"id": version.id}
        else:
            contract = contract_store.get(db, "CONTRACT", parent_id)
            if kind == "document":
                result = _document(db, user, action, values, contract, attachments, root, ledger)
            elif kind == "revision":
                from app.arm2.contract_routes import RevisionWrite

                request = RevisionWrite.model_validate({**values, "contract_version": contract.version})
                _, revision = contract_store.save_revision(db, user, contract.id,
                    request.model_dump(exclude={"contract_version"}), contract_version=contract.version)
                result = {"id": revision.id}
            elif kind == "physical-work":
                row = contract_store.save(db, user, "CONTRACT-OP", {"appendix_no": None, "note": None,
                    **values, "contract_id": contract.id}, correlation_id=ledger.namespace)
                contract_store.advance_contract(db, user, contract, ledger.namespace)
                result = {"id": row.id}
            elif kind == "distribution":
                _, version, _ = contract_cells.save_distribution(db, user, contract.id, contract.version, {
                    "valid_to": None, "notes": None, "supersedes_id": None, **values,
                }, [index[key]["id"] for key in action.basis_ids], _replace_list_refs(action.items, index))
                result = {"id": version.id}
            else:
                raise ManifestError("Команда не входит в операцию первичного наполнения")
        if action.owner_confirmation is not None:
            confirmation = action.owner_confirmation
            result["owner_confirmation"] = {
                **confirmation.model_dump(),
                "sha256": next(item.sha256 for item in manifest.sources if item.key == confirmation.source),
            }
        index[action.key] = result
    if any(not index[action.key]["reused"] for action in catalogue):
        # Explicit source IDs do not move the serial sequence. Reserve its next value transactionally.
        last_value, is_called = db.execute(text("SELECT last_value, is_called FROM work_types_id_seq")).one()
        next_id = db.scalar(select(func.max(WorkType.id))) + 1
        if last_value + int(is_called) < next_id:
            db.execute(text("ALTER SEQUENCE work_types_id_seq RESTART WITH " + str(next_id)))


def _cell_evidence(db, manifest, index):
    from datetime import date

    from app.arm2.contract_models import ContractArea, ContractOpValue
    from app.arm2.territory_models import CellTerritoryPeriod

    records = []
    for item in manifest.cell_evidence:
        cell = index[item.cell]["id"]
        territory = index[item.territory]["id"]
        if item.effective_from:
            day = date.fromisoformat(item.effective_from)
            link = CellTerritoryPeriod
            if db.scalar(select(link.cell_id).where(
                link.cell_id == cell, link.territory_id == territory, link.valid_from <= day,
                link.valid_to.is_(None) | (link.valid_to > day),
            )) is None:
                raise ManifestError("Клетка не принадлежит территории на дату свидетельства")
        basis = index[item.basis]["id"] if item.basis else None
        if basis:
            value = db.get(ContractOpValue, basis)
            if value is None or value.value is not None or db.get(ContractArea, value.area_id).territory_id != territory:
                raise ManifestError("Не подтверждено отсутствие исходного объёма")
        records.append({**item.model_dump(), "cell": cell, "territory": territory, "basis": basis,
                        "is_op_distribution": False})
    return records


def apply_manifest(db, path: Path, principal_id: int, *, project: str, image_sha: str, expected_sha: str):
    """Call only from the isolated target with independently verified runtime labels."""
    manifest, fingerprint = read_manifest(path)
    if manifest.unresolved or any(row.subject is None for row in manifest.control):
        raise ManifestError("В пакете остались неподтверждённые обязательные данные")
    _scope(db, manifest, project=project, image_sha=image_sha, expected_sha=expected_sha)
    user = db.get(User, principal_id, populate_existing=True)
    if (user is None or not user.active or user.deleted_at or not has_permission(user, Permission.ARM2_WORK_EDIT)
            or not has_permission(user, Permission.ARM2_CONTRACT_APPROVE)):
        raise ObjectAuthorizationError("Пользователь не уполномочен выполнять первичное наполнение")
    namespace = str(uuid5(NAMESPACE_URL, manifest.target + ":" + fingerprint))
    ledger = OriginalLedger(path.with_name("." + fingerprint + ".contract-upload-ledger"), namespace)
    contract_store.lock_contract_writes(db)
    lock_writes(db, registered_models(deletion_policies()))
    receipt = db.get(ContractImportReceipt, manifest.target, populate_existing=True)
    if receipt is not None:
        if receipt.manifest_sha256 != fingerprint or receipt.principal_id != user.id:
            raise ManifestError("В контуре уже зафиксирован другой пакет или другой исполнитель")
        ledger.recover(db, committed=True)
        return {**receipt.result, "replayed": True}
    ledger.recover(db)
    if any(db.scalar(select(cls.id).limit(1)) for cls in (Work, Contract, ContractRevision)):
        raise ManifestError("В контуре уже есть договорные данные вне протокола первичного наполнения")
    try:
        index = _reused(db, manifest.reuse)
        _execute(db, manifest, user, index, path.parent.resolve(), ledger)
        result = {"manifest_sha256": fingerprint, "map": index, "created_commands": len(manifest.actions),
                  "verified_existing": len(manifest.reuse)}
        if manifest.cell_evidence:
            result["cell_evidence"] = _cell_evidence(db, manifest, index)
        db.add(ContractImportReceipt(target=manifest.target, manifest_sha256=fingerprint,
                                     principal_id=user.id, result=result))
        db.commit()
    except Exception:
        db.rollback()
        contract_store.lock_contract_writes(db)
        outcome = db.get(ContractImportReceipt, manifest.target, populate_existing=True)
        if outcome is not None and outcome.manifest_sha256 != fingerprint:
            raise ManifestError("Результат сохранения требует адресной сверки") from None
        ledger.recover(db, committed=outcome is not None)
        db.rollback()
        raise
    contract_store.lock_contract_writes(db)
    ledger.recover(db, committed=True)
    db.rollback()
    return {**result, "replayed": False}


def reconcile_manifest(db, path, *, project, image_sha, expected_sha):
    """Reopen the persisted data and compare each independent control value once."""
    manifest, fingerprint = read_manifest(path)
    _scope(db, manifest, project=project, image_sha=image_sha, expected_sha=expected_sha)
    receipt = db.get(ContractImportReceipt, manifest.target)
    if receipt is None or receipt.manifest_sha256 != fingerprint:
        raise ManifestError("Сохранённый пакет не совпадает с проверяемым манифестом")
    values = {}
    summary = {}
    now = datetime.now(UTC)

    def calculated(revision):
        if revision is None or revision.state not in {"APPROVED", "HISTORICAL"}:
            raise ManifestError("Нет подтверждённой редакции для сверки суммы")
        if revision.id not in summary:
            contract = db.get(Contract, revision.contract_id)
            summary[revision.id] = preview_revision(db, contract, revision, now=now, include_details=True)
        return summary[revision.id]

    def measure(entry):
        returned = receipt.result["map"][entry.subject]
        identity = returned["id"]
        if entry.measure in {"revision_total", "contract_total"}:
            if entry.measure == "contract_total":
                latest = db.scalar(select(ContractRevision).where(
                    ContractRevision.contract_id == identity, ContractRevision.state == "APPROVED",
                ).order_by(ContractRevision.approved_at.desc()).limit(1))
            else:
                latest = db.get(ContractRevision, identity)
            return calculated(latest)["total"]
        if entry.measure in {"rate_volume", "rate_tariff", "rate_cost"}:
            row = db.get(RateTerms, returned["condition"])
            position = {"rate_volume": 0, "rate_tariff": 1, "rate_cost": 2}[entry.measure]
            return calculated(db.get(ContractRevision, row.revision_id))["rates"][row.id][position]
        if entry.measure == "stage_amount":
            row = db.get(StageTerms, returned["condition"])
            return calculated(db.get(ContractRevision, row.revision_id))["stages"][row.stage_id]
        if entry.measure == "op_value":
            row = db.get(ContractOpValue, returned["condition"])
            return exact(row.value)
        version = contract_store.get(db, "CONTRACT-CELL-VER", identity)
        if identity not in values:
            contract = db.get(Contract, version.contract_id)
            values[identity] = contract_cells.projection(db, contract, version)
        return values[identity]["basis" if entry.measure == "cell_basis" else "remaining"]

    def canonical(number):
        return str(number.numerator) if number.denominator == 1 else f"{number.numerator}/{number.denominator}"

    checks = []
    for entry in manifest.control:
        expected = exact(entry.value)
        status = "PASS"
        actual = delta = None
        try:
            result = measure(entry)
            actual, delta = canonical(result), canonical(result - expected)
            if result != expected:
                status = "DIFFERENCE"
        except (AttributeError, KeyError, ValueError):
            status = "UNVERIFIED"
        checks.append({"key": entry.key, "expected": canonical(expected), "actual": actual, "delta": delta,
                       "status": status, "evidence": entry.evidence.model_dump()})
    return {"manifest_sha256": fingerprint, "checks": checks}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Подготовка приватного пакета CONTRACT-FOUNDATION-01")
    parser.add_argument("manifest", type=Path)
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument("--apply", action="store_true")
    phases.add_argument("--reconcile", action="store_true")
    parser.add_argument("--principal", type=int)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--project")
    parser.add_argument("--image-sha")
    parser.add_argument("--expected-sha")
    args = parser.parse_args(argv)
    try:
        if args.apply or args.reconcile:
            if not all((args.project, args.image_sha, args.expected_sha)) or args.apply and not args.principal:
                raise ManifestError("Для записи требуются проверенные параметры целевого контура и исполнитель")
            from sqlalchemy.orm import Session

            from app.db import engine

            with Session(engine()) as db:
                params = {"project": args.project, "image_sha": args.image_sha, "expected_sha": args.expected_sha}
                if args.apply:
                    report = apply_manifest(db, args.manifest, args.principal, **params)
                    report.pop("map")
                else:
                    if args.report is None:
                        raise ManifestError("Укажите приватный новый файл результата сверки")
                    report = reconcile_manifest(db, args.manifest, **params)
                    with os.fdopen(os.open(args.report, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                                   "w", encoding="utf-8") as handle:
                        json.dump(report, handle, ensure_ascii=False)
                    total = len(report["checks"])
                    passed = sum(row["status"] == "PASS" for row in report["checks"])
                    report = {"manifest_sha256": report["manifest_sha256"], "total": total, "passed": passed}
        else:
            report = dry_run(args.manifest)
    except (ManifestError, ObjectAuthorizationError) as error:
        parser.exit(2, message=f"{error}\n")
    except Exception as error:
        # Never log exception messages, SQL parameters or private input values.
        step = ""
        location = ""
        trace = error.__traceback__
        while trace is not None:
            frame = trace.tb_frame
            if frame.f_code is _execute.__code__:
                action = frame.f_locals.get("action")
                if action is not None:
                    step = f" {action.action}, строка источника {action.evidence.row}."
            module = frame.f_globals.get("__name__", "")
            if module.startswith("app.arm2.") or module == __name__:
                location = f"{frame.f_code.co_name}:{trace.tb_lineno}"
            trace = trace.tb_next
        parser.exit(2, message=f"Операция остановлена.{step} {type(error).__name__} {location}\n")
    print(json.dumps(report, ensure_ascii=False))
    return 1 if args.reconcile and report["passed"] != report["total"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
