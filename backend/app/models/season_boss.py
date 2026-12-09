"""赛季 Boss 名单。

每个赛季一份，人工维护；用于识别当周录入的 Boss 名，
不参与 Boss 出现预测。只有 status=confirmed 的记录参与匹配；
draft 只做预览提示。
"""
from datetime import datetime

from sqlalchemy import Integer, String, Boolean, DateTime, JSON, ForeignKey, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SeasonBoss(Base):
    __tablename__ = "season_boss"
    __table_args__ = (
        UniqueConstraint("season_id", "canonical_name", name="uq_season_boss_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("seasons.id", ondelete="CASCADE"), nullable=False, index=True
    )
    canonical_name: Mapped[str] = mapped_column(String(64), nullable=False)
    aliases_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", index=True,
        comment="draft/confirmed/disabled；只有 confirmed 参与匹配",
    )
    alias_of: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="别名归属的规范名；为空表示自身是规范名"
    )
    is_high_cost: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="命中后使用 D1_low 保守值"
    )
    high_cost_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft",
        comment="draft/confirmed/disabled；高消耗标记的确认状态",
    )
    confirmed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class SeasonBossMergeLog(Base):
    """Boss 合并操作日志：保留合并前后信息与操作人。"""
    __tablename__ = "season_boss_merge_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    keep_id: Mapped[int] = mapped_column(Integer, nullable=False)
    merged_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    changed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    before_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    after_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

