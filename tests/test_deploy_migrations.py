import os

import pytest

os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-at-least-32-characters")
os.environ.setdefault("DB_URL", "sqlite:///:memory:")

from app import create_app
from app.config import Config
from app import deploy_migrations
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
