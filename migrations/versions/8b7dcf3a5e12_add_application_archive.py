"""Add application archive status.

Revision ID: 8b7dcf3a5e12
Revises: 4f9d79c1a412
"""

from alembic import op
import sqlalchemy as sa

revision = "8b7dcf3a5e12"
down_revision = "4f9d79c1a412"
branch_labels = None
depends_on = None
deployment_classification = "expand"


def upgrade():
    op.add_column(
        "job_applications",
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column("job_applications", "archived")
