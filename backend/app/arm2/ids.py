import re

from sqlalchemy import text
from sqlalchemy.orm import Session

_NEXT_VALUE = {
    "WORK": text("SELECT nextval('arm2_work_id_seq')"),
    "CONTRACT": text("SELECT nextval('arm2_contract_id_seq')"),
    "CONTRACT-REV": text("SELECT nextval('arm2_contract_rev_id_seq')"),
    "CONTRACT-STAGE": text("SELECT nextval('arm2_contract_stage_id_seq')"),
    "CONTRACT-AREA": text("SELECT nextval('arm2_contract_area_id_seq')"),
    "CONTRACT-OP": text("SELECT nextval('arm2_contract_op_id_seq')"),
    "CONTRACT-OP-VALUE": text("SELECT nextval('arm2_contract_op_value_id_seq')"),
    "CONTRACT-RC": text("SELECT nextval('arm2_contract_rc_id_seq')"),
    "CONTRACT-ALLOC": text("SELECT nextval('arm2_contract_alloc_id_seq')"),
    "CONTRACT-CELL-VER": text("SELECT nextval('arm2_contract_cell_ver_id_seq')"),
    "CONTRACT-CELL-ITEM": text("SELECT nextval('arm2_contract_cell_item_id_seq')"),
    "TERR": text("SELECT nextval('arm2_terr_id_seq')"),
    "CELL": text("SELECT nextval('arm2_cell_id_seq')"),
    "UNIT": text("SELECT nextval('arm2_unit_id_seq')"),
    "UNIT-GRP": text("SELECT nextval('arm2_unit_group_id_seq')"),
    "APPROVAL": text("SELECT nextval('arm2_approval_id_seq')"),
    "APPROVAL-ITEM": text("SELECT nextval('arm2_approval_item_id_seq')"),
    "DOCUMENT-REV": text("SELECT nextval('arm2_document_revision_id_seq')"),
    "FILE": text("SELECT nextval('arm2_document_file_id_seq')"),
    "DOCUMENT": text("SELECT nextval('arm2_document_id_seq')"),
    "DOC-KIND": text("SELECT nextval('arm2_document_kind_id_seq')"),
    "TYPE": text("SELECT nextval('arm2_vehicle_type_id_seq')"),
    "VEH": text("SELECT nextval('arm2_vehicle_id_seq')"),
    "CP": text("SELECT nextval('arm2_cp_id_seq')"),
    "ORG": text("SELECT nextval('arm2_org_id_seq')"),
    "CPREP": text("SELECT nextval('arm2_cprep_id_seq')"),
    "ORGREP": text("SELECT nextval('arm2_orgrep_id_seq')"),
}
_ID_INTENT = re.compile(r"\b(?:" + "|".join(re.escape(prefix) for prefix in _NEXT_VALUE) + r")-",
                        re.IGNORECASE | re.ASCII)


def id_body_pattern(prefix: str, *alternatives: str) -> str:
    """Display and validate the same ASCII ID format as the PostgreSQL checks."""
    escaped = re.escape(prefix)
    if alternatives:
        escaped = "(?:" + "|".join([escaped, *map(re.escape, alternatives)]) + ")"
    return escaped + r"-[0-9]{6,}"


def id_pattern(prefix: str, *alternatives: str) -> str:
    return "^" + id_body_pattern(prefix, *alternatives) + "$"


def is_canonical_id(prefix: str, value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(id_body_pattern(prefix), value) is not None


def explicit_id(value: str) -> str:
    """Keep an ID candidate verbatim, including candidates of the wrong registered type."""
    return value if _ID_INTENT.search(value) else ""


def next_id(db: Session, prefix: str) -> str:
    try:
        statement = _NEXT_VALUE[prefix]
    except KeyError as error:
        raise ValueError(f"Unknown ARM 2.0 ID prefix: {prefix}") from error

    number = db.execute(statement).scalar_one()
    return f"{prefix}-{number:06d}"
