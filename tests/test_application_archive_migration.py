import importlib

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_archive_migration_defaults_existing_and_new_rows_to_unarchived():
    migration = importlib.import_module(
        "migrations.versions.8b7dcf3a5e12_add_application_archive"
    )
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "CREATE TABLE job_applications (id INTEGER PRIMARY KEY, stage TEXT)"
            )
        )
        connection.execute(
            sa.text("INSERT INTO job_applications VALUES (1, 'Interview')")
        )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            connection.execute(
                sa.text("INSERT INTO job_applications (id, stage) VALUES (2, 'Draft')")
            )
            columns = sa.inspect(connection).get_columns("job_applications")
            archived = next(
                column for column in columns if column["name"] == "archived"
            )
            assert archived["nullable"] is False
            assert connection.execute(
                sa.text("SELECT stage, archived FROM job_applications ORDER BY id")
            ).all() == [("Interview", 0), ("Draft", 0)]

            migration.downgrade()
            assert connection.execute(
                sa.text("SELECT * FROM job_applications ORDER BY id")
            ).all() == [(1, "Interview"), (2, "Draft")]
