"""add squad_roster_snapshot

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-09-25 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'squad_roster_snapshot',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('round_id', sa.Integer(), nullable=False),
        sa.Column('uid', sa.BigInteger(), nullable=False),
        sa.Column('squad_id', sa.Integer(), nullable=True),
        sa.Column('squad_no', sa.Integer(), nullable=True),
        sa.Column('seq_no', sa.Integer(), nullable=True),
        sa.Column('is_captain', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('nickname_snapshot', sa.String(length=64), nullable=False),
        sa.Column('change_type', sa.String(length=16), nullable=False, server_default='normal'),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(['round_id'], ['abyss_rounds.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('round_id', 'uid', name='uq_squad_roster_round_uid'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_squad_roster_snapshot_round_id', 'squad_roster_snapshot', ['round_id'])
    op.create_index('ix_squad_roster_snapshot_uid', 'squad_roster_snapshot', ['uid'])


def downgrade() -> None:
    op.drop_index('ix_squad_roster_snapshot_uid', table_name='squad_roster_snapshot')
    op.drop_index('ix_squad_roster_snapshot_round_id', table_name='squad_roster_snapshot')
    op.drop_table('squad_roster_snapshot')
