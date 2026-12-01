"""execution failure kind (defect / automation / infrastructure)

Revision ID: a1c4e7f0b2d3
Revises: 5b6dfa503612
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1c4e7f0b2d3"
down_revision: Union[str, Sequence[str], None] = "5b6dfa503612"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("test_executions") as b:
        b.add_column(sa.Column("failure_kind", sa.String(length=20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("test_executions") as b:
        b.drop_column("failure_kind")
