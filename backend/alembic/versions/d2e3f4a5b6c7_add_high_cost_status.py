"""add high_cost_status to season_boss

Revision ID: d2e3f4a5b6c7
Revises: c1d2e3f4a5b6
Create Date: 2026-12-09 10:00:00.000000

高消耗标记单独维护确认状态：数据统计出的候选先置 draft，
用户确认后才按高消耗处理。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d2e3f4a5b6c7"
down_revision: Union[str, None] = "c1d2e3f4a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "high_cost_status" not in _columns(bind, "season_boss"):
        op.add_column(
            "season_boss",
            sa.Column(
                "high_cost_status", sa.String(length=16), nullable=False,
                server_default="draft",
            ),
        )
    bind.execute(sa.text("UPDATE season_boss SET high_cost_status='draft'"))


def downgrade() -> None:
    bind = op.get_bind()
    if "high_cost_status" in _columns(bind, "season_boss"):
        op.drop_column("season_boss", "high_cost_status")
