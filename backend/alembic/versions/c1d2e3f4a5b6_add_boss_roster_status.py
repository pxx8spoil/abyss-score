"""boss roster status + attribute note

Revision ID: c1d2e3f4a5b6
Revises: b0c1d2e3f4a5
Create Date: 2026-12-08 12:00:00.000000

- season_boss: status/alias_of/is_high_cost/confirmed_by/confirmed_at
- 现有自动提取记录统一置为 draft，确认后才参与匹配
- abyss_rounds: attribute_note（记录 3×top2 折算 top1 等归一说明）
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, None] = "b0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _indexes(bind, table: str) -> set[str]:
    return {i["name"] for i in sa.inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()

    cols = _columns(bind, "season_boss")
    if "status" not in cols:
        op.add_column(
            "season_boss",
            sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        )
    if "alias_of" not in cols:
        op.add_column("season_boss", sa.Column("alias_of", sa.String(length=64), nullable=True))
    if "is_high_cost" not in cols:
        op.add_column(
            "season_boss",
            sa.Column("is_high_cost", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        )
    if "confirmed_by" not in cols:
        op.add_column("season_boss", sa.Column("confirmed_by", sa.String(length=64), nullable=True))
    if "confirmed_at" not in cols:
        op.add_column("season_boss", sa.Column("confirmed_at", sa.DateTime(), nullable=True))
    if "ix_season_boss_status" not in _indexes(bind, "season_boss"):
        op.create_index("ix_season_boss_status", "season_boss", ["status"])

    # 现有自动提取结果全部待确认
    bind.execute(sa.text("UPDATE season_boss SET status='draft'"))
    # 已在自定义高消耗名单中的名字先打上标记，仍保持 draft
    bind.execute(sa.text(
        "UPDATE season_boss sb SET sb.is_high_cost=1 "
        "WHERE EXISTS ("
        "  SELECT 1 FROM high_cost_boss h "
        "  WHERE h.is_active=1 AND h.canonical_name=sb.canonical_name"
        ")"
    ))

    if "attribute_note" not in _columns(bind, "abyss_rounds"):
        op.add_column(
            "abyss_rounds",
            sa.Column("attribute_note", sa.String(length=128), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "attribute_note" in _columns(bind, "abyss_rounds"):
        op.drop_column("abyss_rounds", "attribute_note")

    cols = _columns(bind, "season_boss")
    if "ix_season_boss_status" in _indexes(bind, "season_boss"):
        op.drop_index("ix_season_boss_status", table_name="season_boss")
    for col in ("confirmed_at", "confirmed_by", "is_high_cost", "alias_of", "status"):
        if col in cols:
            op.drop_column("season_boss", col)
