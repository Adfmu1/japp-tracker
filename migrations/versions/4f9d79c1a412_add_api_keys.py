"""Add user API keys.

Revision ID: 4f9d79c1a412
Revises: 31efa3e70c8b
"""

from alembic import op
import sqlalchemy as sa

revision = "4f9d79c1a412"
down_revision = "31efa3e70c8b"
branch_labels = None
depends_on = None
deployment_classification = "expand"


def upgrade():
    op.create_table(
        "api_keys",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("identifier", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_table("api_keys")
