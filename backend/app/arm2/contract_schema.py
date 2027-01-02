"""Canonical command and history fields for the registered contract objects."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB

from app.arm2 import contract_models as model
from app.permissions import Permission

MODELS = {
    "CONTRACT": model.Contract,
    "CONTRACT-REV": model.ContractRevision,
    "CONTRACT-STAGE": model.ContractStage,
    "CONTRACT-AREA": model.ContractArea,
    "CONTRACT-OP": model.ContractOp,
    "CONTRACT-OP-VALUE": model.ContractOpValue,
    "CONTRACT-RC": model.ContractRc,
    "CONTRACT-ALLOC": model.ContractAllocation,
    "CONTRACT-CELL-VER": model.ContractCellVersion,
    "CONTRACT-CELL-ITEM": model.ContractCellItem,
}
_SERVER_FIELDS = {"state", "approved_at", "revision_epoch", "authored_conditions", "basis_ids"}

_COLS = {
    kind: {column.key: column for column in cls.__table__.columns if column.key not in {"id", "version"}}
    for kind, cls in MODELS.items()
}


def _field(column):
    from app.arm2.object_registry import FieldSpec

    if isinstance(column.type, Integer):
        python_type = int
    elif isinstance(column.type, Numeric):
        python_type = Decimal
    elif isinstance(column.type, String):
        python_type = str
    elif isinstance(column.type, JSONB):
        python_type = list
    elif isinstance(column.type, Date):
        python_type = date
    elif column.type.python_type is datetime:
        python_type = datetime
    else:
        raise TypeError(f"Unregistered contract column type: {column.type}")
    return FieldSpec((python_type,), nullable=column.nullable)


def _command_field(column):
    from app.arm2.object_registry import FieldSpec

    field = _field(column)
    if field.types == (Decimal,):
        return FieldSpec((str, Decimal), field.nullable)
    if field.types == (date,):
        return FieldSpec((str, date), field.nullable)
    return field


def register_contract_definitions(registry):
    from app.arm2.object_registry import FieldSpec, ObjectDefinition

    for kind, columns in _COLS.items():
        fields = {key: _command_field(column) for key, column in columns.items() if key not in _SERVER_FIELDS}
        history = {key: _field(column) for key, column in columns.items()}
        registry.register(ObjectDefinition(
            kind, kind, fields, {**history, "version": FieldSpec((int,))},
            edit_permission=Permission.ARM2_CONTRACT_EDIT,
            server_fields={key: spec for key, spec in history.items() if key in _SERVER_FIELDS},
        ))
