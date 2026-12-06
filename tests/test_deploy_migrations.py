import os

import pytest

os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-at-least-32-characters")
os.environ.setdefault("DB_URL", "sqlite:///:memory:")

from app import create_app, deploy_migrations
from app.config import Config
from app.migration_safety import (
    MigrationClassification,
    MigrationPlan,
    MigrationRevision,
)


def _plan(*revisions):
    return MigrationPlan(
        tuple(
            MigrationRevision(revision, MigrationClassification(classification))
            for revision, classification in revisions
        )
    )


def test_migration_inspection_uses_registered_migrate_instance(monkeypatch):
    observed = {}
    monkeypatch.setattr(
        deploy_migrations,
        "inspect_migration_state",
        lambda connection, script_directory: (
            observed.update(connection=connection, script_directory=script_directory)
            or _plan()
        ),
    )
    app = create_app(Config)

    with app.app_context():
        plan = deploy_migrations._inspect_pending_migration_plan()

    assert plan.pending_revisions == ()
    assert observed["connection"].closed
    assert observed["script_directory"].get_heads() == ["31efa3e70c8b"]


def test_upgrade_uses_registered_migrate_instance(monkeypatch):
    calls = []
    monkeypatch.setattr(
        deploy_migrations.command,
        "upgrade",
        lambda config, revision: calls.append((config, revision)),
    )
    app = create_app(Config)

    with app.app_context():
        deploy_migrations._upgrade_database_to_revision("31efa3e70c8b")

    assert calls[0][0].get_main_option("script_location") == "migrations"
    assert calls[0][1] == "31efa3e70c8b"


def test_unapproved_contract_runs_only_expansion_prefix(monkeypatch):
    calls = []
    monkeypatch.setattr(
        deploy_migrations,
        "_inspect_pending_migration_plan",
        lambda: _plan(("expand", "expand"), ("contract", "contract")),
    )
    monkeypatch.setattr(
        deploy_migrations,
        "_upgrade_database_to_revision",
        calls.append,
    )

    with pytest.raises(deploy_migrations.ContractApprovalRequired):
        deploy_migrations.upgrade_pending_migrations(contract_approved=False)

    assert calls == ["expand"]


def test_approved_contract_applies_complete_pending_plan(monkeypatch):
    calls = []
    monkeypatch.setattr(
        deploy_migrations,
        "_inspect_pending_migration_plan",
        lambda: _plan(("expand", "expand"), ("contract", "contract")),
    )
    monkeypatch.setattr(
        deploy_migrations,
        "_upgrade_database_to_revision",
        calls.append,
    )

    applied = deploy_migrations.upgrade_pending_migrations(contract_approved=True)

    assert applied == ("expand", "contract")
    assert calls == ["contract"]


def test_flask_cli_requires_explicit_contract_approval_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(
        deploy_migrations,
        "_inspect_pending_migration_plan",
        lambda: _plan(("contract", "contract")),
    )
    monkeypatch.setattr(
        deploy_migrations,
        "_upgrade_database_to_revision",
        calls.append,
    )

    app = create_app(Config)
    runner = app.test_cli_runner()

    denied = runner.invoke(args=["deploy-migrate"])
    approved = runner.invoke(args=["deploy-migrate", "--approve-contract-migrations"])

    assert denied.exit_code != 0
    assert "explicit approval" in denied.output.lower()
    assert approved.exit_code == 0
    assert calls == ["contract"]


def test_flask_cli_rejects_invalid_approval_environment(monkeypatch):
    calls = []
    monkeypatch.setattr(
        deploy_migrations,
        "_inspect_pending_migration_plan",
        lambda: _plan(("expand", "expand")),
    )
    monkeypatch.setattr(
        deploy_migrations,
        "_upgrade_database_to_revision",
        calls.append,
    )
    monkeypatch.setenv("CONTRACT_MIGRATION_APPROVED", "yes")

    result = create_app(Config).test_cli_runner().invoke(args=["deploy-migrate"])

    assert result.exit_code != 0
    assert "must be true or false" in result.output
    assert calls == []
