"""approved tickets

Revision ID: 3f1c9a7b52de
Revises: cb0e75588d15
"""

from alembic import op

revision = "3f1c9a7b52de"
down_revision = "cb0e75588d15"
branch_labels = None
depends_on = None

BEFORE = ["new", "processing", "needs_review", "needs_human", "sent", "failed"]


# Written by hand, because Alembic doesn't notice a changed list of allowed values.
def allow(values: list[str]) -> None:
    op.drop_constraint(op.f("ck_tickets_status"), "tickets", type_="check")
    listed = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(op.f("ck_tickets_status"), "tickets", f"status IN ({listed})")


def upgrade() -> None:
    allow([*BEFORE, "approved"])


def downgrade() -> None:
    op.execute("UPDATE tickets SET status = 'needs_review' WHERE status = 'approved'")
    allow(BEFORE)
