"""fix talisman_damage_chart.layer auto_increment

Revision ID: b0c1d2e3f4a5
Revises: a9b0c1d2e3f4
Create Date: 2026-12-08 10:30:00.000000

旧库把 layer 主键建成了 AUTO_INCREMENT，导致写入“0 层”时被自增成 1/76。
这里删除这些空壳行、去掉 AUTO_INCREMENT，并补回真正的 0 层。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b0c1d2e3f4a5"
down_revision: Union[str, None] = "a9b0c1d2e3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(
        "DELETE FROM talisman_damage_chart "
        "WHERE (layer < 0 OR (layer > 0 AND layer < 56) OR layer > 75) "
        "AND hp = 0 AND talisman_damage = 0"
    ))
    bind.execute(sa.text(
        "ALTER TABLE talisman_damage_chart MODIFY COLUMN layer INT NOT NULL"
    ))
    bind.execute(sa.text(
        "INSERT INTO talisman_damage_chart (layer, hp, talisman_damage, damage_ratio) "
        "SELECT 0, 0, 0, 0.014 FROM DUAL "
        "WHERE NOT EXISTS (SELECT 1 FROM talisman_damage_chart WHERE layer = 0)"
    ))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM talisman_damage_chart WHERE layer = 0"))
    bind.execute(sa.text(
        "ALTER TABLE talisman_damage_chart MODIFY COLUMN layer INT NOT NULL AUTO_INCREMENT"
    ))
