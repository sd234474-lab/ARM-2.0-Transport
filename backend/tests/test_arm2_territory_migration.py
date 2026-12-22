"""Preservation of pre-existing rows and UNIT across both upgrade paths."""

import pytest
from sqlalchemy import create_engine, text
from test_arm2_reference_semantics_migration import config, snapshot

from alembic import command
from app.config import settings


@pytest.mark.parametrize("isolated_arm2_database_url", ["0077", "0078"], indirect=True)
def test_territories_upgrade_preserves_prior_rows(isolated_arm2_database_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", isolated_arm2_database_url)
    settings.cache_clear()
    database = create_engine(isolated_arm2_database_url)
    try:
        with database.begin() as conn:
            prior = conn.scalar(text("SELECT version_num FROM alembic_version"))
            conn.execute(text("""
                INSERT INTO districts (name, active, geometry)
                VALUES ('pre-0079 district', true, ST_GeomFromText('MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))',4326))
            """))
        if prior == "0077":
            command.upgrade(config(), "0078")
        before = snapshot(database)
        command.upgrade(config(), "0079")
        assert snapshot(database) == before
        with database.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0079"
            assert conn.scalar(text("SELECT name FROM districts")) == "pre-0079 district"
            assert conn.scalar(text("SELECT count(*) FROM arm2_units")) == 5
            for table in ("arm2_territories", "arm2_cells", "arm2_cell_territory_periods",
                          "arm2_territory_district_periods", "arm2_cell_wialon_periods"):
                assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        command.downgrade(config(), "0078")
        assert snapshot(database) == before
    finally:
        database.dispose()
        settings.cache_clear()
