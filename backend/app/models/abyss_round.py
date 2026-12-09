"""深渊轮次表（每周一次）。

round_date 取自官方战报标题里的日期；week_key 在赛季内唯一，如 "S16-W03"。
"""
from datetime import datetime

from sqlalchemy import Integer, String, Date, Boolean, JSON, ForeignKey, DateTime, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class AbyssRound(Base):
    __tablename__ = "abyss_rounds"
    __table_args__ = (UniqueConstraint("season_id", "week_key", name="uq_rounds_season_week"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(Integer, ForeignKey("seasons.id", ondelete="CASCADE"), nullable=False, index=True)
    round_date: Mapped[str] = mapped_column(Date, nullable=False, comment="战报日期，如 2026-07-10")
    week_key: Mapped[str] = mapped_column(String(32), nullable=False, comment="如 S16-W03")
    title: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="战报原始标题")
    element: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="当周深渊属性，如风系/水系")
    attribute_canonical: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True, comment="规范化属性")
    attribute_level: Mapped[str | None] = mapped_column(String(8), nullable=True, index=True, comment="top1/top2/other")
    attribute_note: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="属性归一说明，如 3×top2 折算 top1")

    # 结算快照：轮次结束时锁定当时的成绩、符比例与逐层数据。
    # snapshot_at 非空即视为已锁定；is_locked 显式冗余，便于查询与展示。
    snapshot_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="结算快照 JSON")
    snapshot_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="首次结算时间，后续编辑不覆盖")
    snapshot_edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="快照最后编辑时间")
    is_locked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0", comment="是否已结算锁定"
    )

    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())

    season: Mapped["Season"] = relationship("Season", back_populates="rounds")
    battle_reports: Mapped[list["BattleReport"]] = relationship("BattleReport", back_populates="round", cascade="all, delete-orphan")
    talisman_losses: Mapped[list["TalismanLoss"]] = relationship("TalismanLoss", back_populates="round", cascade="all, delete-orphan")
    results: Mapped[list["AbyssResult"]] = relationship("AbyssResult", back_populates="round", cascade="all, delete-orphan")
