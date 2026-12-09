"""赛季属性强度修正（delta）与变更日志。

delta = 0.10 表示该赛季属性比上一赛季强 10%。
缺失时按“上一赛季 delta -> 0”退化，具体见 season_strength_service。
"""
from sqlalchemy import Integer, Float, String, DateTime, ForeignKey, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SeasonStrengthDelta(Base):
    __tablename__ = "season_strength_delta"
    __table_args__ = (UniqueConstraint("season_id", name="uq_season_strength_delta"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("seasons.id", ondelete="CASCADE"), nullable=False, index=True
    )
    delta: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, comment="0.10=比上赛季强10%")
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class SeasonStrengthDeltaLog(Base):
    __tablename__ = "season_strength_delta_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    old_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    new_delta: Mapped[float] = mapped_column(Float, nullable=False)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    changed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
