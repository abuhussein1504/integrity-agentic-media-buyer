"""add finding deliveries

Revision ID: c4d1f7a2b9e3
Revises: 8e489f3a7bed
Create Date: 2026-12-13 02:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4d1f7a2b9e3"
down_revision: Union[str, Sequence[str], None] = "8e489f3a7bed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "finding_deliveries",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("finding_id", sa.Uuid(), nullable=False),
        sa.Column(
            "delivered_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["finding_id"], ["research_findings.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("user_id", "finding_id"),
    )


def downgrade() -> None:
    op.drop_table("finding_deliveries")