"""Work identities for ARM2 contracts. The Metka catalog remains an external reference."""

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Work(Base):
    __tablename__ = "arm2_works"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String(500))
    short_name: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None]
    unit_id: Mapped[str | None] = mapped_column(ForeignKey("arm2_units.id"), index=True)
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("arm2_works.id", deferrable=True, initially="DEFERRED"), index=True,
    )
    metka_work_type_id: Mapped[int | None] = mapped_column(ForeignKey("work_types.id"), index=True)
    archive_state: Mapped[str] = mapped_column(String(12))
    version: Mapped[int] = mapped_column(Integer, default=1)

    __table_args__ = (
        CheckConstraint("id ~ '^WORK-[0-9]{6,}$' AND version > 0", name="ck_arm2_work_identity"),
        CheckConstraint("btrim(name) <> '' AND archive_state IN ('ACTIVE','ARCHIVED')", name="ck_arm2_work_state"),
        CheckConstraint("parent_id IS DISTINCT FROM id", name="ck_arm2_work_not_own_parent"),
    )
