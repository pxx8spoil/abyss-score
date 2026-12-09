"""add round_attribute_log

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-07-27
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, None] = "d2e3f4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "round_attribute_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("old_element", sa.String(length=64), nullable=True),
        sa.Column("new_element", sa.String(length=64), nullable=True),
        sa.Column("old_canonical", sa.String(length=32), nullable=True),
        sa.Column("new_canonical", sa.String(length=32), nullable=True),
        sa.Column("old_level", sa.String(length=16), nullable=True),
        sa.Column("new_level", sa.String(length=16), nullable=True),
        sa.Column("changed_by", sa.String(length=64), nullable=True),
        sa.Column("changed_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=True),
        sa.ForeignKeyConstraint(["round_id"], ["abyss_rounds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_round_attribute_log_round_id", "round_attribute_log", ["round_id"])
    op.create_index("ix_round_attribute_log_changed_at", "round_attribute_log", ["changed_at"])


def downgrade() -> None:
    op.drop_index("ix_round_attribute_log_changed_at", table_name="round_attribute_log")
    op.drop_index("ix_round_attribute_log_round_id", table_name="round_attribute_log")
    op.drop_table("round_attribute_log")
