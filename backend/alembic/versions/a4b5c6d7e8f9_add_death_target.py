"""add death target and last-attempt reserve to forecast settings

Revision ID: a4b5c6d7e8f9
Revises: e3f4a5b6c7d8
Create Date: 2026-12-09 10:00:00.000000

失败次数上限仍为 5；新增目标失败次数（默认 4）和最后进场预留时间
（默认沿用 1 次挑战耗时 2.5 分钟）。只影响之后的推断，不改历史记录。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a4b5c6d7e8f9'
down_revision: Union[str, None] = 'e3f4a5b6c7d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "forecast_settings",
        sa.Column("target_deaths", sa.Float(), nullable=False, server_default="4"),
    )
    op.add_column(
        "forecast_settings",
        sa.Column("reserve_last_attempt_time", sa.Float(), nullable=False, server_default="2.5"),
    )


def downgrade() -> None:
    op.drop_column("forecast_settings", "reserve_last_attempt_time")
    op.drop_column("forecast_settings", "target_deaths")
