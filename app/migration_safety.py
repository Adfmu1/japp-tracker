from collections.abc import Iterable
from dataclasses import dataclass

from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy.exc import SQLAlchemyError

EXPAND = "expand"
CONTRACT = "contract"
SUPPORTED_CLASSIFICATIONS = {EXPAND, CONTRACT}


class MigrationClassificationError(ValueError):
    """Raised when a pending migration has no recognized safety classification."""


class MigrationStateError(RuntimeError):
    """Raised when the database's current migration state cannot be inspected."""


@dataclass(frozen=True)
class MigrationRevision:
    revision: str
    classification: str


@dataclass(frozen=True)
class MigrationPlan:
    pending_revisions: tuple[MigrationRevision, ...]

    @property
    def automatically_runnable_revisions(self) -> tuple[str, ...]:
        revisions = []
        for revision in self.pending_revisions:
            if revision.classification == CONTRACT:
                break
            revisions.append(revision.revision)
        return tuple(revisions)

    @property
    def expand_revisions(self) -> tuple[str, ...]:
        return tuple(
            revision.revision
            for revision in self.pending_revisions
            if revision.classification == EXPAND
        )

    @property
    def contract_revisions(self) -> tuple[str, ...]:
        return tuple(
            revision.revision
            for revision in self.pending_revisions
            if revision.classification == CONTRACT
        )

    @property
    def requires_approval(self) -> bool:
        return bool(self.contract_revisions)


def create_migration_plan(revisions: Iterable[Script]) -> MigrationPlan:
    pending_revisions = []
    for revision in revisions:
        classification = getattr(revision, "deployment_classification", None)
        if classification is None:
            classification = getattr(
                getattr(revision, "module", None),
                "deployment_classification",
                None,
            )
        if classification not in SUPPORTED_CLASSIFICATIONS:
            raise MigrationClassificationError(
                f"Migration {revision.revision} has a missing or unsupported "
                "deployment classification."
            )
        pending_revisions.append(
            MigrationRevision(
                revision=revision.revision,
                classification=classification,
            )
        )

    return MigrationPlan(pending_revisions=tuple(pending_revisions))


def inspect_migration_state(
    connection, script_directory: ScriptDirectory
) -> MigrationPlan:
    try:
        current_heads = MigrationContext.configure(connection).get_current_heads()
        lower_revision = list(current_heads) or "base"
        pending_revisions = list(
            reversed(list(script_directory.iterate_revisions("heads", lower_revision)))
        )
    except (AttributeError, CommandError, SQLAlchemyError, TypeError, ValueError):
        raise MigrationStateError(
            "Unable to inspect database migration state."
        ) from None

    return create_migration_plan(pending_revisions)
