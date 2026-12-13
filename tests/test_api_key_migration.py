import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_api_key_migration_upgrade_and_downgrade():
    path = (
        Path(__file__).resolve().parents[1]
        / "migrations/versions/4f9d79c1a412_add_api_keys.py"
    )
    spec = importlib.util.spec_from_file_location("api_key_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (id CHAR(32) PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            assert "api_keys" in inspector.get_table_names()
            assert inspector.get_pk_constraint("api_keys")["constrained_columns"] == [
                "user_id"
            ]
            foreign_key = inspector.get_foreign_keys("api_keys")[0]
            assert foreign_key.get("options", {}).get("ondelete") == "CASCADE"
            migration.downgrade()
            assert "api_keys" not in sa.inspect(connection).get_table_names()
