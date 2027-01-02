from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Identity, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

CONTRACT_HISTORY_TYPES = (
    "CONTRACT", "CONTRACT-REV", "CONTRACT-STAGE", "CONTRACT-AREA", "CONTRACT-OP", "CONTRACT-OP-VALUE",
    "CONTRACT-RC", "CONTRACT-ALLOC", "CONTRACT-CELL-VER", "CONTRACT-CELL-ITEM",
)


class HistoryEvent(Base):
    __tablename__ = "arm2_history_events"

    event_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    object_type: Mapped[str] = mapped_column(String, nullable=False)
    object_id: Mapped[str] = mapped_column(String, nullable=False)
    operation: Mapped[str] = mapped_column(String, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    actor_kind: Mapped[str] = mapped_column(String, nullable=False)
    actor_id: Mapped[str] = mapped_column(String, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String)
    version_before: Mapped[int | None] = mapped_column(Integer)
    version_after: Mapped[int | None] = mapped_column(Integer)
    changes: Mapped[dict] = mapped_column(JSONB, nullable=False)
    related_objects: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    __table_args__ = (
        CheckConstraint(
            "object_type IN ('TYPE','VEH','CP','ORG','CPREP','ORGREP','DOC-KIND','DOCUMENT',"
            "'APPROVAL','APPROVAL-ITEM','UNIT','UNIT-GRP','TERR','CELL','WORK',"
            + ",".join(repr(kind) for kind in CONTRACT_HISTORY_TYPES) + ")",
            name="ck_arm2_history_object_type",
        ),
        CheckConstraint(
            "(object_type = 'TYPE' AND object_id ~ '^TYPE-[0-9]{6,}$') OR "
            "(object_type = 'VEH' AND object_id ~ '^VEH-[0-9]{6,}$') OR "
            "(object_type = 'CP' AND object_id ~ '^CP-[0-9]{6,}$') OR "
            "(object_type = 'ORG' AND object_id ~ '^ORG-[0-9]{6,}$') OR "
            "(object_type = 'CPREP' AND object_id ~ '^CPREP-[0-9]{6,}$') OR "
            "(object_type = 'ORGREP' AND object_id ~ '^ORGREP-[0-9]{6,}$') OR "
            "(object_type = 'DOC-KIND' AND object_id ~ '^DOC-KIND-[0-9]{6,}$') OR "
            "(object_type = 'DOCUMENT' AND object_id ~ '^DOCUMENT-[0-9]{6,}$') OR "
            "(object_type = 'APPROVAL' AND object_id ~ '^APPROVAL-[0-9]{6,}$') OR "
            "(object_type = 'APPROVAL-ITEM' AND object_id ~ '^APPROVAL-ITEM-[0-9]{6,}$') OR "
            "(object_type = 'UNIT' AND object_id ~ '^UNIT-[0-9]{6,}$') OR "
            "(object_type = 'UNIT-GRP' AND object_id ~ '^UNIT-GRP-[0-9]{6,}$') OR "
            "(object_type = 'TERR' AND object_id ~ '^TERR-[0-9]{6,}$') OR "
            "(object_type = 'CELL' AND object_id ~ '^CELL-[0-9]{6,}$') OR "
            "(object_type = 'WORK' AND object_id ~ '^WORK-[0-9]{6,}$') OR "
            + " OR ".join(f"(object_type = '{kind}' AND object_id ~ '^{kind}-[0-9]{{6,}}$')"
                          for kind in CONTRACT_HISTORY_TYPES),
            name="ck_arm2_history_object_id",
        ),
        CheckConstraint("operation IN ('CREATED', 'UPDATED', 'MARKED', 'UNMARKED', 'DELETED')", name="ck_arm2_history_operation"),
        CheckConstraint("btrim(actor_kind) <> ''", name="ck_arm2_history_actor_kind"),
        CheckConstraint("btrim(actor_id) <> ''", name="ck_arm2_history_actor_id"),
        CheckConstraint("btrim(source) <> ''", name="ck_arm2_history_source"),
        CheckConstraint(
            "correlation_id IS NULL OR btrim(correlation_id) <> ''",
            name="ck_arm2_history_correlation",
        ),
        CheckConstraint(
            "version_before IS NULL OR version_before > 0",
            name="ck_arm2_history_version_before",
        ),
        CheckConstraint(
            "version_after IS NULL OR version_after > 0",
            name="ck_arm2_history_version_after",
        ),
        CheckConstraint(
            "(operation = 'CREATED' AND version_before IS NULL AND version_after = 1) OR "
            "(operation = 'UPDATED' AND version_before IS NOT NULL "
            "AND version_after IS NOT NULL AND version_after > version_before) OR "
            "(operation IN ('MARKED', 'UNMARKED') AND version_before IS NOT NULL "
            "AND version_after IS NOT NULL AND version_after = version_before) OR "
            "(operation = 'DELETED' AND version_before IS NOT NULL AND version_after IS NULL)",
            name="ck_arm2_history_versions",
        ),
        CheckConstraint(
            "jsonb_typeof(changes) = 'object' AND changes <> '{}'::jsonb",
            name="ck_arm2_history_changes",
        ),
        CheckConstraint(
            "jsonb_typeof(related_objects) = 'array'",
            name="ck_arm2_history_related_objects",
        ),
        Index(
            "ix_arm2_history_object_chronology",
            "object_type",
            "object_id",
            "occurred_at",
            "event_id",
        ),
    )
