"""赛季表。

season_code 如 "S16"，一个赛季含多轮深渊。
"""
from sqlalchemy import Integer, String, Date, Boolean, DateTime, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Season(Base):
    __tablename__ = "seasons"
    __table_args__ = (UniqueConstraint("season_code", name="uq_seasons_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_code: Mapped[str] = mapped_column(String(16), nullable=False, comment="如 S16")
    start_date: Mapped[str | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[str | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())

    rounds: Mapped[list["AbyssRound"]] = relationship("AbyssRound", back_populates="season", cascade="all, delete-orphan")
