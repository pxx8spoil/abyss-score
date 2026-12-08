"""add round_layer_info and abyss_rounds.element

Revision ID: a1b2c3d4e5f6
Revises: d703c02bbda2
Create Date: 2026-09-22 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = 'd703c02bbda2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('abyss_rounds', sa.Column('element', sa.String(length=32), nullable=True))
    op.create_table(
        'round_layer_info',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('round_id', sa.Integer(), nullable=False),
        sa.Column('layer', sa.Integer(), nullable=False),
        sa.Column('boss_name', sa.String(length=64), nullable=True),
        sa.Column('times', sa.Float(), nullable=False, server_default='0'),
        sa.ForeignKeyConstraint(['round_id'], ['abyss_rounds.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('round_id', 'layer', name='uq_round_layer'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_round_layer_info_round_id', 'round_layer_info', ['round_id'])


def downgrade() -> None:
    op.drop_index('ix_round_layer_info_round_id', table_name='round_layer_info')
    op.drop_table('round_layer_info')
    op.drop_column('abyss_rounds', 'element')
