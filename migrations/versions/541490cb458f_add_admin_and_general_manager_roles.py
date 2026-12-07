"""add admin and general manager roles

Revision ID: 541490cb458f
Revises: 95b12ba920fc
Create Date: 2026-12-07 13:22:20.399275

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '541490cb458f'
down_revision: Union[str, Sequence[str], None] = '95b12ba920fc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW = "role IN ('account_manager', 'campaign_manager', 'general_manager', 'admin')"
OLD = "role IN ('account_manager', 'campaign_manager')"


def upgrade() -> None:
    for table, name in (("users", "ck_users_role"), ("invites", "ck_invites_role")):
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, NEW)


def downgrade() -> None:
    for table, name in (("users", "ck_users_role"), ("invites", "ck_invites_role")):
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, OLD)
