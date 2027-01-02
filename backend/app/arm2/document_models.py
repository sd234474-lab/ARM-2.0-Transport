from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.arm2.document_parents import PARENT_CHECK
from app.db import Base


class Document(Base):
    __tablename__ = "arm2_documents"
    __mapper_args__ = {"eager_defaults": False}
    id: Mapped[str] = mapped_column(String, primary_key=True)
    parent_type: Mapped[str] = mapped_column(String, nullable=False)
    parent_id: Mapped[str] = mapped_column(String, nullable=False)
    kind_ref: Mapped[str] = mapped_column(
        String, ForeignKey("arm2_document_kinds.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(String)
    archive_state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'Неархивный'"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    current_revision_id: Mapped[str | None] = mapped_column(String)
    # Storage-only generated keys give a polymorphic parent real typed FKs.
    # They cannot be supplied by an operator or appear in the command/response.
    _cp: Mapped[str | None] = mapped_column(
        "_cp",
        String,
        Computed("CASE WHEN parent_type='CP' THEN parent_id END", persisted=True),
        ForeignKey("arm2_counterparties.id", ondelete="RESTRICT"),
    )
    _org: Mapped[str | None] = mapped_column(
        "_org",
        String,
        Computed("CASE WHEN parent_type='ORG' THEN parent_id END", persisted=True),
        ForeignKey("arm2_organizations.id", ondelete="RESTRICT"),
    )
    _veh: Mapped[str | None] = mapped_column(
        "_veh",
        String,
        Computed("CASE WHEN parent_type='VEH' THEN parent_id END", persisted=True),
        ForeignKey("arm2_vehicles.id", ondelete="RESTRICT"),
    )
    _contract: Mapped[str | None] = mapped_column(
        String, Computed("CASE WHEN parent_type='CONTRACT' THEN parent_id END", persisted=True),
        ForeignKey("arm2_contracts.id", name="fk_arm2_documents_contract", use_alter=True, ondelete="RESTRICT"),
        deferred=True,
    )
    __table_args__ = (
        ForeignKeyConstraint(["current_revision_id", "id"], ["arm2_document_revisions.id", "arm2_document_revisions.document_id"], name="fk_arm2_document_current_revision", use_alter=True, ondelete="RESTRICT"),
        CheckConstraint("id ~ '^DOCUMENT-[0-9]{6,}$'", name="ck_arm2_documents_id"),
        CheckConstraint(
            PARENT_CHECK,
            name="ck_arm2_documents_parent",
        ),
        CheckConstraint(
            "name=btrim(name) AND name<>'' AND name !~ '^[[:space:]]|[[:space:]]$'",
            name="ck_arm2_documents_name",
        ),
        CheckConstraint("archive_state IN ('Неархивный','Архивный')", name="ck_arm2_documents_archive"),
        CheckConstraint("version>0", name="ck_arm2_documents_version"),
        Index("ix_arm2_documents_parent_kind", "parent_type", "parent_id", "kind_ref", "archive_state"),
    )
