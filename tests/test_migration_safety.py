from pathlib import Path
from typing import cast

import pytest
from alembic.config import Config
from alembic.script import Script, ScriptDirectory
from sqlalchemy import create_engine, text

from app.migration_safety import (
    MigrationClassification,
    MigrationClassificationError,
    MigrationPlan,
    MigrationRevision,
    MigrationStateError,
    apply_pending_migrations,
    create_migration_plan,
    inspect_migration_state,
)

ROOT = Path(__file__).resolve().parents[1]


def _migration_directory(tmp_path):
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "a_expand.py").write_text(
        "revision = 'a_expand'\n"
        "down_revision = None\n"
        "deployment_classification = 'expand'\n"
    )
    (versions / "b_contract.py").write_text(
        "revision = 'b_contract'\n"
        "down_revision = 'a_expand'\n"
        "deployment_classification = 'contract'\n"
    )
    config = Config()
    config.set_main_option("script_location", str(tmp_path))
    return ScriptDirectory.from_config(config)


def test_existing_migrations_have_supported_explicit_classifications():
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    scripts = ScriptDirectory.from_config(config)

    plan = create_migration_plan(scripts.walk_revisions())

    assert len(plan.pending_revisions) == 4
    assert all(
        isinstance(revision.classification, MigrationClassification)
        for revision in plan.pending_revisions
    )


def test_no_pending_revisions_do_not_require_approval():
    plan = create_migration_plan([])

    assert plan.pending_revisions == ()
    assert plan.requires_approval is False


def test_automatic_migration_plan_stops_at_contract_revision(tmp_path):
    scripts = _migration_directory(tmp_path)
    engine = create_engine("sqlite:///:memory:")

    with engine.connect() as connection:
        plan = inspect_migration_state(connection, scripts)

    assert [revision.revision for revision in plan.pending_revisions] == [
        "a_expand",
        "b_contract",
    ]
    assert plan.requires_approval is True
    assert plan.automatically_runnable_revisions == ("a_expand",)


def test_unapproved_contract_migration_does_not_run():
    plan = MigrationPlan(
        (MigrationRevision("contract_1", MigrationClassification.CONTRACT),)
    )
    targets = []

    executed = apply_pending_migrations(plan, targets.append)

    assert executed == ()
    assert targets == []


def test_unapproved_migration_runs_only_expand_prefix():
    plan = MigrationPlan(
        (
            MigrationRevision("expand_1", MigrationClassification.EXPAND),
            MigrationRevision("contract_1", MigrationClassification.CONTRACT),
            MigrationRevision("expand_2", MigrationClassification.EXPAND),
        )
    )
    targets = []

    executed = apply_pending_migrations(plan, targets.append)

    assert executed == ("expand_1",)
    assert targets == ["expand_1"]


def test_approved_migration_runs_through_contract_revision():
    plan = MigrationPlan(
        (
            MigrationRevision("expand_1", MigrationClassification.EXPAND),
            MigrationRevision("contract_1", MigrationClassification.CONTRACT),
        )
    )
    targets = []

    executed = apply_pending_migrations(
        plan,
        targets.append,
        contract_approved=True,
    )

    assert executed == ("expand_1", "contract_1")
    assert targets == ["contract_1"]


def test_no_pending_migrations_does_not_invoke_upgrade():
    targets = []

    executed = apply_pending_migrations(
        create_migration_plan([]),
        targets.append,
    )

    assert executed == ()
    assert targets == []


def test_database_at_head_has_no_pending_migrations(tmp_path):
    scripts = _migration_directory(tmp_path)
    engine = create_engine("sqlite:///:memory:")

    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE alembic_version "
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
        )
        connection.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('b_contract')")
        )

    with engine.connect() as connection:
        plan = inspect_migration_state(connection, scripts)

    assert plan.pending_revisions == ()
    assert plan.requires_approval is False


@pytest.mark.parametrize("classification", [None, "unknown", "safe"])
def test_unclassified_or_unknown_revision_fails_closed(classification):
    revision = type(
        "Revision",
        (),
        {
            "revision": "bad_revision",
            "module": type(
                "MigrationModule",
                (),
                {"deployment_classification": classification},
            )(),
        },
    )()

    with pytest.raises(MigrationClassificationError, match="bad_revision"):
        create_migration_plan([cast(Script, revision)])


def test_database_state_failure_returns_non_sensitive_error(tmp_path):
    scripts = _migration_directory(tmp_path)

    with pytest.raises(
        MigrationStateError, match="Unable to inspect database migration state"
    ):
        inspect_migration_state(object(), scripts)
