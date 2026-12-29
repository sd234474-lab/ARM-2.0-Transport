"""Exercise the additive upgrade on a populated, disposable 0079 database."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, text

from alembic import command
from app.config import settings


def test_0080_preserves_existing_geography_measurement_and_history(isolated_arm2_database_at, monkeypatch):
    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    with isolated_arm2_database_at("0079") as url:
        monkeypatch.setenv("DATABASE_URL", url)
        settings.cache_clear()
        engine = create_engine(url)
        try:
            queries = (
                "SELECT id, name, symbol, factor, group_id, version FROM arm2_units ORDER BY id",
                "SELECT id, name, base_unit_id, version FROM arm2_unit_groups ORDER BY id",
                "SELECT * FROM arm2_history_events ORDER BY event_id",
                "SELECT id, name, state, source_id FROM arm2_territories ORDER BY id",
                "SELECT id, name, state, source_id FROM arm2_cells ORDER BY id",
                "SELECT id, parent_id, current_revision_id FROM arm2_documents ORDER BY id",
                "SELECT id, document_id, sha256 FROM arm2_document_files ORDER BY id",
            )
            with engine.connect() as connection:
                before = [connection.execute(text(query)).all() for query in queries]
            assert len(before[0]) == len(before[1]) == 5
            assert before[2]
            command.upgrade(cfg, "0080")
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0080"
                assert connection.scalar(text("SELECT count(*) FROM arm2_units WHERE archive_state='ACTIVE'")) == 5
                assert [connection.execute(text(query)).all() for query in queries] == before
                assert connection.scalar(text("SELECT count(*) FROM arm2_contracts")) == 0
            command.downgrade(cfg, "0079")
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0079"
                assert [connection.execute(text(query)).all() for query in queries] == before
        finally:
            engine.dispose()
            settings.cache_clear()
