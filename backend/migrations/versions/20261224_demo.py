"""demo workspaces

Revision ID: b7c2d91e5f04
Revises: 8d20e4f6a1b3
"""

import sqlalchemy as sa
from alembic import op

revision = "b7c2d91e5f04"
down_revision = "8d20e4f6a1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_workspaces_expires_at"), "workspaces", ["expires_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_workspaces_expires_at"), table_name="workspaces")
    op.drop_column("workspaces", "expires_at")
