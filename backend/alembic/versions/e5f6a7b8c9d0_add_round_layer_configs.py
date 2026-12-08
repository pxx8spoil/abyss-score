"""add round_layer_configs and backfill historical rounds

Revision ID: e5f6a7b8c9d0
Revises: c3d4e5f6a7b8
Create Date: 2026-11-06 12:00:00.000000

新增按轮次保存的层配置表，并给已有成绩的历史轮次回填当时使用的
Boss 血量 + 1.4% 比例，保证历史成绩在重算时保持不变。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5f6a7b8c9d0'
down_revision: Union[str, None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 历史轮次使用的原始血量（data/talisman_chart.csv，比例 1.4%）
OLD_CHART = {
    0: 0,
    56: 272500000, 57: 315000000, 58: 355500000, 59: 395000000,
    60: 445500000, 61: 500500000, 62: 555500000, 63: 615500000,
    64: 680500000, 65: 745500000, 66: 805000000, 67: 851000000,
    68: 902500000, 69: 955500000, 70: 975500000,
    71: 1010800000, 72: 1090000000, 73: 1180000000,
}
OLD_RATIO = 0.014


def upgrade() -> None:
    op.create_table(
        'round_layer_configs',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('round_id', sa.Integer(), nullable=False),
        sa.Column('layer', sa.Integer(), nullable=False),
        sa.Column('boss_hp', sa.BigInteger(), nullable=False),
        sa.Column('damage_ratio', sa.Float(), nullable=False),
        sa.Column('talisman_damage', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['round_id'], ['abyss_rounds.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('round_id', 'layer', name='uq_round_layer_config'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_round_layer_configs_round_id', 'round_layer_configs', ['round_id'])

    # 给已有成绩的轮次回填当时的生效配置（只回填一次，幂等）
    bind = op.get_bind()
    round_ids = [row[0] for row in bind.execute(sa.text(
        "SELECT DISTINCT round_id FROM abyss_results"
    )).fetchall()]
    for round_id in round_ids:
        existing = bind.execute(
            sa.text("SELECT COUNT(*) FROM round_layer_configs WHERE round_id = :rid"),
            {"rid": round_id},
        ).scalar()
        if existing:
            continue

        # 从已有成绩反推该轮每层实际使用的血量（按万取整）
        hp_by_layer: dict[int, int] = dict(OLD_CHART)
        rows = bind.execute(
            sa.text(
                "SELECT lost_layer, talisman_damage FROM abyss_results "
                "WHERE round_id = :rid AND lost_layer IS NOT NULL AND talisman_damage > 0"
            ),
            {"rid": round_id},
        ).fetchall()
        for lost_layer, talisman_damage in rows:
            hp = round(int(talisman_damage) / OLD_RATIO / 10000) * 10000
            hp_by_layer[int(lost_layer)] = hp

        for layer, hp in sorted(hp_by_layer.items()):
            bind.execute(
                sa.text(
                    "INSERT INTO round_layer_configs "
                    "(round_id, layer, boss_hp, damage_ratio, talisman_damage) "
                    "VALUES (:rid, :layer, :hp, :ratio, :damage)"
                ),
                {
                    "rid": round_id,
                    "layer": layer,
                    "hp": hp,
                    "ratio": OLD_RATIO,
                    "damage": int(hp * OLD_RATIO),
                },
            )


def downgrade() -> None:
    op.drop_index('ix_round_layer_configs_round_id', table_name='round_layer_configs')
    op.drop_table('round_layer_configs')
