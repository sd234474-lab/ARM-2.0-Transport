"""Private input manifest for the one-time contract foundation import."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, ValidationError, model_validator

from app.arm2.contract_calc import exact
from app.arm2.counterparty_rules import LEGAL, PERSON, optional_digits
from app.arm2.document_file_storage import content_type, digest
from app.arm2.ids import is_canonical_id

HASH = r"^[0-9a-f]{64}$"
KEY = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$"
Digest = Annotated[StrictStr, Field(pattern=HASH)]
Key = Annotated[StrictStr, Field(pattern=KEY)]
Positive = Annotated[StrictInt, Field(gt=0)]
Text = Annotated[StrictStr, Field(min_length=1, max_length=4000)]
ExistingKind = Literal["CP", "ORG", "UNIT", "TERR", "CELL", "DOC-KIND", "METKA-WORK"]
Actions = Literal["counterparty", "organization", "metka-work-type", "contract-basis-kind", "work", "contract", "revision", "document", "physical-work",
                  "condition", "approve", "distribution", "approve-distribution"]

PARTY_ACTIONS = {"counterparty": "CP", "organization": "ORG"}
_PARTY_FIELDS = {"name", "full_name", "short_name", "legal_form", "inn", "ogrn", "kpp"}
_OUTPUTS = {**PARTY_ACTIONS, "contract-basis-kind": "DOC-KIND", "metka-work-type": "METKA-WORK", "work": "WORK", "contract": "CONTRACT",
            "revision": "CONTRACT-REV", "document": "DOCUMENT",
            "physical-work": "CONTRACT-OP", "approve": "CONTRACT-REV", "distribution": "CONTRACT-CELL-VER",
            "approve-distribution": "CONTRACT-CELL-VER"}
_CONDITION_OUTPUTS = {"stages": "CONTRACT-STAGE", "areas": "CONTRACT-AREA", "rates": "CONTRACT-RC",
                      "allocations": "CONTRACT-ALLOC", "quantities": "CONTRACT-OP-VALUE"}
_PARENT_TYPE = {"revision": "CONTRACT", "document": "CONTRACT", "physical-work": "CONTRACT",
                "distribution": "CONTRACT", "condition": "CONTRACT-REV", "approve": "CONTRACT-REV",
                "approve-distribution": "CONTRACT-CELL-VER"}
_REF_TYPES = {"customer_cp_id": "CP", "customer_org_id": "ORG", "contractor_cp_id": "CP",
              "contractor_org_id": "ORG", "unit_id": "UNIT", "metka_work_type_id": "METKA-WORK",
              "kind_id": "DOC-KIND", "basis_document_id": "DOCUMENT",
              "predecessor_id": "CONTRACT-REV", "work_id": "WORK", "territory_id": "TERR", "cell_id": "CELL",
              "stage_id": "CONTRACT-STAGE", "op_id": "CONTRACT-OP", "area_id": "CONTRACT-AREA",
              "rc_id": "CONTRACT-RC", "source_mk_rc_id": "CONTRACT-RC", "sub_rc_id": "CONTRACT-RC",
              "allocation_id": "CONTRACT-ALLOC"}


class ManifestError(ValueError):
    pass


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Evidence(StrictModel):
    source: Key
    sheet: Text
    row: Positive


class Source(StrictModel):
    key: Key
    sha256: Digest
    file: Text


class Existing(StrictModel):
    key: Key
    kind: ExistingKind
    identifier: Key | Positive
    witness: Text
    witness_field: Literal["name", "inn", "symbol", "source_id", "code"] = "name"
    expected_version: Positive | None = None
    evidence: Evidence


class Attachment(StrictModel):
    key: Key
    file: Text
    sha256: Digest
    evidence: Evidence


class Reference(StrictModel):
    ref: Key
    value: Literal["id", "revision", "condition"] = "id"


def party_input(action, values):
    allowed = _PARTY_FIELDS
    if action == "counterparty":
        allowed = allowed | {"type", "last_name", "first_name", "middle_name"}
    if set(values) - allowed or not isinstance(values.get("name"), str) or not values["name"].strip():
        raise ValueError("Укажите подтверждённые реквизиты стороны договора")
    inn = optional_digits(values.get("inn"), "inn", (10, 12))
    ogrn = optional_digits(values.get("ogrn"), "ogrn", (13, 15))
    kpp = optional_digits(values.get("kpp"), "kpp", (9,))
    if not inn or not ogrn or (len(inn), len(ogrn)) not in {(10, 13), (12, 15)}:
        raise ValueError("ИНН и ОГРН/ОГРНИП должны соответствовать типу стороны")
    if len(inn) == 12 and kpp is not None:
        raise ValueError("У физического лица не должно быть КПП")
    if action == "counterparty":
        party_type = PERSON if len(inn) == 12 else LEGAL
        if values.get("type") != party_type:
            raise ValueError("Укажите тип контрагента по подтверждённым реквизитам")
        if party_type == PERSON and (values.get("legal_form") != "ИП" or not all(
            isinstance(values.get(field), str) and values[field].strip() for field in ("last_name", "first_name")
        )):
            raise ValueError("Для ИП укажите ОПФ, фамилию и имя из документа")
    return {**values, "inn": inn, "ogrn": ogrn, "kpp": kpp}


class MetkaWorkInput(StrictModel):
    source_number: Annotated[StrictInt, Field(ge=1, lt=2147483647)]
    code: Annotated[StrictStr, Field(pattern=r"^[A-Z][A-Z0-9_]{0,59}$")]
    name: Annotated[StrictStr, Field(min_length=1, max_length=100)]
    filename_label: Annotated[StrictStr, Field(min_length=1, max_length=100)]
    model_index: Annotated[StrictInt, Field(ge=0, le=2147483647)]
    sort_order: Annotated[StrictInt, Field(ge=1, le=2147483647)]
    source_version: Annotated[StrictInt, Field(ge=1, le=2147483647)]


class Action(StrictModel):
    key: Key
    action: Actions
    evidence: Evidence
    parent: Key | None = None
    references: dict[str, Reference] = Field(default_factory=dict)
    values: dict[str, StrictStr | StrictInt | None] = Field(default_factory=dict)
    child: dict[str, StrictStr | StrictInt | None] | None = None
    operands: list[dict[str, StrictStr | StrictInt | None]] = Field(default_factory=list, max_length=100)
    basis_ids: list[Key] = Field(default_factory=list, max_length=100)
    items: list[dict[str, StrictStr | StrictInt | None]] = Field(default_factory=list, max_length=200)
    attachments: list[Key] = Field(default_factory=list, max_length=32)
    verified_signature: bool = False
    owner_confirmation: Evidence | None = None
    classifier_evidence: Evidence | None = None

    @model_validator(mode="after")
    def requirements(self):
        if self.action == "contract-basis-kind" and (self.values or self.references or self.parent):
            raise ValueError("Для основания договора используется фиксированный вид документа")
        if self.action in PARTY_ACTIONS:
            party_input(self.action, self.values)
            if self.references:
                raise ValueError("Реквизиты стороны задаются в самой операции")
        if self.action == "metka-work-type":
            MetkaWorkInput.model_validate(self.values)
            if self.classifier_evidence is None or self.references:
                raise ValueError("Индекс модели должен иметь собственное основание в пакете")
        elif self.classifier_evidence is not None:
            raise ValueError("Основание индекса модели относится только к каталогу Метки")
        approval = self.action in {"approve", "approve-distribution"}
        if approval and (not self.parent or not (self.verified_signature or self.owner_confirmation)):
            raise ValueError("Для утверждения требуется проверенная подпись или подтверждение владельца")
        if self.owner_confirmation and (not approval or self.verified_signature):
            raise ValueError("Укажите фактическое основание утверждения")
        if self.action == "document":
            if not self.parent or not self.attachments or len(set(self.attachments)) != len(self.attachments):
                raise ValueError("Document actions require unique originals")
        elif self.attachments:
            raise ValueError("Only document actions select originals")
        if self.values.keys() & self.references.keys():
            raise ValueError("References and literal values must be separate")
        if self.action != "condition" and (self.child is not None or self.operands):
            raise ValueError("Only a revision condition accepts a child or operands")
        if self.action != "distribution" and (self.basis_ids or self.items):
            raise ValueError("Only a distribution accepts bases or cell items")
        return self


class Expected(StrictModel):
    key: Key
    value: Text
    evidence: Evidence
    subject: Key | None = None
    measure: Literal["revision_total", "contract_total", "rate_volume", "rate_tariff", "rate_cost",
                     "op_value", "cell_basis", "cell_remaining", "stage_amount"] | None = None


class CellEvidence(StrictModel):
    evidence: Evidence
    cell: Key
    territory: Key
    category: Literal["TEST_EQUAL", "HISTORICAL", "REFINED", "MISSING"]
    effective_from: StrictStr | None
    basis: Key | None = None
    weight: StrictStr
    mechanical_area: StrictStr | None
    territory_total: StrictStr | None

    @model_validator(mode="after")
    def check_origin(self):
        from datetime import date

        if (self.category == "HISTORICAL") != (self.effective_from is None):
            raise ValueError("Недопустимый период свидетельства")
        if self.effective_from is not None:
            date.fromisoformat(self.effective_from)
        missing = self.category == "MISSING"
        if missing != (self.basis is not None) or missing != (self.mechanical_area is None) or (
            missing != (self.territory_total is None)
        ):
            raise ValueError("Неполное свидетельство распределения")
        if not 0 <= exact(self.weight) <= 1 or any(
            exact(v) < 0 for v in (self.mechanical_area, self.territory_total) if v is not None
        ):
            raise ValueError("Проверьте вес и площадь")
        return self


class Manifest(StrictModel):
    format: Literal["CONTRACT-FOUNDATION-01"]
    target: Literal["arm2-issue101-test"]
    base_sha: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{40}$")]
    sources: list[Source] = Field(min_length=1, max_length=100)
    reuse: list[Existing] = Field(max_length=1000)
    attachments: list[Attachment] = Field(max_length=200)
    actions: list[Action] = Field(min_length=1, max_length=2000)
    control: list[Expected] = Field(max_length=5000)
    cell_evidence: list[CellEvidence] = Field(default_factory=list, max_length=2000)
    unresolved: list[Evidence] = Field(max_length=3000)


def _unique(values):
    keys = set(values)
    if len(keys) != len(values):
        raise ManifestError("В пакете повторяется ключ")
    return keys


def _duplicates_as_errors(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ManifestError("В JSON повторяется поле")
        result[key] = value
    return result


def _reject_json_constant(_):
    raise ManifestError("Недопустимое число")


def _verified_local(root, name, witness, *, maximum):
    relative = Path(name)
    if relative.is_absolute() or relative.drive or any(part in {"..", "."} for part in relative.parts):
        raise ManifestError("Недопустимый путь к файлу пакета")
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise ManifestError("Файл пакета отсутствует в приватном каталоге")
    if not 0 < candidate.stat().st_size <= maximum or digest(candidate) != witness:
        raise ManifestError("Размер или SHA-256 файла не соответствует манифесту")
    return candidate


def _links(manifest):
    available = {}
    conditions = set()
    party_keys = set()
    metka_keys = {row.identifier for row in manifest.reuse if row.kind == "METKA-WORK"}
    metka_codes = set()
    class_indices = set()
    for row in manifest.reuse:
        if row.kind == "METKA-WORK":
            valid = type(row.identifier) is int and 0 < row.identifier <= 2147483647
        else:
            valid = type(row.identifier) is str and is_canonical_id(row.kind, row.identifier)
        if not valid:
            raise ManifestError("Исходный идентификатор не соответствует виду существующей записи")
        available[row.key] = row.kind
    eligible = {entry.key for entry in manifest.attachments}
    if sum(action.action == "contract-basis-kind" for action in manifest.actions) > 1:
        raise ManifestError("Повторное создание вида документа договора")
    for action in manifest.actions:
        kind = _OUTPUTS.get(action.action)
        if action.action == "condition":
            kind = _CONDITION_OUTPUTS.get(action.values.get("group"))
            if kind is None:
                raise ManifestError("В пакете не определён вид договорного условия")
        if action.action in PARTY_ACTIONS:
            identity = (kind, party_input(action.action, action.values)["inn"])
            if identity in party_keys:
                raise ManifestError("В пакете повторяется ИНН стороны одного справочника")
            party_keys.add(identity)
        if action.action == "metka-work-type":
            values = MetkaWorkInput.model_validate(action.values)
            if values.source_number in metka_keys or values.code in metka_codes or values.model_index in class_indices:
                raise ManifestError("В пакете повторяется ID, код или индекс вида работ Метки")
            metka_keys.add(values.source_number)
            metka_codes.add(values.code)
            class_indices.add(values.model_index)
        required_parent = _PARENT_TYPE.get(action.action)
        if required_parent != available.get(action.parent) or (
            required_parent is None and action.parent is not None
        ):
            raise ManifestError("В операции указан неизвестный, ещё недоступный или неподходящий родитель")
        expected = {**_REF_TYPES, "parent_id": "WORK", "supersedes_id": kind}
        for field, reference in action.references.items():
            found = available.get(reference.ref)
            if reference.value == "revision":
                valid = field == "basis_document_revision_id" and found == "DOCUMENT"
            elif reference.value == "condition":
                valid = field in {"supersedes_id", "source_mk_term_id"} and found == (
                    "CONTRACT-RC" if field == "source_mk_term_id" else kind
                )
            else:
                valid = found is not None and found == expected.get(field)
            if not valid:
                raise ManifestError("Операция ссылается на отсутствующее основание или запись")
            if reference.value == "condition" and reference.ref not in conditions:
                raise ManifestError("Операция ссылается на отсутствующее условие редакции")
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", field):
                raise ManifestError("Некорректное поле предметной ссылки")
        if not set(action.attachments) <= eligible:
            raise ManifestError("Оригинал отсутствует в составе пакета")
        if any(available.get(key) != "CONTRACT-OP-VALUE" for key in action.basis_ids):
            raise ManifestError("В составе распределения отсутствует физический показатель")
        for field, value in action.values.items():
            _value(field, value)
        for entry in [action.child or {}, *action.operands, *action.items]:
            for field, value in entry.items():
                if isinstance(value, str) and value.startswith("@"):
                    if available.get(value[1:]) != expected.get(field) or field not in expected:
                        raise ManifestError("В связанной строке указан неподходящий ключ пакета")
                else:
                    _value(field, value)
        available[action.key] = kind
        if action.action == "condition":
            conditions.add(action.key)
    _unique([(item.cell, item.category == "HISTORICAL", item.basis) for item in manifest.cell_evidence])
    for item in manifest.cell_evidence:
        if available.get(item.cell) != "CELL" or available.get(item.territory) != "TERR" or (
            item.basis is not None and available.get(item.basis) != "CONTRACT-OP-VALUE"
        ):
            raise ManifestError("Неизвестный источник свидетельства о клетке")


_DECIMAL_FIELDS = {
    "signed_amount", "approved_amount", "value", "printed_total", "basis", "volume", "tariff", "amount",
    "multiplicity", "coefficient", "rounding_delta", "stage_limit",
}


def _value(field, value):
    if field.startswith("expected_") or field in {"state", "approved_at", "id", "version", "contract_id", "revision_id"}:
        raise ManifestError("Импорт использует системное поле команды")
    if field.endswith("_id") and value is not None:
        raise ManifestError("Предметные ссылки задаются ссылкой на ключ пакета")
    if field in _DECIMAL_FIELDS and value is not None:
        try:
            exact(value)
        except ValueError:
            raise ManifestError("Недопустимый формат числового значения в пакете") from None
    if isinstance(value, str) and (not value.strip() or "\x00" in value):
        raise ManifestError("Недопустимое текстовое значение в пакете")


def read_manifest(path: Path):
    # The validated SHA refers to the exact private artifact, not reconstructed JSON.
    try:
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ManifestError("Манифест превышает допустимый размер")
        data = path.read_bytes()
        parsed = json.loads(data, object_pairs_hook=_duplicates_as_errors, parse_constant=_reject_json_constant)
        manifest = Manifest.model_validate(parsed)
    except (OSError, UnicodeError, json.JSONDecodeError, ValidationError):
        raise ManifestError("Манифест не соответствует формату подготовки договоров") from None
    _unique([row.key for row in [*manifest.reuse, *manifest.actions]])
    sources = _unique([row.key for row in manifest.sources])
    _unique([row.key for row in manifest.attachments])
    _unique([row.key for row in manifest.control])
    evidence = [row.evidence for row in [*manifest.reuse, *manifest.actions, *manifest.control, *manifest.attachments]]
    evidence.extend(item.evidence for item in manifest.cell_evidence)
    evidence.extend(row.owner_confirmation for row in manifest.actions if row.owner_confirmation is not None)
    evidence.extend(row.classifier_evidence for row in manifest.actions if row.classifier_evidence is not None)
    if any(entry.source not in sources for entry in [*evidence, *manifest.unresolved]):
        raise ManifestError("Ключ источника не найден в манифесте")
    for item in manifest.control:
        exact(item.value)
        if (item.subject is None) != (item.measure is None) or (
            item.subject is not None and item.subject not in {row.key for row in manifest.actions}
        ):
            raise ManifestError("Контрольная строка ссылается на отсутствующую запись")
    _links(manifest)
    root = path.parent.resolve()
    try:
        for source in manifest.sources:
            _verified_local(root, source.file, source.sha256, maximum=256 * 1024 * 1024)
        for attachment in manifest.attachments:
            candidate = _verified_local(root, attachment.file, attachment.sha256, maximum=32 * 1024 * 1024)
            content_type(candidate)
    except OSError:
        raise ManifestError("Не удалось прочитать файл приватного пакета") from None
    return manifest, hashlib.sha256(data).hexdigest()


def dry_run(path):
    manifest, fingerprint = read_manifest(path)
    return {
        "manifest_sha256": fingerprint, "input_check": "OPEN" if manifest.unresolved else "CHECKED",
        "actions": dict(sorted(Counter(action.action for action in manifest.actions).items())),
        "existing": len(manifest.reuse), "attachments": len(manifest.attachments),
        "control": len(manifest.control), "open_evidence": len(manifest.unresolved),
    }
