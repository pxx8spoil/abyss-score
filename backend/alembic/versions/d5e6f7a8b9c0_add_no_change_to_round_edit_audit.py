"""add no_change to round edit audit log

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-12-09 00:10:00.000000

历史编辑即使值未变化也要留痕：
- round_edit_audit_log 增加 no_change 标记
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d5e6f7a8b9c0"
down_revision: Union[str, None] = "c4d5e6f7a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "round_edit_audit_log" not in tables:
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("round_edit_audit_log")}
    if "no_change" not in cols:
        op.add_column(
            "round_edit_audit_log",
            sa.Column("no_change", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "round_edit_audit_log" not in tables:
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("round_edit_audit_log")}
    if "no_change" in cols:
        op.drop_column("round_edit_audit_log", "no_change")
