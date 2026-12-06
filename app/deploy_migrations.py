import os

import click
from alembic import command
from alembic.script import ScriptDirectory
from flask import Flask, current_app
from flask.cli import with_appcontext

from .migration_safety import (
    MigrationClassificationError,
    MigrationStateError,
    apply_pending_migrations,
    inspect_migration_state,
)
from .models import db


class ContractApprovalRequired(RuntimeError):
    """Raised when a pending contract migration has no release approval."""


def _inspect_pending_migration_plan():
    migrate = current_app.extensions["migrate"].migrate
    config = migrate.get_config()
    script_directory = ScriptDirectory.from_config(config)
    with db.engine.connect() as connection:
        return inspect_migration_state(connection, script_directory)


def _upgrade_database_to_revision(revision: str) -> None:
    migrate = current_app.extensions["migrate"].migrate
    command.upgrade(migrate.get_config(), revision)


def upgrade_pending_migrations(contract_approved: bool) -> tuple[str, ...]:
    plan = _inspect_pending_migration_plan()
    if plan.requires_approval:
        if contract_approved:
            apply_pending_migrations(
                plan,
                _upgrade_database_to_revision,
                contract_approved=True,
            )
            return tuple(revision.revision for revision in plan.pending_revisions)

        executed = apply_pending_migrations(plan, _upgrade_database_to_revision)
        raise ContractApprovalRequired(
            "Pending contract migration requires explicit approval "
            f"after {len(executed)} expansion migration(s)."
        )

    return apply_pending_migrations(plan, _upgrade_database_to_revision)


def register_deploy_migrations_command(app: Flask) -> None:
    @app.cli.command("deploy-migrate")
    @click.option(
        "--approve-contract-migrations",
        is_flag=True,
        help="Approve pending contract/destructive migrations for this release.",
    )
    @with_appcontext
    def deploy_migrate(approve_contract_migrations: bool) -> None:
        configured_approval = os.environ.get("CONTRACT_MIGRATION_APPROVED", "false")
        if configured_approval not in {"true", "false"}:
            raise click.ClickException(
                "CONTRACT_MIGRATION_APPROVED must be true or false."
            )
        contract_approved = approve_contract_migrations or configured_approval == "true"

        try:
            revisions = upgrade_pending_migrations(contract_approved)
        except (
            ContractApprovalRequired,
            MigrationClassificationError,
            MigrationStateError,
        ) as error:
            raise click.ClickException(str(error)) from None
        except Exception:  # noqa: BLE001 - migration exceptions may contain DB URLs
            raise click.ClickException(
                "Migration deployment failed; database changes were not "
                "automatically reversed."
            ) from None

        if revisions:
            click.echo(f"Applied {len(revisions)} approved migration revision(s).")
        else:
            click.echo("Database schema is already current.")
