"""Temporal geography owned by ARM2. District remains owned by Metka."""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Validity:
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]


class CatalogRecord(Validity):
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    description: Mapped[str | None]
    source_id: Mapped[str | None] = mapped_column(String, unique=True)
    display_order: Mapped[int]
    state: Mapped[str]
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def catalog_checks(kind):
    prefix = f"ck_arm2_{kind.lower()}"
    return (
        CheckConstraint(f"id ~ '^{kind}-[0-9]{{6,}}$' AND version > 0", name=f"{prefix}_identity"),
        CheckConstraint("btrim(name) <> '' AND state IN ('ACTIVE', 'ARCHIVED')", name=f"{prefix}_attributes"),
        CheckConstraint("valid_to IS NULL OR valid_from < valid_to", name=f"{prefix}_period"),
    )


class Territory(CatalogRecord, Base):
    __tablename__ = "arm2_territories"
    __table_args__ = catalog_checks("TERR")

    district_periods: Mapped[list["TerritoryDistrictPeriod"]] = relationship(
        order_by="TerritoryDistrictPeriod.valid_from, TerritoryDistrictPeriod.district_id",
        passive_deletes=True,
    )

    @property
    def district_timeline(self):
        return period_snapshot(self.district_periods, "district_id")


class Cell(CatalogRecord, Base):
    __tablename__ = "arm2_cells"
    __table_args__ = catalog_checks("CELL")

    address_description: Mapped[str | None]
    territory_periods: Mapped[list["CellTerritoryPeriod"]] = relationship(
        order_by="CellTerritoryPeriod.valid_from", passive_deletes=True,
    )
    wialon_periods: Mapped[list["CellWialonPeriod"]] = relationship(
        order_by="CellWialonPeriod.valid_from", passive_deletes=True,
    )

    @property
    def territory_timeline(self):
        return period_snapshot(self.territory_periods, "territory_id")

    @property
    def wialon_timeline(self):
        return period_snapshot(self.wialon_periods, "resource_id", "zone_id")


def period_snapshot(rows, *keys):
    return sorted(
        [{**{key: getattr(row, key) for key in keys}, "valid_from": row.valid_from.isoformat(),
          "valid_to": row.valid_to.isoformat() if row.valid_to else None} for row in rows],
        key=lambda item: (item["valid_from"], *(item[key] for key in keys)),
    )


class RelationPeriod(Validity):
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class CellTerritoryPeriod(RelationPeriod, Base):
    __tablename__ = "arm2_cell_territory_periods"
    __table_args__ = (
        UniqueConstraint("cell_id", "valid_from"),
        CheckConstraint("valid_to IS NULL OR valid_from < valid_to", name="ck_arm2_cell_territory_period"),
    )

    cell_id: Mapped[str] = mapped_column(ForeignKey("arm2_cells.id"), index=True)
    territory_id: Mapped[str] = mapped_column(ForeignKey("arm2_territories.id"), index=True)


class TerritoryDistrictPeriod(RelationPeriod, Base):
    __tablename__ = "arm2_territory_district_periods"
    __table_args__ = (
        UniqueConstraint("territory_id", "district_id", "valid_from"),
        CheckConstraint("valid_to IS NULL OR valid_from < valid_to", name="ck_arm2_territory_district_period"),
    )

    territory_id: Mapped[str] = mapped_column(ForeignKey("arm2_territories.id"), index=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id"), index=True)


class CellWialonPeriod(RelationPeriod, Base):
    __tablename__ = "arm2_cell_wialon_periods"
    __table_args__ = (
        UniqueConstraint("cell_id", "valid_from"),
        CheckConstraint("valid_to IS NULL OR valid_from < valid_to", name="ck_arm2_cell_wialon_period"),
        CheckConstraint("resource_id > 0 AND zone_id > 0", name="ck_arm2_cell_wialon_identity"),
    )

    cell_id: Mapped[str] = mapped_column(ForeignKey("arm2_cells.id"), index=True)
    resource_id: Mapped[int] = mapped_column(BigInteger)
    zone_id: Mapped[int] = mapped_column(BigInteger)
