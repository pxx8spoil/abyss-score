"""add configurable high layer start

Revision ID: b5c6d7e8f9a0
Revises: a4b5c6d7e8f9
Create Date: 2026-12-09 12:00:00.000000

高层单次 2.5 分钟的起点从固定 56 层改为可配置 high_layer_start，默认 60。
只有超过该起点的层才按高层耗时；56–60 层仍按普通单层耗时。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b5c6d7e8f9a0'
down_revision: Union[str, None] = 'a4b5c6d7e8f9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "forecast_settings",
        sa.Column("high_layer_start", sa.Integer(), nullable=False, server_default="60"),
    )


def downgrade() -> None:
    op.drop_column("forecast_settings", "high_layer_start")
