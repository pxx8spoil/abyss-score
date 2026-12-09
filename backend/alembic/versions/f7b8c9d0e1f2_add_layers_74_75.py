"""add abyss layers 74 and 75

Revision ID: f7b8c9d0e1f2
Revises: e5f6a7b8c9d0
Create Date: 2026-11-27 10:00:00.000000

新增 74、75 两层，Boss 血量 128000 万 / 139000 万；丢符比例沿用当前最高层（73）
的全局比例，保证与既有层一致（线上现为 1%，旧种子库为 1.4%）。
只补全全局层配置表（talisman_damage_chart），历史轮次成绩与已冻结的
round_layer_configs 快照不动：新层在历史轮次上自然不会有人丢符。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f7b8c9d0e1f2'
down_revision: Union[str, None] = 'e5f6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 万 -> 原始血量
NEW_LAYERS = {
    74: 128000 * 10000,
    75: 139000 * 10000,
}
DEFAULT_RATIO = 0.014


def _ensure_damage_ratio(bind) -> None:
    """旧库的 talisman_damage_chart 可能没有 damage_ratio 列（历史漂移），先补齐。"""
    cols = {c["name"] for c in sa.inspect(bind).get_columns("talisman_damage_chart")}
    if "damage_ratio" in cols:
        return
    op.add_column("talisman_damage_chart", sa.Column("damage_ratio", sa.Float(), nullable=True))
    bind.execute(sa.text(
        "UPDATE talisman_damage_chart "
        "SET damage_ratio = CASE WHEN hp > 0 THEN talisman_damage / hp ELSE :ratio END"
    ), {"ratio": DEFAULT_RATIO})
    op.alter_column(
        "talisman_damage_chart",
        "damage_ratio",
        existing_type=sa.Float(),
        nullable=False,
        server_default=str(DEFAULT_RATIO),
    )


def _current_ratio(bind) -> float:
    """取 73 层（当前最高层）的全局丢符比例；缺数据时回退 1.4%。"""
    ratio = bind.execute(
        sa.text("SELECT damage_ratio FROM talisman_damage_chart WHERE layer = 73")
    ).scalar()
    return float(ratio) if ratio is not None else DEFAULT_RATIO


def upgrade() -> None:
    bind = op.get_bind()
    _ensure_damage_ratio(bind)
    ratio = _current_ratio(bind)
    for layer, hp in sorted(NEW_LAYERS.items()):
        damage = int(hp * ratio)
        exists = bind.execute(
            sa.text("SELECT 1 FROM talisman_damage_chart WHERE layer = :layer"),
            {"layer": layer},
        ).scalar()
        if exists:
            bind.execute(
                sa.text(
                    "UPDATE talisman_damage_chart "
                    "SET hp = :hp, damage_ratio = :ratio, talisman_damage = :damage "
                    "WHERE layer = :layer"
                ),
                {"layer": layer, "hp": hp, "ratio": ratio, "damage": damage},
            )
        else:
            bind.execute(
                sa.text(
                    "INSERT INTO talisman_damage_chart "
                    "(layer, hp, damage_ratio, talisman_damage) "
                    "VALUES (:layer, :hp, :ratio, :damage)"
                ),
                {"layer": layer, "hp": hp, "ratio": ratio, "damage": damage},
            )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(
        "DELETE FROM talisman_damage_chart WHERE layer IN (74, 75)"
    ))
