"""Persisted identities and revision-scoped terms for ARM2 contracts."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Identity:
    id: Mapped[str] = mapped_column(String, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)


class ContractOwned:
    contract_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_contracts.id"), index=True)


def identity(kind):
    return CheckConstraint(f"id ~ '^{kind}-[0-9]{{6,}}$' AND version > 0",
                           name=f"ck_arm2_{kind.lower().replace('-', '_')}_identity")


def same_contract(column, table, *, deferred=False):
    return ForeignKeyConstraint(
        (column, "contract_id"), (f"{table}.id", f"{table}.contract_id"),
        deferrable=True if deferred else None, initially="DEFERRED" if deferred else None,
    )


class Contract(Identity, Base):
    __tablename__ = "arm2_contracts"
    kind: Mapped[str]
    number: Mapped[str | None]
    name: Mapped[str | None]
    subject: Mapped[str | None]
    customer_cp_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_counterparties.id"), index=True)
    customer_org_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_organizations.id"), index=True)
    contractor_cp_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_counterparties.id"), index=True)
    contractor_org_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_organizations.id"), index=True)
    document_date: Mapped[date | None]
    signed_on: Mapped[date | None]
    service_from: Mapped[date | None]
    service_to: Mapped[date | None]
    term_end: Mapped[date | None]
    ikz: Mapped[str | None]
    eis_url: Mapped[str | None]
    archive_state: Mapped[str] = mapped_column(default="ACTIVE")
    note: Mapped[str | None]
    revision_epoch: Mapped[int] = mapped_column(default=0, server_default="0")
    __table_args__ = (
        identity("CONTRACT"),
        CheckConstraint(
            "(kind='MK' AND customer_org_id IS NULL AND contractor_cp_id IS NULL) OR "
            "(kind='SUB' AND customer_cp_id IS NULL AND contractor_org_id IS NULL AND ikz IS NULL AND eis_url IS NULL)",
            name="ck_arm2_contract_parties",
        ),
        CheckConstraint("service_to IS NULL OR service_from IS NULL OR service_to >= service_from",
                        name="ck_arm2_contract_service_period"),
        CheckConstraint("archive_state IN ('ACTIVE','ARCHIVED')", name="ck_arm2_contract_archive"),
    )


class ContractRevision(Identity, ContractOwned, Base):
    __tablename__ = "arm2_contract_revisions"
    predecessor_id: Mapped[str | None]
    basis_kind: Mapped[str]
    basis_document_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_documents.id"), index=True)
    basis_document_revision_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_document_revisions.id"), index=True)
    document_date: Mapped[date | None]
    signed_on: Mapped[date | None]
    effective_from: Mapped[date | None]
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signed_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    state: Mapped[str] = mapped_column(default="DRAFT")
    authored_conditions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    __table_args__ = (
        identity("CONTRACT-REV"), UniqueConstraint("id", "contract_id"),
        same_contract("predecessor_id", "arm2_contract_revisions", deferred=True),
        CheckConstraint("(basis_kind='ORIGINAL' AND predecessor_id IS NULL) OR "
                        "(basis_kind='AMENDMENT' AND (predecessor_id IS NOT NULL OR (basis_document_revision_id IS NOT NULL AND basis_document_id IS NOT NULL AND effective_from IS NOT NULL AND document_date IS NOT NULL)))", name="ck_arm2_contract_basis"),
        CheckConstraint("state IN ('DRAFT','APPROVED','HISTORICAL')", name="ck_arm2_contract_revision_state"),
        CheckConstraint("(state='DRAFT' AND approved_at IS NULL) OR "
                        "(state<>'DRAFT' AND approved_at IS NOT NULL AND effective_from IS NOT NULL "
                        "AND basis_document_id IS NOT NULL "
                        "AND basis_document_revision_id IS NOT NULL AND signed_amount IS NOT NULL)",
                        name="ck_arm2_contract_revision_approval"),
    )


class ContractStage(Identity, ContractOwned, Base):
    __tablename__ = "arm2_contract_stages"
    number: Mapped[str]
    name: Mapped[str]
    __table_args__ = (identity("CONTRACT-STAGE"), UniqueConstraint("id", "contract_id"),
                      UniqueConstraint("contract_id", "number"))


class ContractArea(Identity, ContractOwned, Base):
    __tablename__ = "arm2_contract_areas"
    source_name: Mapped[str]
    source_locator: Mapped[str]
    territory_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_territories.id"), index=True)
    __table_args__ = (identity("CONTRACT-AREA"), UniqueConstraint("id", "contract_id"))


class ContractOp(Identity, ContractOwned, Base):
    __tablename__ = "arm2_contract_ops"
    name: Mapped[str]
    appendix_no: Mapped[str | None]
    unit_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_units.id"), index=True)
    note: Mapped[str | None]
    __table_args__ = (identity("CONTRACT-OP"), UniqueConstraint("id", "contract_id"))


class DatedTerms(ContractOwned):
    revision_id: Mapped[str] = mapped_column(index=True)
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]
    source_locator: Mapped[str]


def term_constraints(table, key):
    return (
        same_contract("revision_id", "arm2_contract_revisions"),
        same_contract(key, table),
        CheckConstraint("valid_to IS NULL OR valid_from < valid_to"),
    )


class StageTerms(DatedTerms, Base):
    __tablename__ = "arm2_contract_stage_terms"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    stage_id: Mapped[str] = mapped_column(index=True)
    supersedes_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("arm2_contract_stage_terms.id"))
    approved_amount: Mapped[Decimal] = mapped_column(Numeric)
    __table_args__ = term_constraints("arm2_contract_stages", "stage_id")


class AreaTerms(DatedTerms, Base):
    __tablename__ = "arm2_contract_area_terms"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    area_id: Mapped[str] = mapped_column(index=True)
    supersedes_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("arm2_contract_area_terms.id"))
    __table_args__ = term_constraints("arm2_contract_areas", "area_id")


class ContractOpValue(Identity, DatedTerms, Base):
    __tablename__ = "arm2_contract_op_values"
    op_id: Mapped[str] = mapped_column(index=True)
    area_id: Mapped[str] = mapped_column(index=True)
    supersedes_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("arm2_contract_op_values.id", deferrable=True, initially="DEFERRED"),
    )
    status: Mapped[str]
    value: Mapped[Decimal | None] = mapped_column(Numeric)
    printed_total: Mapped[Decimal | None] = mapped_column(Numeric)
    __table_args__ = (
        identity("CONTRACT-OP-VALUE"), *term_constraints("arm2_contract_ops", "op_id"),
        same_contract("area_id", "arm2_contract_areas"),
        UniqueConstraint("op_id", "area_id", "revision_id", "valid_from"),
        CheckConstraint("(status='MISSING' AND value IS NULL) OR "
                        "(status='EXPLICIT_ZERO' AND value=0 AND value IS NOT NULL) OR "
                        "(status='VALUE' AND value>0 AND value IS NOT NULL)", name="ck_arm2_contract_op_value"),
    )


class ContractRc(Identity, ContractOwned, Base):
    __tablename__ = "arm2_contract_rcs"
    stage_id: Mapped[str] = mapped_column(index=True)
    position: Mapped[str | None]
    source_mk_rc_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("arm2_contract_rcs.id", deferrable=True, initially="DEFERRED"), index=True,
    )
    __table_args__ = (identity("CONTRACT-RC"), UniqueConstraint("id", "contract_id"),
                      same_contract("stage_id", "arm2_contract_stages"))


class RateTerms(DatedTerms, Base):
    __tablename__ = "arm2_contract_rc_terms"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rc_id: Mapped[str] = mapped_column(index=True)
    supersedes_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("arm2_contract_rc_terms.id"))
    source_mk_term_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("arm2_contract_rc_terms.id"))
    name: Mapped[str]
    work_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_works.id"), index=True)
    unit_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_units.id"), index=True)
    area_id: Mapped[str | None] = mapped_column(index=True)
    basis: Mapped[Decimal | None] = mapped_column(Numeric)
    volume: Mapped[Decimal | None] = mapped_column(Numeric)
    tariff: Mapped[Decimal] = mapped_column(Numeric)
    amount: Mapped[Decimal | None] = mapped_column(Numeric)
    multiplicity: Mapped[Decimal | None] = mapped_column(Numeric)
    recurrence_text: Mapped[str | None]
    coefficient: Mapped[Decimal | None] = mapped_column(Numeric)
    scope_level: Mapped[str]
    method: Mapped[str]
    base_scale: Mapped[int | None]
    volume_scale: Mapped[int | None]
    money_scale: Mapped[int | None]
    area_order: Mapped[int | None]
    rounding_delta: Mapped[Decimal | None] = mapped_column(Numeric)
    rounding_reason: Mapped[str | None]
    proportion_numerator: Mapped[int | None] = mapped_column(BigInteger)
    proportion_denominator: Mapped[int | None] = mapped_column(BigInteger)
    __table_args__ = (
        *term_constraints("arm2_contract_rcs", "rc_id"), same_contract("area_id", "arm2_contract_areas"),
        UniqueConstraint("id", "contract_id"),
        CheckConstraint("scope_level IN ('STAGE','AREA','CELL')", name="ck_arm2_contract_rc_scope"),
        CheckConstraint("base_scale BETWEEN 0 AND 18 AND volume_scale BETWEEN 0 AND 18 "
                        "AND money_scale BETWEEN 0 AND 18", name="ck_arm2_contract_rc_scale"),
        CheckConstraint("volume >= 0 AND tariff >= 0 AND amount >= 0", name="ck_arm2_contract_rc_positive"),
        CheckConstraint(
            "rounding_delta IS NULL OR (area_id IS NOT NULL AND area_order IS NOT NULL AND rounding_reason IS NOT NULL)",
            name="ck_arm2_contract_rc_rounding_evidence",
        ),
    )


class RateOperand(ContractOwned, Base):
    __tablename__ = "arm2_contract_rc_operands"
    terms_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    op_id: Mapped[str | None] = mapped_column(index=True)
    rc_id: Mapped[str | None] = mapped_column(index=True)
    area_id: Mapped[str | None] = mapped_column(index=True)
    numerator: Mapped[int] = mapped_column(BigInteger)
    denominator: Mapped[int] = mapped_column(BigInteger)
    __table_args__ = (
        same_contract("terms_id", "arm2_contract_rc_terms"), same_contract("op_id", "arm2_contract_ops"),
        same_contract("rc_id", "arm2_contract_rcs"), same_contract("area_id", "arm2_contract_areas"),
        CheckConstraint("(op_id IS NULL) <> (rc_id IS NULL) AND numerator > 0 AND denominator > 0",
                        name="ck_arm2_contract_rc_operand"),
    )


class ContractAllocation(Identity, ContractOwned, Base):
    __tablename__ = "arm2_contract_allocations"
    source_mk_rc_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_contract_rcs.id"), index=True)
    sub_rc_id: Mapped[str] = mapped_column(index=True)
    __table_args__ = (identity("CONTRACT-ALLOC"), UniqueConstraint("id", "contract_id"),
                      same_contract("sub_rc_id", "arm2_contract_rcs"))


class AllocationTerms(DatedTerms, Base):
    __tablename__ = "arm2_contract_allocation_terms"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    allocation_id: Mapped[str] = mapped_column(index=True)
    supersedes_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("arm2_contract_allocation_terms.id"))
    area_id: Mapped[str | None] = mapped_column(String, ForeignKey("arm2_contract_areas.id"), index=True)
    transfer_method: Mapped[str]
    role: Mapped[str]
    numerator: Mapped[int | None] = mapped_column(BigInteger)
    denominator: Mapped[int | None] = mapped_column(BigInteger)
    amount: Mapped[Decimal | None] = mapped_column(Numeric)
    stage_limit: Mapped[Decimal | None] = mapped_column(Numeric)
    withdrawal_reason: Mapped[str | None]
    __table_args__ = (
        *term_constraints("arm2_contract_allocations", "allocation_id"),
        CheckConstraint("role IN ('QUANTIFIED_TRANSFER','TERRITORY_ACCESS')", name="ck_arm2_contract_alloc_role"),
        CheckConstraint("stage_limit IS NULL OR (stage_limit >= 0 AND area_id IS NULL)",
                        name="ck_arm2_contract_alloc_limit"),
    )


class ContractCellVersion(Identity, ContractOwned, Base):
    __tablename__ = "arm2_contract_cell_versions"
    op_id: Mapped[str] = mapped_column(index=True)
    territory_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_territories.id"), index=True)
    supersedes_id: Mapped[str | None]
    valid_from: Mapped[date | None]
    valid_to: Mapped[date | None]
    source_locator: Mapped[str]
    method: Mapped[str]
    certainty: Mapped[str]
    coverage: Mapped[str]
    state: Mapped[str]
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None]
    basis_ids: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    __table_args__ = (
        identity("CONTRACT-CELL-VER"), UniqueConstraint("id", "contract_id"),
        same_contract("op_id", "arm2_contract_ops"),
        same_contract("supersedes_id", "arm2_contract_cell_versions", deferred=True),
        CheckConstraint("valid_to IS NULL OR (valid_from IS NOT NULL AND valid_from < valid_to)",
                        name="ck_arm2_contract_cell_period"),
        CheckConstraint("(state='DRAFT' AND approved_at IS NULL) OR "
                        "(state IN ('APPROVED','HISTORICAL') AND approved_at IS NOT NULL AND valid_from IS NOT NULL)",
                        name="ck_arm2_contract_cell_state"),
    )


class CellVersionBasis(Base):
    __tablename__ = "arm2_contract_cell_version_basis"
    version_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_contract_cell_versions.id"), primary_key=True)
    op_value_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_contract_op_values.id"), primary_key=True, index=True)


class ContractCellItem(Identity, Base):
    __tablename__ = "arm2_contract_cell_items"
    version_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_contract_cell_versions.id"), index=True)
    cell_id: Mapped[str] = mapped_column(String, ForeignKey("arm2_cells.id"), index=True)
    numerator: Mapped[int | None] = mapped_column(BigInteger)
    denominator: Mapped[int | None] = mapped_column(BigInteger)
    volume: Mapped[Decimal | None] = mapped_column(Numeric)
    __table_args__ = (
        identity("CONTRACT-CELL-ITEM"), UniqueConstraint("version_id", "cell_id"),
        CheckConstraint("(numerator IS NULL AND denominator IS NULL) OR "
                        "(numerator >= 0 AND denominator > 0 AND volume IS NULL "
                        "AND numerator IS NOT NULL AND denominator IS NOT NULL)", name="ck_arm2_contract_cell_share"),
        CheckConstraint("volume IS NULL OR volume >= 0", name="ck_arm2_contract_cell_volume"),
    )


class ContractImportReceipt(Base):
    __tablename__ = "arm2_contract_import_receipts"
    target: Mapped[str] = mapped_column(primary_key=True)
    manifest_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    principal_id: Mapped[int] = mapped_column(Integer)
    result: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        CheckConstraint("target='arm2-issue101-test' AND manifest_sha256 ~ '^[0-9a-f]{64}$' AND principal_id > 0"),
    )
