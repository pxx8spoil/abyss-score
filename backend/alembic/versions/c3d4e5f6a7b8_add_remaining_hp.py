"""add remaining_hp to round_layer_info

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-10-11 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('round_layer_info',
                  sa.Column('remaining_hp', sa.Float(), nullable=False, server_default='0',
                            comment='剩余血量（万），手动填写'))


def downgrade() -> None:
    op.drop_column('round_layer_info', 'remaining_hp')
