"""add round snapshot/lock fields and edit audit log

Revision ID: c4d5e6f7a8b9
Revises: b5c6d7e8f9a0
Create Date: 2026-12-09 00:00:00.000000

历史成绩快照锁：
- abyss_rounds 增加 snapshot_payload / snapshot_at / is_locked
- 新增 round_edit_audit_log 审计表
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4d5e6f7a8b9"
down_revision: Union[str, None] = "b5c6d7e8f9a0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    bind = op.get_bind()
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    cols = _columns("abyss_rounds")
    if "snapshot_payload" not in cols:
        op.add_column("abyss_rounds", sa.Column("snapshot_payload", sa.JSON(), nullable=True))
    if "snapshot_at" not in cols:
        op.add_column("abyss_rounds", sa.Column("snapshot_at", sa.DateTime(), nullable=True))
    if "is_locked" not in cols:
        op.add_column(
            "abyss_rounds",
            sa.Column("is_locked", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        )

    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "round_edit_audit_log" not in tables:
        op.create_table(
            "round_edit_audit_log",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("round_id", sa.Integer(), nullable=False),
            sa.Column("season_id", sa.Integer(), nullable=True),
            sa.Column("week_key", sa.String(length=32), nullable=True),
            sa.Column("action", sa.String(length=32), nullable=False),
            sa.Column("field", sa.String(length=64), nullable=False),
            sa.Column("old_value", sa.JSON(), nullable=True),
            sa.Column("new_value", sa.JSON(), nullable=True),
            sa.Column("operator", sa.String(length=64), nullable=True),
            sa.Column("source_ip", sa.String(length=64), nullable=True),
            sa.Column("changed_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_round_edit_audit_log_round_id", "round_edit_audit_log", ["round_id"])
        op.create_index("ix_round_edit_audit_log_season_id", "round_edit_audit_log", ["season_id"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "round_edit_audit_log" in tables:
        op.drop_index("ix_round_edit_audit_log_season_id", table_name="round_edit_audit_log")
        op.drop_index("ix_round_edit_audit_log_round_id", table_name="round_edit_audit_log")
        op.drop_table("round_edit_audit_log")

    cols = _columns("abyss_rounds")
    if "is_locked" in cols:
        op.drop_column("abyss_rounds", "is_locked")
    if "snapshot_at" in cols:
        op.drop_column("abyss_rounds", "snapshot_at")
    if "snapshot_payload" in cols:
        op.drop_column("abyss_rounds", "snapshot_payload")
