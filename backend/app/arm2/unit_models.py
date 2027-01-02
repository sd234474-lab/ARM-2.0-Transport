"""Measurement groups and units on the common ARM2 object lifecycle."""

from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class UnitGroup(Base):
    __tablename__ = "arm2_unit_groups"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    base_unit_id: Mapped[str] = mapped_column(String)
    version: Mapped[int] = mapped_column(Integer, default=1)
    archive_state: Mapped[str] = mapped_column(String, default="ACTIVE", server_default="ACTIVE")

    __table_args__ = (
        ForeignKeyConstraint(
            ("base_unit_id", "id"), ("arm2_units.id", "arm2_units.group_id"),
            name="fk_arm2_unit_group_base", use_alter=True, deferrable=True, initially="DEFERRED",
        ),
        CheckConstraint("id ~ '^UNIT-GRP-[0-9]{6,}$' AND version > 0", name="ck_arm2_unit_group_identity"),
        CheckConstraint("btrim(name) <> ''", name="ck_arm2_unit_group_name"),
        CheckConstraint("archive_state IN ('ACTIVE', 'ARCHIVED')", name="ck_arm2_unit_groups_archive_state"),
    )


class Unit(Base):
    __tablename__ = "arm2_units"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    symbol: Mapped[str] = mapped_column(String)
    group_id: Mapped[str] = mapped_column(
        ForeignKey("arm2_unit_groups.id", name="fk_arm2_unit_group", ondelete="RESTRICT"), index=True,
    )
    coefficient: Mapped[Decimal] = mapped_column("factor", Numeric())
    version: Mapped[int] = mapped_column(Integer, default=1)
    archive_state: Mapped[str] = mapped_column(String, default="ACTIVE", server_default="ACTIVE")

    __table_args__ = (
        UniqueConstraint("id", "group_id", name="uq_arm2_unit_id_group"),
        CheckConstraint("id ~ '^UNIT-[0-9]{6,}$' AND version > 0", name="ck_arm2_unit_identity"),
        CheckConstraint("btrim(name) <> '' AND btrim(symbol) <> ''", name="ck_arm2_unit_name_symbol"),
        CheckConstraint("factor > 0 AND factor < 'Infinity'::numeric", name="ck_arm2_unit_factor"),
        CheckConstraint("archive_state IN ('ACTIVE', 'ARCHIVED')", name="ck_arm2_units_archive_state"),
    )

    @property
    def factor(self) -> str:
        # Keep the exact decimal value in the API and in shared JSON history.
        value = format(self.coefficient, "f")
        return value.rstrip("0").rstrip(".") if "." in value else value

    @factor.setter
    def factor(self, value: str) -> None:
        self.coefficient = Decimal(value)
