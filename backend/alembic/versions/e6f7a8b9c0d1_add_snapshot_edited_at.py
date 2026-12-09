"""add snapshot_edited_at to abyss_rounds

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-12-09 00:20:00.000000

区分首次结算时间与最后编辑时间：
- snapshot_at 仅首次结算写入，后续编辑/重算不覆盖
- snapshot_edited_at 记录快照最后一次被重建的时间
- 存量已锁轮次保持 snapshot_at 原值，新列默认 NULL
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e6f7a8b9c0d1"
down_revision: Union[str, None] = "d5e6f7a8b9c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "abyss_rounds" not in tables:
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("abyss_rounds")}
    if "snapshot_edited_at" not in cols:
        op.add_column("abyss_rounds", sa.Column("snapshot_edited_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "abyss_rounds" not in tables:
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("abyss_rounds")}
    if "snapshot_edited_at" in cols:
        op.drop_column("abyss_rounds", "snapshot_edited_at")
